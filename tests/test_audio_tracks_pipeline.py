"""Speech from distinct audio streams must remain distinct through resume/search."""

from __future__ import annotations

import time
from dataclasses import asdict

import numpy as np
import pytest

from video_agent import media, pipeline
from video_agent.config import Config, signature
from video_agent.pipeline import Indexer, item
from video_agent.progress import units
from video_agent.signatures import backend_version, stage_signatures
from video_agent.store import STAGES, Store


def tracks(*titles):
    return [
        {"index": index, "stream_index": index + 1, "title": title, "start_ms": 0, "duration_ms": None}
        for index, title in enumerate(titles)
    ]


@pytest.fixture
def speech_setup(tmp_path, monkeypatch):
    source = tmp_path / "source.mov"
    source.write_bytes(b"source video remains unchanged")
    cfg = Config()
    cfg.runtime.cache_dir = str(tmp_path / "models")
    cfg.speech.chunk_s = 10
    calls = []

    def extract(path, dest, start, duration, audio_track=0):
        calls.append((audio_track, start, duration))
        dest.write_text(str(audio_track))

    monkeypatch.setattr(media, "audio_chunk", extract)
    with Store(tmp_path) as store:
        video_id = store.register(
            source,
            media.fingerprint(source),
            {"duration_ms": 26000, "has_audio": True, "audio_tracks": tracks("Game", "Microphone")},
        )
        store.prepare(video_id, "speech", stage_signatures(cfg)["speech"])
        indexer = Indexer(store, cfg)
        indexer._timing = (video_id, "speech", 0, time.perf_counter())
        yield cfg, store, indexer, video_id, calls


class FakeSpeech:
    def transcribe(self, audio):
        track = int(audio.read_text())
        # Pick a sentence beyond the leading context on every chunk.
        return [
            {
                "start_s": 3,
                "end_s": 4,
                "text": f"voice from track {track}",
                "words": [{"start_s": 3, "end_s": 4, "text": "voice"}],
            }
        ]


def test_all_tracks_are_separate_with_stable_ids_source_timestamps_and_labels(speech_setup):
    _, store, indexer, video_id, calls = speech_setup
    indexer._speech(store.video(video_id), FakeSpeech(), 0)
    assert [track for track, _, _ in calls] == [0, 0, 0, 1, 1, 1]
    rows = store.items(video_id, stage="speech")
    assert len(rows) == 6 and len({row["id"] for row in rows}) == 6
    for track in (0, 1):
        own = [row for row in rows if row["payload"]["audio_track"] == track]
        assert [row["start_ms"] for row in own] == [3000, 11000, 21000]
        assert {row["payload"]["audio_track_title"] for row in own} == {
            "Game" if track == 0 else "Microphone"
        }
        assert {row["payload"]["audio_stream_index"] for row in own} == {track + 1}
    assert f"v{video_id}:speech:0-0" in {row["id"] for row in rows}
    assert f"v{video_id}:speech:track1-0-0" in {row["id"] for row in rows}
    assert store.stage(video_id, "speech")["checkpoint"] == 6


def test_resume_from_second_track_does_not_repeat_first_track(speech_setup):
    _, store, indexer, video_id, calls = speech_setup
    backend = FakeSpeech()
    original = backend.transcribe
    failed = False

    def interrupt(audio):
        nonlocal failed
        if int(audio.read_text()) == 1 and not failed:
            failed = True
            raise KeyboardInterrupt
        return original(audio)

    backend.transcribe = interrupt
    with pytest.raises(KeyboardInterrupt):
        indexer._speech(store.video(video_id), backend, 0)
    checkpoint = store.stage(video_id, "speech")["checkpoint"]
    assert checkpoint == 3
    saved = store.items(video_id, stage="speech")
    assert len(saved) == 3
    calls.clear()
    indexer._speech(store.video(video_id), backend, checkpoint)
    assert [track for track, _, _ in calls] == [1, 1, 1]
    assert len(store.items(video_id, stage="speech")) == 6
    assert all(row in store.items(video_id, stage="speech") for row in saved)


def test_failure_on_one_track_chunk_keeps_checkpoint_and_observations_atomic(speech_setup):
    _, store, indexer, video_id, _ = speech_setup
    backend = FakeSpeech()
    original = backend.transcribe

    def invalid(audio):
        result = original(audio)
        if int(audio.read_text()) == 1:
            result.append({"start_s": float("nan"), "end_s": 5, "text": "bad"})
        return result

    backend.transcribe = invalid
    with pytest.raises(ValueError, match="non-finite"):
        indexer._speech(store.video(video_id), backend, 0)
    assert store.stage(video_id, "speech")["checkpoint"] == 3
    assert len(store.items(video_id, stage="speech")) == 3
    assert all(row["payload"]["audio_track"] == 0 for row in store.items(video_id, stage="speech"))


def test_empty_ranges_advance_checkpoint_without_transcribing_silence(speech_setup):
    cfg, store, indexer, video_id, calls = speech_setup
    video = store.video(video_id)
    video["metadata"]["audio_tracks"][1].update(start_ms=12000, duration_ms=3000)
    indexer._speech(video, FakeSpeech(), 0)
    assert [track for track, _, _ in calls] == [0, 0, 0, 1]
    assert store.stage(video_id, "speech")["checkpoint"] == 6
    assert units(video, "speech", cfg)[0] == 6


def test_progress_counts_every_track_and_legacy_single_track(speech_setup):
    cfg, store, _, video_id, _ = speech_setup
    video = store.video(video_id)
    video["stages"][0]["checkpoint"] = 4
    assert units(video, "speech", cfg) == (6, 4)
    video["metadata"].pop("audio_tracks")
    assert units(video, "speech", cfg) == (3, 3)
    video["metadata"]["audio_tracks"] = []
    assert units(video, "speech", cfg) == (0, 0)
    cfg.speech.backend = "none"
    assert units(video, "speech", cfg) == (0, 0)


@pytest.mark.parametrize("old_version", ["speech-v1", "speech-v2-all-tracks"])
def test_speech_upgrade_rebuilds_only_speech_and_search_preserving_other_evidence(
    speech_setup, monkeypatch, old_version
):
    cfg, store, _, video_id, calls = speech_setup
    new = stage_signatures(cfg)
    old = dict(new)
    speech = asdict(cfg.speech)
    speech.pop("language")
    old["speech"] = signature(old_version, speech, backend_version("parakeet-mlx"))
    assert old["speech"] != new["speech"]
    for stage in STAGES:
        store.prepare(video_id, stage, old[stage], force=True)
        store.stage_status(video_id, stage, "complete", checkpoint=99)
    with store.db:
        for stage, kind in (
            ("visual", "window"),
            ("ocr", "ocr"),
            ("hierarchy", "summary"),
            ("speech", "speech"),
        ):
            store.put_item(item(video_id, stage, kind, "old", 0, 1000, f"original {stage}"))
    preserved = {stage: store.items(video_id, stage=stage) for stage in ("visual", "ocr", "hierarchy")}
    monkeypatch.setattr(pipeline, "synchronize", lambda store: {"files": 1, "errors": []})
    loaded = []

    class Embeddings:
        def encode(self, text):
            return np.ones((len(text), 2), dtype=np.float32)

        def close(self):
            pass

    class Speech(FakeSpeech):
        def close(self):
            pass

    def forbidden(config):
        pytest.fail("unrelated model was loaded")

    factories = {stage: forbidden for stage in STAGES}
    factories["speech"] = lambda config: loaded.append("speech") or Speech()
    factories["embedding"] = lambda config: loaded.append("embedding") or Embeddings()
    result = Indexer(store, cfg, factories).run()
    assert result["complete"] == 1 and not result["errors"]
    assert loaded == ["speech", "embedding"]
    for stage, rows in preserved.items():
        assert store.items(video_id, stage=stage) == rows
        assert store.stage(video_id, stage)["checkpoint"] == 99
    assert len(store.items(video_id, stage="speech")) == 6
    assert all(row["id"] != f"v{video_id}:speech:old" for row in store.items(video_id, stage="speech"))


def test_simultaneous_transcripts_from_different_tracks_survive_search_deduplication(speech_setup):
    from video_agent.library import search

    cfg, store, indexer, video_id, _ = speech_setup
    indexer._speech(store.video(video_id), FakeSpeech(), 0)
    store.stage_status(video_id, "speech", "complete")
    result = search(store, cfg, "voice", top_k=10, source="speech", lexical_only=True)
    assert len(result["hits"]) == 6
    for track in (0, 1):
        own = [hit for hit in result["hits"] if hit["audio_track"] == track]
        assert len(own) == 3
        assert {hit["audio_track_title"] for hit in own} == {"Game" if track == 0 else "Microphone"}
