<p align="center">
  <img src="docs/brand/vl.svg" width="80" height="80" alt="Video library logo">
</p>

<h1 align="center">Video library</h1>

<p align="center"><b>Your footage, searchable.</b></p>
<p align="center">Find scenes, speech and on-screen text. Let your AI agent explore the original footage.</p>

<p align="center">
  <a href="#explore-your-footage">Explore</a> ·
  <a href="#built-for-ai-agents">MCP in action</a> ·
  <a href="#get-started">Get started</a> ·
  <a href="docs/PLATFORMS.md">Platform guide</a>
</p>

<p align="center"><sub>Early alpha · Local models · macOS / Windows / Linux · MIT</sub></p>

<p align="center">
  <img src="docs/images/library-overview.png" width="100%" alt="Video library on macOS, showing two indexed videos and coverage for scenes, speech, text, events and search">
</p>

Video library turns video folders into a local, searchable index. Browse saved
observations, follow timestamps back to the source, or connect an AI agent through
**MCP**. Source videos stay unchanged.

## Explore your footage

- **See, hear, read.** Visual descriptions, transcripts for each audio track, and on-screen text.
- **Follow the story.** Summaries, episodes, events and sampled windows, with source playback alongside.
- **Keep your progress.** Queue folders, pause processing and resume from saved checkpoints.

Local models process footage on your computer. Optional API backends send content
to the server you configure.

<details>
<summary><b>A closer look: video tree and speech</b></summary>

<p align="center">
  <img src="docs/images/video-tree.png" width="100%" alt="An expanded video tree with episodes, events, sampled windows and source playback">
  <sub>Explore a video from its summary down to individual observations.</sub>
</p>

<p align="center">
  <img src="docs/images/speech-transcript.png" width="100%" alt="English speech observations with timestamps and the selected passage beside the source video">
  <sub>Inspect timestamped speech and play the selected passage.</sub>
</p>

</details>

## Built for AI agents

### Find a moment. See the evidence.

> Which video shows someone buying Oreo cookies? Give me the timestamp and show the original frame.

An MCP-connected agent can search across libraries, inspect observations and
retrieve source frames. In this example, it finds **testA_4.mp4 at 01:28** and
shows the Oreo box at checkout.

<p align="center">
  <img src="docs/images/mcp-search.png" width="100%" alt="An agent using Video Library MCP to find Oreo cookies in testA_4.mp4 at 01:28 and display the original checkout frame">
</p>

### From footage to a first cut

> Explore my chill library and create a calm, cozy, one-minute vertical short in FilmCraft.

Connect [FilmCraft](https://github.com/storytold/filmcraft) through its own MCP
server, and the same agent can take discovered moments into an editable timeline.
**Video library finds the footage; FilmCraft handles the edit.**

<p align="center">
  <img src="docs/images/filmcraft-workflow.png" width="100%" alt="FilmCraft and an agent chat showing Small Moments, a one-minute vertical edit assembled from the chill library, with video clips and source audio on the timeline">
  <sub>Small Moments: a one-minute 9:16 edit from the chill library. Two independent apps, connected through an agent.</sub>
</p>

## Get started

**Mac:** Apple Silicon, macOS 14+, Python 3.12, FFmpeg and Command Line Tools.
From the repository folder:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e '.[mac]'
python main.py ui
```

**Add folder → choose models → Download → Start indexing.**
Open **Connect your agent** for MCP setup. Models are downloaded separately.

| Platform | Interface | Local processing |
|---|---|---|
| macOS | SwiftUI | MLX · Parakeet · Apple Vision |
| Windows / Linux | HTML desktop · WebView2 / WebKitGTK | CPU or NVIDIA CUDA presets |

For Windows/Linux, install `.[desktop,cpu]` or `.[desktop,cuda]`.
Follow the [platform guide](docs/PLATFORMS.md) for setup and CUDA requirements.

## Status & documentation

**Early alpha**, tested on Mac mini M4 / 16 GB. Windows/Linux and NVIDIA hardware
validation is pending. Installation is from source; standalone installers are not
available yet. AI observations are approximate, and sampling can miss brief events.

[Usage & MCP (Russian)](docs/USAGE.md) · [Platform setup](docs/PLATFORMS.md) ·
[Development](docs/DEVELOPMENT.md) · [Historical benchmarks](BENCHMARKS.md)

Bug reports with your platform, settings and reproduction steps are welcome.

---

Built with **OpenAI Codex**. Author's rough estimate: **30% human, 70% Codex**.

[MIT License](LICENSE).
