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
| Model catalog and platform recommendations | `model_catalog.py` |
| Local model file checks without loading weights | `model_cache.py` |
| Background downloads and model removal | `model_assets.py` |
| HTTP routes / interface state snapshots | `app.py` / `view_state.py` |
| MCP | `server.py` |
| HTML desktop host, library, clip and settings views | `video_agent/web_desktop.py`, `video_agent/web/` |
| OS locks, detached workers and parent monitoring | `video_agent/platform_support.py` |
| Native Mac windows and application state | `desktop/Sources/Service.swift`, `DetailView.swift` |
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


## Long indexing runs

Semantic indexing visits observations, not just videos. Dense OCR at one frame
per second can produce hundreds of thousands of long texts. Log per-file missing
vector counts and separate model/commit durations before attributing slowdowns to
SQLite or changing sampling quality. Resume counters refer to new rows in that
pass; existing vectors are retained. Hierarchy descriptions retry invalid or
truncated JSON once with a larger output budget and identical evidence; runtime
failures still propagate, and persistent invalid output stays failed.


## Windows/Linux desktop

SwiftUI and the HTML desktop share the same service, storage, model catalog and
workers on one branch. The desktop extra supplies pywebview. HTML, CSS and JS
are package data in `video_agent/web` and need no build step or external CDN.
The host binds a loopback port and adds the static UI, native picker and range
playback routes. Keep all library-specific requests pinned to IDs. Ignore stale
responses when a folder, tab or selection changes. Treat observations as plain text.

Use `python main.py ui --interface web --state-dir PATH` for an isolated preview.
The CI matrix exercises API, model selection, range playback and host lifecycle
with a test window. Actual WebView renderers and GPU inference need platform testing.
`platform_support` owns Windows locks and worker handoff; avoid adding direct `fcntl`, `pass_fds` or Unix parent assumptions
outside that module. Keep legacy Mac layer fingerprints unchanged.


## Reading indexes made on another platform

Completed evidence remains readable when its original model runtime is unavailable.
`saved_index.read_compatibility` keeps saved signatures for matching processing settings
in read-only views independently of local package versions; indexing still uses the strict versioned signatures in `signatures.py`.
Opening a completed folder never downloads models or enqueues work. Folder inspection
checks for new/changed sources and unfinished stages before proposing processing.
Unchanged configuration saves preserve legacy records with omitted default fields.

`saved_index.SourcePaths` resolves saved paths against the currently opened root without
rewriting the index. New synchronization records `source_root`; legacy indexes infer a
common source ancestor. File availability and fingerprints are still checked before
playback/frame inspection. Tests use synthetic Mac-to-Linux/Windows paths and verify
that opening, browsing and saving unchanged settings preserve evidence and checkpoints.
