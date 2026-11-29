"""Real-container checks for independent audio streams on the video timeline."""

import shutil
import subprocess
import wave

import numpy as np
import pytest

from video_agent import media


@pytest.fixture(params=[16000, 44100, 48000], ids=["16kHz", "44.1kHz", "48kHz"])
def multitrack_video(tmp_path, request):
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("FFmpeg and FFprobe are required")
    path = tmp_path / "two-tracks.mov"
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-hide_banner",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=80x60:rate=5:duration=4",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:sample_rate={request.param}:duration=4",
            "-itsoffset",
            "1",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=880:sample_rate={request.param}:duration=1.5",
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-map",
            "2:a:0",
            "-c:v",
            "mpeg4",
            "-c:a",
            "pcm_s16le",
            "-threads",
            "1",
            "-metadata:s:a:0",
            "title=Game",
            "-metadata:s:a:0",
            "language=eng",
            "-metadata:s:a:1",
            "title=Microphone",
            "-metadata:s:a:1",
            "language=rus",
            str(path),
        ],
        check=True,
    )
    return path


def samples(path):
    with wave.open(str(path), "rb") as audio:
        assert audio.getnchannels() == 1
        assert audio.getframerate() == 16000
        assert audio.getsampwidth() == 2
        return np.frombuffer(audio.readframes(audio.getnframes()), dtype="<i2").astype(np.float64)


def rms(values):
    return float(np.sqrt(np.mean(values**2)))


def frequency(values):
    spectrum = np.abs(np.fft.rfft(values))
    return int(round(np.argmax(spectrum) * 16000 / len(values)))


def test_metadata_enumerates_all_audio_tracks_with_relative_indexes(multitrack_video):
    info = media.metadata(multitrack_video)
    tracks = info["audio_tracks"]
    assert info["has_audio"] and info["duration_ms"] == 4000
    assert [track["index"] for track in tracks] == [0, 1]
    assert [track["stream_index"] for track in tracks] == [1, 2]
    assert [track["title"] for track in tracks] == ["Game", "Microphone"]
    assert [track["language"] for track in tracks] == ["eng", "rus"]
    assert all(track["channels"] == 1 for track in tracks)
    assert tracks[0]["sample_rate"] == tracks[1]["sample_rate"]
    assert tracks[0]["sample_rate"] in {16000, 44100, 48000}
    assert tracks[0]["start_ms"] == 0
    assert tracks[1]["start_ms"] == 1000 and tracks[1]["duration_ms"] == 1500


def test_audio_tracks_are_extracted_independently_and_default_is_first(multitrack_video, tmp_path):
    original = multitrack_video.read_bytes()
    default, game, microphone = (tmp_path / name for name in ("default.wav", "game.wav", "mic.wav"))
    media.audio_chunk(multitrack_video, default, 1.2, 0.5)
    media.audio_chunk(multitrack_video, game, 1.2, 0.5, audio_track=0)
    media.audio_chunk(multitrack_video, microphone, 1.2, 0.5, audio_track=1)
    assert np.array_equal(samples(default), samples(game))
    assert len(samples(game)) == len(samples(microphone)) == 8000
    assert frequency(samples(game)) == 440
    assert frequency(samples(microphone)) == 880
    assert multitrack_video.read_bytes() == original


def test_delayed_short_track_is_padded_on_video_timeline(multitrack_video, tmp_path):
    output = tmp_path / "delayed.wav"
    media.audio_chunk(multitrack_video, output, 0, 4, audio_track=1)
    data = samples(output)
    assert len(data) == 64000
    assert rms(data[:12800]) < 1  # before 0.8 s: track has not started
    assert frequency(data[19200:35200]) == 880  # 1.2–2.2 s: actual second-track audio
    assert rms(data[44800:]) < 1  # after 2.8 s: short track has ended


def test_chunk_after_audio_track_end_is_silence_not_shifted_audio(multitrack_video, tmp_path):
    output = tmp_path / "after-end.wav"
    media.audio_chunk(multitrack_video, output, 3, 0.5, audio_track=1)
    data = samples(output)
    assert len(data) == 8000 and rms(data) < 1


@pytest.mark.parametrize("track", [-1, 2, True, "1"])
def test_invalid_audio_track_is_rejected_without_output(multitrack_video, tmp_path, track):
    output = tmp_path / "invalid.wav"
    with pytest.raises(ValueError):
        media.audio_chunk(multitrack_video, output, 0, 0.5, audio_track=track)
    assert not output.exists()


def test_nonzero_container_origin_keeps_video_relative_audio_timing(multitrack_video, tmp_path):
    shifted = tmp_path / "shifted.mov"
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-hide_banner",
            "-v",
            "error",
            "-y",
            "-i",
            str(multitrack_video),
            "-map",
            "0",
            "-c",
            "copy",
            "-output_ts_offset",
            "5",
            str(shifted),
        ],
        check=True,
    )
    before = shifted.read_bytes()
    info = media.metadata(shifted)
    assert info["audio_tracks"][0]["start_ms"] == 0
    assert info["audio_tracks"][1]["start_ms"] == 1000
    output = tmp_path / "shifted-mic.wav"
    media.audio_chunk(shifted, output, 1.2, 0.5, audio_track=1)
    data = samples(output)
    assert len(data) == 8000 and frequency(data) == 880
    media.audio_chunk(shifted, output, 0, 0.5, audio_track=1)
    assert rms(samples(output)) < 1
    assert shifted.read_bytes() == before


def test_video_without_audio_has_no_tracks_and_cannot_extract_one(multitrack_video, tmp_path):
    silent = tmp_path / "no-audio.mov"
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-hide_banner",
            "-v",
            "error",
            "-y",
            "-i",
            str(multitrack_video),
            "-map",
            "0:v:0",
            "-c",
            "copy",
            str(silent),
        ],
        check=True,
    )
    info = media.metadata(silent)
    assert info["has_audio"] is False and info["audio_tracks"] == []
    output = tmp_path / "absent.wav"
    with pytest.raises(ValueError, match="does not exist"):
        media.audio_chunk(silent, output, 0, 1)
    assert not output.exists()
