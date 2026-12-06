# Platform setup

The Python service, folder index, queue and MCP tools are shared. Each platform
uses its own interface and model defaults:

| Platform | Default interface | Local processing |
|---|---|---|
| Apple Silicon macOS 14+ | Native SwiftUI | MLX, Parakeet MLX, Apple Vision |
| Windows | Qt Widgets / PySide6 | CPU or NVIDIA CUDA |
| Linux desktop | Qt Widgets / PySide6 | CPU or NVIDIA CUDA |

Mac keeps its existing settings and launch path. Windows/Linux are new source
builds: tested with mocked model runtimes and Qt on a Mac; native Windows/Linux
and NVIDIA inference still need hardware validation. No `.exe` or AppImage is
published yet.

![Qt library with synthetic preview data](images/qt-library.png)

Qt preview on synthetic data; this is a real widget render, not a Windows/Linux hardware test.

## Windows (CPU)

Install Python **3.12** and FFmpeg; both `ffmpeg` and `ffprobe` must be on PATH.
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

Install Python **3.12**, its `venv` support, FFmpeg and your distribution's Qt
windowing/OpenGL dependencies. Use a graphical desktop session:

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -e '.[desktop,cpu]'
.venv/bin/python main.py ui
```

The wheels include Qt itself. Minimal Linux installations may additionally need
system libraries listed in [Qt's Linux requirements](https://doc.qt.io/qt-6/linux-requirements.html).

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
separately for MCP answers. EasyOCR manages its own small recognition weights.

| Stage | CPU preset | CUDA preset |
|---|---|---|
| Visual understanding | SmolVLM 500M | Qwen3-VL 2B |
| Speech | faster-whisper small / int8 | faster-whisper large-v3-turbo / float16 |
| On-screen text | EasyOCR CPU | EasyOCR CUDA |
| Semantic search | Multilingual MiniLM | Qwen3 Embedding 0.6B |
| MCP answers | Qwen3 0.6B | Qwen3 1.7B |

CPU uses lighter models and smaller visual samples. Presets keep the selected
proxy settings. Advanced controls allow custom repositories, sampling, language,
devices, disabled stages and optional OpenAI-compatible endpoints. API endpoints
send the requested content to the configured server.

The Qt interface includes folder management, saved progress, model downloads,
queue pause/resume/reordering, logs, clip playback, speech track filters,
on-screen text, visual observations and the event tree. Playback depends on the
platform's codecs; **Open original** can use an external player.

## Saved state and compatibility

Indexes stay inside each video folder. Removing a folder from the sidebar keeps
its index and works even when the drive is disconnected. Deleting its index is a
separate operation and requires access to the drive. Source videos are unchanged.

Qt stores its folder registry and queue under the per-user Qt application-data
location, with a `state` subfolder. Use `--state-dir PATH` to select an explicit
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

`python main.py ui` chooses SwiftUI on Mac and Qt elsewhere. For an explicit Qt
preview on Mac, install `.[desktop]` and run `python main.py ui --interface qt`.
That preview uses the Qt registry; it does not migrate the native app's registry.
