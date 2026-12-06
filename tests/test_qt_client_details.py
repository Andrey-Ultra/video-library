"""Qt requests and evidence browsing remain scoped across asynchronous responses."""

import importlib
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtCore = pytest.importorskip("PySide6.QtCore")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")
ApiClient = importlib.import_module("video_agent.qt_client").ApiClient
qt_details = importlib.import_module("video_agent.qt_details")


def wait_for(qapp, condition):
    deadline = time.monotonic() + 4
    while not condition() and time.monotonic() < deadline:
        qapp.processEvents(QtCore.QEventLoop.ProcessEventsFlag.AllEvents, 25)
        time.sleep(0.005)
    assert condition()


@pytest.fixture
def server():
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            self.respond()

        def do_POST(self):
            self.respond()

        def do_DELETE(self):
            self.respond()

        def respond(self):
            length = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(length)) if length else None
            record = {
                "path": self.path,
                "method": self.command,
                "intent": self.headers.get("X-Video-Agent"),
                "body": body,
            }
            seen.append(record)
            if self.path.startswith("/slow"):
                time.sleep(0.1)
            payload = {"detail": "Folder unavailable"} if self.path.startswith("/error") else record
            data = json.dumps(payload).encode()
            self.send_response(400 if self.path.startswith("/error") else 200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass

    http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    worker = threading.Thread(target=http.serve_forever, daemon=True)
    worker.start()
    yield f"http://127.0.0.1:{http.server_port}", seen
    http.shutdown()
    http.server_close()
    worker.join(timeout=2)


def test_qt_api_client_encodes_unicode_query_json_body_and_local_intent(qapp, server):
    address, seen = server
    client = ApiClient(address)
    received, errors = [], []
    client.request(
        "echo",
        params={"q": "русский & voice", "audio_track": 1},
        on_success=received.append,
        on_error=errors.append,
    )
    wait_for(qapp, lambda: bool(received or errors))
    assert not errors and received[0]["intent"] == "local"
    assert "audio_track=1" in received[0]["path"] and "%26" in received[0]["path"]
    client.request(
        "remove",
        method="DELETE",
        body={"confirmed": True},
        on_success=received.append,
        on_error=errors.append,
    )
    wait_for(qapp, lambda: len(received) == 2 or bool(errors))
    assert not errors and seen[-1]["method"] == "DELETE" and seen[-1]["body"] == {"confirmed": True}
    client.close()


def test_qt_api_errors_are_readable_and_cancelled_requests_do_not_call_owners(qapp, server):
    address, seen = server
    client = ApiClient(address)
    errors, successes = [], []
    client.request("error", on_error=errors.append)
    wait_for(qapp, lambda: bool(errors))
    assert errors == ["Folder unavailable"]
    reply = client.request("slow", on_success=successes.append, on_error=errors.append)
    wait_for(qapp, lambda: any(record["path"] == "/slow" for record in seen))
    finished = []
    reply.finished.connect(lambda: finished.append(True))
    client.abort(reply)
    wait_for(qapp, lambda: bool(finished))
    assert successes == [] and errors == ["Folder unavailable"]
    client.close()


class FakeClient:
    def __init__(self):
        self.requests = []

    def request(self, path, **kwargs):
        reply = {"path": path, **kwargs}
        self.requests.append(reply)
        return reply

    def abort(self, reply):
        if reply:
            reply["aborted"] = True


def video():
    return {
        "id": 4,
        "path": "/footage/clip.mp4",
        "fingerprint": "fp",
        "source_available": False,
        "summary": "Saved summary",
        "counts": {"speech": 3},
        "stages": [],
        "metadata": {
            "duration_ms": 6000,
            "width": 1920,
            "height": 1080,
            "fps": 30,
            "audio_tracks": [{"index": 0, "title": "Game"}, {"index": 1, "title": "Voice"}],
        },
    }


def node(identity="voice", track=1):
    return {
        "id": identity,
        "kind": "speech",
        "start_ms": 1000,
        "end_ms": 2000,
        "text": identity,
        "payload": {"audio_track": track},
    }


def test_details_track_changes_and_tabs_reject_older_listing_pages(qapp):
    client = FakeClient()
    window = qt_details.ClipDetailsWindow(client, "first-library", 4, enable_playback=False)
    client.requests[-1]["on_success"](video())
    window.tabs.setCurrentIndex(3)
    all_tracks = client.requests[-1]
    window.track_picker.setCurrentIndex(2)
    voice = client.requests[-1]
    assert voice["params"]["audio_track"] == 1 and voice["params"]["offset"] == 0
    voice["on_success"]({"items": [node()], "total": 2})
    all_tracks["on_success"]({"items": [node("old game", 0)], "total": 10})
    assert [row["id"] for row in window._rows] == ["voice"]
    window._list_observations(more=True)
    more_voice = client.requests[-1]
    assert more_voice["params"]["offset"] == 1 and more_voice["params"]["audio_track"] == 1
    window.tabs.setCurrentIndex(2)
    visual = client.requests[-1]
    more_voice["on_success"]({"items": [node("late voice")], "total": 2})
    visual["on_success"]({"items": [], "total": 0})
    assert not window._rows and visual["params"]["kind"] == "window"
    assert "audio_track" not in visual["params"]
    assert all(
        request["path"].startswith("api/libraries/first-library/videos/4") for request in client.requests
    )
    window.close()


def test_details_new_selection_and_close_ignore_late_evidence(qapp):
    client = FakeClient()
    window = qt_details.ClipDetailsWindow(client, "library", 4, enable_playback=False)
    client.requests[-1]["on_success"](video())
    window._select_node(node("old"))
    old = client.requests[-1]
    window._select_node(node("new"))
    current = client.requests[-1]
    current["on_success"](node("new"))
    old["on_success"](node("old"))
    assert "new" in window.selected_text.text() and "old" not in window.selected_text.text()
    window.close()
    current["on_success"](node("after close"))
    assert window._closed


def test_late_tree_page_does_not_replace_speech_status(qapp):
    client = FakeClient()
    window = qt_details.ClipDetailsWindow(client, "library", 4, enable_playback=False)
    client.requests[-1]["on_success"](video())
    window.tabs.setCurrentIndex(1)
    tree = client.requests[-1]
    window.tabs.setCurrentIndex(3)
    speech = client.requests[-1]
    speech["on_success"]({"items": [node()], "total": 1})
    tree["on_success"]({"items": [], "total": 0})
    assert window.page_label.text() == "1 saved observations · 1 shown"
    window.close()


def test_original_can_be_reopened_after_drive_reconnect_without_losing_evidence(qapp):
    class Player:
        def __init__(self):
            self.sources = []

        def setSource(self, source):
            self.sources.append(source)

        def pause(self):
            pass

        def stop(self):
            pass

    client = FakeClient()
    window = qt_details.ClipDetailsWindow(client, "library", 4, enable_playback=False)
    player = Player()
    window.player = player
    available = video()
    available["source_available"] = True
    window._loaded(available)
    assert player.sources[-1].toLocalFile() == available["path"]
    window._loaded(video())
    assert player.sources[-1].isEmpty() and window.video["summary"] == "Saved summary"
    window._loaded(available)
    assert player.sources[-1].toLocalFile() == available["path"]
    window.close()
