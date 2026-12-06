"""Launch the native desktop executable; never opens a browser or a WebView."""

from __future__ import annotations

import platform
import subprocess
import sys
from pathlib import Path


def launch(state_dir=None, rebuild=False, interface="auto"):
    if interface not in {"auto", "native", "qt"}:
        raise ValueError(f"Unknown desktop interface: {interface}")
    if interface == "qt" or (interface == "auto" and platform.system() != "Darwin"):
        try:
            from .qt_desktop import run
        except ModuleNotFoundError as exc:
            if exc.name and exc.name.startswith("PySide6"):
                raise RuntimeError(
                    "The Qt desktop needs PySide6. Install it with: pip install -e '.[desktop,cpu]'"
                ) from exc
            raise
        return run(state_dir)
    if platform.system() != "Darwin":
        raise RuntimeError("The Swift interface requires macOS. Use --interface qt on Windows/Linux.")
    root = Path(__file__).resolve().parent.parent
    build = [sys.executable, str(root / "scripts" / "build_desktop.py")]
    if rebuild:
        build.append("--force")
    subprocess.run(build, check=True)
    command = ["/usr/bin/open", str(root / "Video library.app")]
    if state_dir:
        command.extend(["--args", "--state-dir", str(Path(state_dir).expanduser().resolve())])
    subprocess.run(command, check=True)
    return 0
