import pytest
from fastapi.testclient import TestClient

from video_agent import library, media
from video_agent.app import create_app
from video_agent.config import Config
from video_agent.pipeline import item
from video_agent.signatures import stage_signatures
from video_agent.store import Store
from video_agent.sync import synchronize


@pytest.fixture
def indexed(tmp_path):
    folder = tmp_path / "clips"
    folder.mkdir()
    source = folder / "source.mov"
    source.write_bytes(b"test source")
    config = Config()
    tracks = [
        {"index": 0, "stream_index": 1, "title": "Game"},
        {"index": 1, "stream_index": 2, "title": "Voice"},
    ]
    with Store(folder) as store:
        video = store.register(
            source,
            media.fingerprint(source),
            {"duration_ms": 10000, "has_audio": True, "audio_tracks": tracks},
        )
        store.prepare(video, "speech", stage_signatures(config)["speech"])
        for key, payload in [
            ("legacy", {}),
            ("first", {"audio_track": 0, "audio_track_title": "Game"}),
            ("second", {"audio_track": 1, "audio_track_title": "Voice", "audio_stream_index": 2}),
        ]:
            with store.db:
                store.put_item(
                    item(video, "speech", "speech", key, 1000, 2000, "common words " + key, payload)
                )
        store.stage_status(video, "speech", "complete")
    app = create_app(tmp_path / "state")
    selected = app.state.registry.select(str(folder))
    return TestClient(app), selected, video, folder, source


def test_track_filter_search_counts_pagination_and_legacy_first_stream(indexed):
    client, lib, video, folder, source = indexed
    endpoint = f"/api/libraries/{lib['id']}/videos/{video}/observations"
    all_tracks = client.get(endpoint, params={"kind": "speech"}).json()
    assert all_tracks["total"] == 3
    first = client.get(endpoint, params={"kind": "speech", "audio_track": 0}).json()
    assert first["total"] == 2 and all(x["payload"].get("audio_track", 0) == 0 for x in first["items"])
    second = client.get(
        endpoint, params={"kind": "speech", "audio_track": 1, "q": "common", "limit": 1}
    ).json()
    assert second["total"] == 1 and second["items"][0]["payload"]["audio_track_title"] == "Voice"
    after = client.get(endpoint, params={"kind": "speech", "audio_track": 1, "offset": 1}).json()
    assert after["total"] == 1 and after["items"] == []
    assert client.get(endpoint, params={"kind": "speech", "audio_track": 20}).json()["total"] == 0
    assert client.get(endpoint, params={"kind": "speech", "audio_track": -1}).status_code == 400
    assert client.get(endpoint, params={"kind": "window", "audio_track": 1}).status_code == 400
    with Store(folder, create=False) as store:
        hits = library.search(store, Config(), "common", source="speech", lexical_only=True)["hits"]
    assert {h["audio_track"] for h in hits} == {0, 1}
    assert next(h for h in hits if h["audio_track"] == 1)["audio_track_title"] == "Voice"


def test_legacy_track_metadata_is_probed_without_writing_index_on_details_read(indexed, monkeypatch):
    client, lib, video, folder, source = indexed
    with Store(folder) as store:
        with store.db:
            store.db.execute(
                "UPDATE videos SET metadata=? WHERE id=?", ('{"duration_ms":10000,"has_audio":true}', video)
            )
    calls = []

    def probe(path):
        calls.append(path)
        return {"audio_tracks": [{"index": 0, "title": "Game"}, {"index": 1, "title": "Voice"}]}

    monkeypatch.setattr(media, "metadata", probe)
    response = client.get(f"/api/libraries/{lib['id']}/videos/{video}")
    assert response.status_code == 200 and len(response.json()["metadata"]["audio_tracks"]) == 2
    assert calls == [source]
    with Store(folder, create=False) as store:
        assert "audio_tracks" not in store.video(video)["metadata"]


def test_legacy_metadata_refresh_preserves_completed_other_layers(indexed, monkeypatch):
    _, _, video, folder, _ = indexed
    cfg = Config()
    with Store(folder) as store:
        with store.db:
            store.db.execute(
                "UPDATE videos SET metadata=? WHERE id=?", ('{"duration_ms":10000,"has_audio":true}', video)
            )
        for name in ("visual", "ocr", "hierarchy"):
            store.prepare(video, name, stage_signatures(cfg)[name])
            store.stage_status(video, name, "complete", checkpoint=4)
        old = {name: store.stage(video, name) for name in ("visual", "ocr", "hierarchy")}
        calls = []

        def probe(path):
            calls.append(path)
            return {"duration_ms": 10000, "has_audio": True, "audio_tracks": [{"index": 0}, {"index": 1}]}

        monkeypatch.setattr(media, "metadata", probe)
        synchronize(store)
        synchronize(store)
        assert len(calls) == 1
        assert len(store.video(video)["metadata"]["audio_tracks"]) == 2
        assert all(store.stage(video, name) == value for name, value in old.items())
