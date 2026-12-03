# Development

The desktop interface targets macOS 14+ on Apple Silicon. Set up the environment:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e '.[mac,dev]'
python scripts/check_project.py
```

`check_project.py` runs Ruff, the full Python test suite and, on macOS, native
checks for interface state and asynchronous responses. `--playback` adds AVPlayer
checks using a short generated video; `--build-desktop` builds the app without
opening it. `--skip-system-ocr` explicitly excludes real system OCR on hosts that
cannot run Apple Vision. These checks do not restart the user's app or queues.
Downloader tests use small synthetic files and do not download model weights.

## Code map

| Area | Files |
|---|---|
| Settings and configuration compatibility | `video_agent/config.py`, `signatures.py` |
| Folder registry, sequential queue and locks | `app_state.py`, `app_worker.py` |
| SQLite, checkpoints and selective layer invalidation | `store.py`, `index_storage.py` |
| Scanning, moves and duplicates | `sync.py`, `media.py` |
| Indexing and tree construction | `pipeline.py`, pure validation in `hierarchy.py` |
| Bounded temporary video cache | `proxy.py` |
| Search and evidence-based answers | `library.py`, `answering.py` |
| Model catalog and Mac recommendations | `model_catalog.py` |
| Local model file checks without loading weights | `model_cache.py` |
| Background downloads and model removal | `model_assets.py` |
| HTTP routes / interface state snapshots | `app.py` / `view_state.py` |
| MCP | `server.py` |
| Native windows and application state | `desktop/Sources/Service.swift`, `DetailView.swift` |
| Settings, proxies and MCP connection | `SettingsView.swift`, `AnalysisProxyPanel.swift`, `MCPView.swift` |
| Protection against stale asynchronous responses | `LatestRequest.swift` |

## Compatibility rules

- Keep source videos unchanged. Temporary proxies and models are stored separately from the index.
- Preserve existing API and MCP fields and identifiers. Internal module moves must
  retain import paths used by clients and tests.
- Change a layer's signature only when its evidence-generation method changes.
  Routine refactoring must not invalidate completed indexing.
- Changing a layer invalidates only that layer and its dependents. Cover this with
  tests, especially when changing speech, trees or search vectors.
- Keep long operations off the main UI thread. Apply read responses only to the
  current request revision; closing the window invalidates pending responses.
- Index writes require the writer lock. UI and MCP reads use a consistent SQLite
  snapshot. The queue and model access use separate, coordinated locks.
- Treat model responses as untrusted data. Invalid grouping must not lose or
  reorder source observations. The fallback tree preserves individual windows and
  is marked `single_window_fallback`; backend errors must still be reported as errors.

Reproduce bugs in a temporary library first. Tests must not access the user's
folders or indexes, require large downloads, or load a heavy model. Separate
checks cover system OCR and AVPlayer.


## Audio track identity

`media.metadata` records `audio_tracks` using zero-based audio ordinals (`0:a:n`),
plus the absolute stream index, title/language, and video-relative offset/duration.
Channels within one stream are not separate tracks. `media.audio_chunk` extracts
one stream into a video-timeline-aligned mono WAV, padding uncovered time with silence.
Shift source timestamps by the chunk start before resampling with `first_pts=0`:
FFmpeg interprets `first_pts` in input samples, so using a 16 kHz output-sample
count there inserts false silence into later chunks of 44.1/48 kHz recordings.
Speech checkpoints count committed `(track, chunk)` pairs. Speech payloads and search
cards retain `audio_track` and `audio_track_title`; legacy speech means track 0.
The speech implementation signature upgrade rebuilds only speech and dependent search.
`AudioTracks.swift` owns native labels and filtered request identities. Its checks
run through `scripts/check_project.py`, alongside real FFmpeg multi-stream fixtures.


## Local service refresh failures

`ServiceConnection.swift` distinguishes a failed state request from a confirmed
local-service process exit. Timeouts and HTTP/decoding failures keep the last
snapshot visible, show a nonmodal retry notice, and clear it after recovery.
Polling backs off from 2 to 10 seconds. Only an exited process produces a modal
reopen message, once per outage. Failed polls log their error domain/code and
process liveness to `.cache/app/desktop-service.log`; never infer the original
cause from the generic alert alone. Stale or cancelled refreshes must not change
connection state. Native checks exercise temporary failures, recovery, and exits.
