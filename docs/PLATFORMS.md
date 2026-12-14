# Platform setup

The Python service, folder index, queue and MCP tools are shared. Each platform
uses its own interface and model defaults:

| Platform | Default interface | Local processing |
|---|---|---|
| Apple Silicon macOS 14+ | Native SwiftUI | MLX, Parakeet MLX, Apple Vision |
| Windows | HTML · WebView2 | CPU or NVIDIA CUDA |
| Linux desktop | HTML · WebKitGTK | CPU or NVIDIA CUDA |

The native Mac app and HTML desktop share the same Python service and index.
The HTML view runs in a local window. No internet connection is needed to
browse an existing index. Windows/Linux hardware and CUDA validation are pending.

## Windows (CPU)

Install Python **3.12** and FFmpeg; both `ffmpeg` and `ffprobe` must be on PATH.
Install the Microsoft Edge WebView2 Runtime if missing.
From the repository folder in PowerShell:

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install -e ".[desktop,cpu]"
.venv\Scripts\python.exe main.py ui
```

Using the environment's Python directly avoids PowerShell activation policy
changes. Paths with spaces and non-Latin characters are supported.

## Linux (CPU)

Install Python **3.12**, its `venv` support, FFmpeg and GTK 3, PyGObject and WebKitGTK 4.1.
For example on Ubuntu 24.04 with the distribution Python, install
`python3-venv python3-gi python3-gi-cairo gir1.2-gtk-3.0 gir1.2-webkit2-4.1 ffmpeg`.
Expose system GI bindings in this virtual environment. Use a graphical session:

```bash
python3.12 -m venv --system-site-packages .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -e '.[desktop,cpu]'
.venv/bin/python main.py ui
```

## NVIDIA CUDA

Create the same environment, then install the CUDA-enabled PyTorch build using
the command from the [official PyTorch selector](https://pytorch.org/get-started/locally/)
for your operating system and driver. Run that command with this environment's
Python (`python -m pip ...`). Install `.[desktop,cuda]` instead of `.[desktop,cpu]`.
The two extras provide the same Python packages; the PyTorch wheel and the saved
CPU/CUDA preset determine which device is used.

Speech uses faster-whisper / CTranslate2, whose CUDA and cuDNN runtime requirements
also need to match. Follow the [faster-whisper GPU installation instructions](https://github.com/SYSTRAN/faster-whisper#gpu).
Check the environment before selecting CUDA:

```bash
python -c "import torch; print(torch.cuda.is_available())"
```

Selecting CUDA does not silently fall back to CPU when the device is unavailable.
Choose **CPU** in the indexing settings for machines without a supported NVIDIA
GPU, or when GPU memory is insufficient.

## Presets and models

In the app, choose **Add folder**, select a **CPU** or **CUDA** preset, download
its models, then start indexing. Downloads are local and resumable; model weights
are not bundled. The answer model is optional for indexing and can be downloaded
separately for CLI answers. EasyOCR manages its own small recognition weights.

| Stage | CPU preset | CUDA preset |
|---|---|---|
| Visual understanding | SmolVLM 500M | Qwen3-VL 2B |
| Speech | faster-whisper small / int8 | faster-whisper large-v3-turbo / float16 |
| On-screen text | EasyOCR CPU | EasyOCR CUDA |
| Semantic search | Multilingual MiniLM | Qwen3 Embedding 0.6B |
| CLI answers | Qwen3 0.6B | Qwen3 1.7B |

CPU uses lighter models and smaller visual samples. Presets keep the selected
proxy settings. Sampling, language, proxy and layer controls are in Index settings.
The CLI configuration file also supports custom repositories and API endpoints.

The HTML interface includes folder management, model downloads, queue controls,
logs, playback, speech track filters, text, visual observations and the event tree.
Playback depends on installed codecs. Open an observation to inspect its original
frame if playback fails. Search uses words by default. Clear **Words only** for
hybrid retrieval with a compatible local encoder.

## Saved state and compatibility

Indexes stay inside each video folder. Removing a folder from the sidebar keeps
its index and works even when the drive is disconnected. Deleting its index is a
separate operation and requires access to the drive. Source videos are unchanged.

The registry and queue keep their existing paths under
`%LOCALAPPDATA%/Video library/state` or `$XDG_DATA_HOME/Video library/state`
(default Linux root `~/.local/share`). Use `--state-dir PATH` to select an explicit
registry. **Connect your agent** copies MCP settings for that same registry.
Closing the interface stops its HTTP service; the detached indexing worker keeps
running. Checkpoints survive worker interruption and can be resumed.

A completed Mac-created index opens on Windows/Linux for browsing without MLX,
Apple Vision, model downloads or a queued indexing job. Source paths are resolved
relative to the opened folder, so a different drive mount does not require reindexing.
Saved observations, transcripts, trees, playback and word searches remain available;
semantic queries still require a compatible query encoder.

New or changed sources and unfinished stages require processing. Choose a compatible
CPU/CUDA configuration before starting or resuming indexing: changing model/backend/sampling
rebuilds the affected layers and their dependents. Existing Mac configuration fingerprints
are preserved; adding portable device fields does not invalidate Mac indexes.

`python main.py ui` chooses SwiftUI on Mac and HTML elsewhere. To preview
the HTML shell on Mac, install `.[desktop]` and run `python main.py ui --interface web`.
The preview uses Mac model choices and a separate registry. For browsing without
inference packages, installing only `.[desktop]` is sufficient with the system
requirements above. Copy the whole video folder including hidden `.video-library`
after processing stops. Review the layers listed before confirming a rebuild.
Changes to the index on a shared drive are visible to all computers.
