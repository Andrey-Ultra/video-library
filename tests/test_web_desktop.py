import platform
import sys
from types import SimpleNamespace
from urllib.request import urlopen

import pytest
from fastapi.testclient import TestClient

from video_agent import desktop, media, web_desktop
from video_agent.app_state import AppState
from video_agent.store import Store


@pytest.mark.parametrize("system,renderer", [("Windows", "edgechromium"), ("Linux", "gtk")])
def test_auto_launch_uses_system_webview(tmp_path, monkeypatch, system, renderer):
    monkeypatch.setattr(platform, "system", lambda: system)
    windows = []

    def create_window(title, url, **kwargs):
        windows.append(url)
        assert title == "Video library"

    def start(gui):
        assert gui == renderer
        with urlopen(windows[0], timeout=5) as response:
            assert b"Video library" in response.read()

    monkeypatch.setitem(sys.modules, "webview", SimpleNamespace(create_window=create_window, start=start))
    assert desktop.launch(tmp_path) == 0
    assert len(windows) == 1


def test_web_shell_and_private_picker(tmp_path):
    with TestClient(web_desktop.web_app(tmp_path, lambda: "clips")) as client:
        response = client.get("/desktop/")
        assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
        assert 'src="app.js"' in response.text
        assert client.get("/desktop/app.js").status_code == 200
        assert client.get("/desktop/style.css").status_code == 200
        assert client.get("/desktop/../web_desktop.py").status_code == 404
        assert client.post("/api/pick-folder").status_code == 403
        headers = {"X-Video-Agent": "local"}
        assert client.post("/api/pick-folder", headers=headers).json() == {"path": "clips"}
        headers["Origin"] = "https://example.org"
        assert client.post("/api/pick-folder", headers=headers).status_code == 403


def test_source_seeking_and_folder_boundary(tmp_path):
    folder = tmp_path / "clips"
    folder.mkdir()
    source = folder / "snow.mp4"
    source.write_bytes(b"0123456789")
    other = tmp_path / "outside.mp4"
    other.write_bytes(b"private")
    directory = tmp_path / "registry"
    library = AppState(directory).select(str(folder))
    with Store(folder) as store:
        store.db.execute("INSERT INTO settings VALUES('source_root',?)", (str(folder),))
        for path in (source, other):
            store.register(path, media.fingerprint(path), {"duration_ms": 2000})
    base = f"/api/libraries/{library['id']}/videos/"
    with TestClient(web_desktop.web_app(directory)) as client:
        response = client.get(base + "1/source", headers={"Range": "bytes=2-5"})
        assert response.status_code == 206 and response.content == b"2345"
        assert client.get(base + "2/source").status_code == 404
        source.write_bytes(b"new")
        assert client.get(base + "1/source").status_code == 404
