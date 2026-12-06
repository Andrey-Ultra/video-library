<p align="center">
  <img src="docs/brand/vl.svg" width="88" height="88" alt="Video library logo">
</p>

<h1 align="center">Video library</h1>

<p align="center"><b>Find moments in your footage. Let your AI agent explore them.</b></p>
<p align="center">Early alpha · macOS / Windows / Linux · Python + SwiftUI / Qt · MCP</p>

Video library turns video folders into a searchable local index of scenes, speech
and on-screen text, with timestamps back to the original footage. Browse it in
the native Mac app, the Qt app for Windows/Linux, or connect an AI agent through MCP. Your source videos stay unchanged.

<p align="center">
  <img src="docs/images/library-queue.png" width="100%" alt="Video library showing indexed clips and the folder processing queue">
</p>
<p align="center"><sub>Library queue from an earlier development build. The interface is evolving.</sub></p>

<details>
<summary>Clip inspection and playback</summary>

<p align="center">
  <img src="docs/images/clip-details.png" width="100%" alt="Clip inspection with timestamped visual descriptions, video playback and a selected time range">
</p>
<p align="center"><sub>Inspect saved observations and jump to the source footage. Development screenshot.</sub></p>

</details>

## What it does

- Describes scenes, transcribes every audio track separately and recognizes on-screen text.
- Builds event trees and summaries; searches by exact words or meaning.
- Queues multiple folders, saves checkpoints and resumes unfinished work.
- Downloads and manages local models, with platform-specific Mac, CUDA and CPU presets.
- Lets MCP agents choose a library, search observations and inspect source frames.

Local models process footage on your computer. An optional visual API connection sends
sampled frames to the server you choose.

## Status

A working prototype in active development, tested on **Mac mini M4 / 16 GB**.
The Windows/Linux Qt client and local CPU/CUDA backends are implemented; native
Windows/Linux and NVIDIA hardware validation is still pending. Installation is
from source; there is no standalone installer yet.
AI observations can be inaccurate, and frame sampling can miss brief events.

## Get started on Mac

Requires **macOS 14+, Apple Silicon, Python 3.12, FFmpeg and Command Line Tools**.
From the project folder:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e '.[mac]'
python main.py ui
```

**Add folder → choose models → Download → Start indexing.** Models are not bundled.
To connect an agent, open **Connect your agent** in the app.

**Windows / Linux:** install `.[desktop,cpu]` and run `python main.py ui`.
For NVIDIA, install a compatible CUDA PyTorch build and use `.[desktop,cuda]`.
See [platform setup and presets](docs/PLATFORMS.md) for exact steps. Mac keeps
SwiftUI, MLX and Apple Vision by default.

[Usage & MCP (Russian)](docs/USAGE.md) · [Development](docs/DEVELOPMENT.md) · [Historical validation report](BENCHMARKS.md)

## Credits & license

Built with **OpenAI Codex**. The author's rough estimate: **30% human, 70% Codex**.
Released under the [MIT License](LICENSE).
