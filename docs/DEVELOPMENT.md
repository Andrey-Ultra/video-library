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
| Qt windows, local API client and clip inspection | `video_agent/qt_desktop.py`, `qt_settings.py`, `qt_client.py`, `qt_details.py` |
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

`desktop.launch` chooses Qt outside macOS; the Swift build path remains the Mac
default. Qt uses the same HTTP routes and detached queue workers. Read callbacks
carry request revisions, and cancelled/stale replies must not replace the current
folder, tab, track or selection. The per-user Qt state directory is independent
of the native development registry; tests always pass a temporary one. All Qt
test modules share one session-scoped QApplication, so deferred widget deletion
cannot outlive a per-module application instance.

Install `.[dev,desktop]` to include offscreen Qt checks. Model adapter tests use
fake runtimes and require `huggingface-hub`, without downloading weights. The
Windows/Linux CI matrix exercises API/queue/storage, native OS lock subprocesses,
portable model selection and actual Qt-to-service startup. It does not validate
CUDA inference. `platform_support` owns Windows LockFileEx leases and ready-file
worker handoff; avoid adding direct `fcntl`, `pass_fds` or Unix parent assumptions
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
