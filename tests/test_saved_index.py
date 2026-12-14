"""A finished index is evidence, not a requirement to install its original runtime."""

import platform
import shutil
from dataclasses import asdict

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from video_agent import media, signatures
from video_agent.app import create_app
from video_agent.app_state import AppState
from video_agent.config import load_config
from video_agent.library import search
from video_agent.pipeline import item
from video_agent.saved_index import read_compatibility
from video_agent.store import Store
from video_agent.sync import synchronize
from video_agent.view_state import snapshot


@pytest.fixture
def imported(tmp_path, monkeypatch):
    origin = tmp_path / "mac" / "chill"
    (origin / "nested").mkdir(parents=True)
    source = origin / "nested" / "clip.mp4"
    source.write_bytes(b"original footage")
    cfg = load_config(profile="mac")
    monkeypatch.setattr(media, "metadata", lambda _: {"duration_ms": 10000, "width": 640, "height": 360})
    with monkeypatch.context() as producing:
        producing.setattr(signatures, "backend_version", lambda _: "mac-version")
        with Store(origin) as store:
            synchronize(store)
            store.save_config(asdict(cfg))
            for name, signature in signatures.stage_signatures(cfg).items():
                store.prepare(1, name, signature)
                store.stage_status(1, name, "complete", checkpoint=10)
            with store.db:
                store.put_item(item(1, "visual", "window", 0, 0, 1000, "Oreo cookies at checkout."))
    target = tmp_path / "linux" / "chill"
    target.parent.mkdir()
    shutil.move(origin, target)
    monkeypatch.setattr(platform, "system", lambda: "Linux")
    monkeypatch.setattr(signatures, "backend_version", lambda _: "not-installed")
    return target, cfg


def contents(folder):
    with Store(folder, create=False) as store:
        return {
            "config": store.saved_config(),
            "stages": [dict(r) for r in store.db.execute("SELECT * FROM stages ORDER BY name")],
            "items": [dict(r) for r in store.db.execute("SELECT * FROM items")],
            "paths": [r[0] for r in store.db.execute("SELECT path FROM videos")],
        }


def test_completed_mac_index_opens_on_linux_without_models_jobs_or_index_writes(
    imported, tmp_path, monkeypatch
):
    folder, cfg = imported
    before = contents(folder)
    state = AppState(tmp_path / "app")
    inspection = state.inspect_folder(str(folder))
    assert inspection["has_saved_config"] and not inspection["needs_resume"]
    assert inspection["source_changes"] == {"added": [], "changed_video_ids": []}
    lib = state.select(str(folder))
    view = snapshot(state)
    assert not view["videos"][0]["needs_index"] and view["videos"][0]["outdated"] == []
    assert view["videos"][0]["path"] == str(folder / "nested" / "clip.mp4")
    assert view["videos"][0]["locations"] == [str(folder / "nested" / "clip.mp4")]
    assert view["progress"]["fraction"] == 1
    assert state.queue_jobs() == []
    client = TestClient(create_app(state.directory))
    prefix = f"/api/libraries/{lib['id']}/videos/1"
    details = client.get(prefix).json()
    assert details["source_available"] and details["outdated"] == []
    monkeypatch.setattr(media, "frame_at", lambda *args: Image.new("RGB", (32, 32)))
    assert client.get(prefix + "/frame", params={"time_s": 0}).status_code == 200
    with Store(folder, create=False) as store:
        result = search(store, cfg, "Oreo", lexical_only=True)
        assert result["hits"][0]["path"] == str(folder / "nested" / "clip.mp4")
    state.configure_library(str(folder), asdict(cfg))
    assert contents(folder) == before


@pytest.mark.parametrize("change", ["new", "modified", "removed", "partial"])
def test_imported_index_requires_update_only_for_real_unfinished_or_changed_sources(
    imported, tmp_path, change
):
    folder, _ = imported
    if change == "new":
        (folder / "new.mp4").write_bytes(b"new footage")
    elif change == "modified":
        (folder / "nested" / "clip.mp4").write_bytes(b"changed source")
    elif change == "removed":
        (folder / "nested" / "clip.mp4").unlink()
    else:
        with Store(folder) as store:
            store.stage_status(1, "visual", "failed", checkpoint=2, error="Interrupted")
    state = AppState(tmp_path / "app")
    before = contents(folder)
    assert state.inspect_folder(str(folder))["needs_resume"]
    assert contents(folder) == before and not state.queue_jobs()


def test_saved_read_compatibility_does_not_hide_changed_processing_settings(imported):
    folder, cfg = imported
    with Store(folder, create=False) as store:
        video = store.video(1)
        cfg.visual.frames_per_window += 1
        expected = read_compatibility(cfg, store.saved_config())(video)
        changed = {s["name"] for s in video["stages"] if expected[s["name"]] != s["signature"]}
    assert {"visual", "hierarchy"} <= changed


@pytest.mark.parametrize(
    "legacy_path", ["/Volumes/disk/chill/nested/clip.mp4", r"C:\Users\au\chill\nested\clip.mp4"]
)
def test_legacy_index_paths_relocate_without_original_root_marker(imported, legacy_path):
    folder, _ = imported
    with Store(folder) as store:
        with store.db:
            store.db.execute("DELETE FROM settings WHERE key='source_root'")
            store.db.execute("UPDATE videos SET path=?", (legacy_path,))
            store.db.execute("UPDATE file_locations SET path=?", (legacy_path,))
    with Store(folder, create=False) as store:
        assert store.video(1)["path"] == str(folder / "nested" / "clip.mp4")
        assert store.db.execute("SELECT path FROM videos").fetchone()[0] == legacy_path


def test_saving_legacy_settings_with_omitted_default_fields_keeps_evidence(imported, tmp_path):
    folder, cfg = imported
    with Store(folder) as store:
        raw = asdict(cfg)
        for section in ("visual", "speech", "ocr", "embedding", "answer"):
            raw[section].pop("device", None)
        store.save_config(raw)
    before = contents(folder)
    state = AppState(tmp_path / "app")
    inspection = state.inspect_folder(str(folder))
    assert not inspection["needs_resume"]
    state.configure_library(str(folder), inspection["config"])
    assert contents(folder) == before


def test_reading_does_not_require_the_original_installed_package_versions(imported, tmp_path, monkeypatch):
    folder, cfg = imported
    monkeypatch.setattr(signatures, "backend_version", lambda _: "different-installed-version")
    state = AppState(tmp_path / "app")
    assert not state.inspect_folder(str(folder))["needs_resume"]
    with Store(folder, create=False) as store:
        cached = {s["name"]: s["signature"] for s in store.video(1)["stages"]}
    # Running indexing is an explicit action and still checks current implementations.
    assert signatures.stage_signatures(cfg) != cached


def test_foreign_index_search_and_local_rebuild_preview_are_read_only(imported, tmp_path):
    folder, cfg = imported
    before = contents(folder)
    state = AppState(tmp_path / "app")
    lib = state.select(str(folder))
    url = f"/api/libraries/{lib['id']}"
    client = TestClient(create_app(state.directory), headers={"X-Video-Agent": "local"})
    info = client.post("/api/models/status", json={"config": asdict(cfg)}).json()
    assert {"visual", "speech", "ocr", "embedding"} <= info["unavailable"].keys()
    assert all("mlx-community" not in m["id"] for m in info["models"])
    results = client.post(url + "/search", json={"query": "Oreo"}).json()
    assert results["hits"][0]["start_s"] == 0 and "word matches" in results["warning"]
    preview = client.post(url + "/impact", json=info["recommended"]).json()
    assert set(preview["rebuild"]) == {"visual", "speech", "ocr", "hierarchy", "embedding"}
    assert contents(folder) == before and not state.queue_jobs()
