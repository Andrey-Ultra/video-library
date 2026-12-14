"""HTML desktop shell. The folder picker is available only in the desktop host."""

import os
import platform
import socket
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import uvicorn
from fastapi import HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import media
from .app import create_app
from .store import Store


def state_directory():
    # Keep the previous AppLocalDataLocation registry on Windows and Linux.
    home = Path.home()
    if platform.system() == "Windows":
        root = Path(os.getenv("LOCALAPPDATA") or home / "AppData/Local")
    elif platform.system() == "Darwin":
        root = home / "Library/Application Support"
    else:
        root = Path(os.getenv("XDG_DATA_HOME") or home / ".local/share")
    return root / "Video library" / "state"


def web_app(directory, pick_folder=None):
    app = create_app(directory)

    @app.middleware("http")
    async def restrict(request: Request, call_next):
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
        )
        response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.post("/api/pick-folder")
    def choose_directory():
        if not pick_folder:
            raise ValueError("Enter the full folder path here.")
        return {"path": pick_folder()}

    @app.api_route("/api/libraries/{library_id}/videos/{video_id}/source", methods=["GET", "HEAD"])
    def source(library_id: str, video_id: int):
        folder = Path(app.state.registry.library(library_id)["path"]).resolve()
        with Store(folder, create=False) as store:
            video = store.video(video_id)
            path = Path(video["path"]).resolve()
            if (
                not path.is_relative_to(folder)
                or path.suffix.lower() not in media.EXTENSIONS
                or not path.is_file()
                or media.fingerprint(path) != video["fingerprint"]
            ):
                raise HTTPException(404, "Source unavailable or changed")
        # FileResponse supports range requests for seeking. Never serve active content.
        types = {".webm": "webm", ".mov": "quicktime", ".mkv": "x-matroska", ".avi": "x-msvideo"}
        return FileResponse(path, media_type="video/" + types.get(path.suffix.lower(), "mp4"))

    app.mount("/desktop", StaticFiles(directory=Path(__file__).with_name("web"), html=True))
    return app


@contextmanager
def local_service(directory, pick_folder=None):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(web_app(directory, pick_folder), log_level="warning"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 30
            while not server.started:
                if not thread.is_alive() or time.monotonic() > deadline:
                    raise RuntimeError("Could not start the local Video library service")
                time.sleep(0.02)
            yield f"http://127.0.0.1:{listener.getsockname()[1]}/desktop/"
        finally:
            server.should_exit = True
            thread.join(5)


def run(state_dir=None):
    try:
        import webview
    except ImportError as exc:
        raise RuntimeError("Install the desktop extra with pip install -e '.[desktop]'") from exc

    def pick_folder():
        paths = window.create_file_dialog(webview.FileDialog.FOLDER)
        return paths[0] if paths else None

    with local_service(state_dir or state_directory(), pick_folder) as url:
        window = webview.create_window(
            "Video library", url, width=1280, height=830, min_size=(900, 600), background_color="#1d1d1d"
        )

        webview.start(gui={"Windows": "edgechromium", "Linux": "gtk"}.get(platform.system()))
    return 0
