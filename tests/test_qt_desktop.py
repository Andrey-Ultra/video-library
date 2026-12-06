"""Portable desktop behavior without models or access to user libraries."""

import os
import sys
import time
from copy import deepcopy
from dataclasses import asdict
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")
from PySide6.QtCore import QCoreApplication, QEvent, QProcess, Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QMainWindow

from video_agent import desktop
from video_agent.config import load_config
from video_agent.qt_desktop import LibraryWindow, eta_label, stage_ready, video_status


@pytest.fixture
def window(qapp, tmp_path):
    result = LibraryWindow(tmp_path / "state", autostart=False)
    result.timer.stop()
    yield result
    result.close()
    qapp.processEvents()


def sample():
    cfg = asdict(load_config(profile="cpu"))
    lib = {"id": "one", "path": "/sample/Footage", "config": cfg}
    videos = [
        {
            "id": 1,
            "path": "/sample/Footage/interview.mp4",
            "fingerprint": "one",
            "metadata": {"duration_ms": 60000, "width": 1920, "height": 1080},
            "stages": [{"name": "speech", "status": "complete"}],
            "needs_index": True,
            "outdated": [],
        },
        {
            "id": 2,
            "path": "/sample/Footage/landscape.mp4",
            "fingerprint": "two",
            "metadata": {"duration_ms": 30000},
            "stages": [{"name": "visual", "status": "complete"}],
            "needs_index": False,
            "outdated": [],
        },
    ]
    return {
        "active_id": "one",
        "active": lib,
        "libraries": [lib],
        "videos": videos,
        "item_count": 12,
        "queue": {"jobs": [], "paused": False, "running": None},
    }


def test_library_snapshot_filters_and_completed_layers_preserve_selection(window):
    state = sample()
    window.apply_state(state)
    assert window.table.rowCount() == 2
    assert stage_ready(state["videos"][0], "speech")
    assert video_status(state["videos"][0]) == "Pending"
    window.table.selectRow(0)
    window.filter.setText("interview")
    assert not window.table.isRowHidden(0) and window.table.isRowHidden(1)
    window.filter.clear()
    window.status_filter.setCurrentText("Indexed")
    assert window.table.isRowHidden(0) and not window.table.isRowHidden(1)
    state["videos"][0]["outdated"] = ["speech"]
    assert not stage_ready(state["videos"][0], "speech")
    assert eta_label({"eta_s": 3600}) == "~1h 0m remaining"


def test_sidebar_refreshes_saved_configuration_and_blocks_busy_settings(window):
    state = sample()
    window.apply_state(state)
    changed = deepcopy(state)
    changed["libraries"][0]["config"]["proxy"]["resolution"] = "720p"
    changed["queue"]["jobs"] = [
        {"id": "work", "library_id": "one", "folder": "/sample/Footage", "kind": "index", "status": "running"}
    ]
    window.apply_state(changed)
    saved = window.libraries.item(0).data(Qt.ItemDataRole.UserRole)
    assert saved["config"]["proxy"]["resolution"] == "720p"
    assert not window.settings_button.isEnabled() and not window.refresh.isEnabled()
    assert window.library_running("one") and not window.library_running("other")


def test_stale_poll_does_not_replace_newer_folder_and_failures_keep_saved_snapshot(window):
    state = sample()
    window.apply_state(state)
    window._poll_token = 2
    window._received({"videos": []}, 1)
    assert window.table.rowCount() == 2
    window._failed("Request timed out", 2)
    assert window.table.rowCount() == 2
    assert "Retrying" in window.notice.text()
    window._received(state, 2)
    assert not window.notice.isVisible()


def test_qt_service_opens_empty_temporary_registry_and_quits_cleanly(qapp, tmp_path):
    result = LibraryWindow(tmp_path / "isolated-state")
    result.show()
    try:
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline and "libraries" not in result.state:
            qapp.processEvents()
            time.sleep(0.01)
        assert "libraries" in result.state, result.notice.text()
        assert result.state["libraries"] == []
        assert result.process.state() == QProcess.ProcessState.Running
    finally:
        result.close()
        qapp.processEvents()
    assert result.process.state() == QProcess.ProcessState.NotRunning


@pytest.mark.parametrize("system", ["Windows", "Linux"])
def test_auto_launcher_selects_qt_on_portable_platforms(monkeypatch, tmp_path, system):
    calls = []
    monkeypatch.setattr(desktop.platform, "system", lambda: system)
    monkeypatch.setitem(
        sys.modules, "video_agent.qt_desktop", SimpleNamespace(run=lambda state: calls.append(state) or 9)
    )
    assert desktop.launch(tmp_path) == 9 and calls == [tmp_path]


def test_mac_default_remains_swift_and_explicit_qt_is_available(monkeypatch, tmp_path):
    commands = []
    monkeypatch.setattr(desktop.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(desktop.subprocess, "run", lambda command, **_: commands.append(command))
    assert desktop.launch(tmp_path) == 0
    assert commands[0][1].endswith("scripts/build_desktop.py")
    assert commands[1][0] == "/usr/bin/open" and commands[1][1].endswith("Video library.app")
    monkeypatch.setitem(sys.modules, "video_agent.qt_desktop", SimpleNamespace(run=lambda state: 7))
    assert desktop.launch(tmp_path, interface="qt") == 7


@pytest.mark.parametrize(
    "resources",
    [
        {"required": ["missing-entry"], "models": []},
        {"required": [], "models": [], "backend_choices": {"visual": ["mlx"]}},
    ],
)
def test_enqueue_checks_missing_inventory_entries_and_platform_backends(window, resources):
    library = sample()["active"]
    shown, mutations = [], []
    window.client = SimpleNamespace(request=lambda path, **kwargs: kwargs["on_success"](resources))
    window.show_settings = lambda inspection, **kwargs: shown.append(inspection)
    window._mutate = lambda *args, **kwargs: mutations.append(args)
    window._check_models_and_enqueue(library)
    assert shown and not mutations
    window.client = None


def test_closed_clip_is_removed_before_main_window_shutdown(qapp, window, monkeypatch):
    from video_agent import qt_desktop

    class Child(QMainWindow):
        def __init__(self, _client, _library, _video, parent):
            super().__init__(parent)
            self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)

    monkeypatch.setattr(qt_desktop, "ClipDetailsWindow", Child)
    closed = []
    window.apply_state(sample())
    window.client = SimpleNamespace(close=lambda: closed.append(True))
    window.open_clip(0)
    child = window._windows[0]
    child.close()
    QCoreApplication.sendPostedEvents(child, QEvent.Type.DeferredDelete)
    assert window._windows == []
    window.close()
    assert closed == [True]
    window.client = None


def test_library_switch_clears_previous_sources_thumbnail(window):
    first = sample()
    image = QPixmap(24, 24)
    image.fill(Qt.GlobalColor.cyan)
    window._thumbs[("one", 1, "one")] = image
    window.apply_state(first)
    assert not window.table.item(0, 0).data(Qt.ItemDataRole.DecorationRole).isNull()
    second = deepcopy(first)
    second["active_id"] = second["active"]["id"] = "offline-library"
    second["active"]["path"] = "/offline/Other"
    window.apply_state(second)
    assert window.table.item(0, 0).data(Qt.ItemDataRole.DecorationRole) is None


def test_saved_cuda_library_opens_settings_when_gpu_is_unavailable(window):
    library = sample()["active"]
    library["config"] = asdict(load_config(profile="cuda"))
    shown, mutations = [], []
    resources = {"hardware": {"cuda_available": False}, "required": [], "models": []}
    window.client = SimpleNamespace(request=lambda path, **kwargs: kwargs["on_success"](resources))
    window.show_settings = lambda inspection, **kwargs: shown.append(inspection)
    window._mutate = lambda *args, **kwargs: mutations.append(args)
    window._check_models_and_enqueue(library)
    assert shown and not mutations
    window.client = None


def test_completed_imported_mac_folder_opens_without_model_setup_or_queue(window):
    cfg = asdict(load_config(profile="mac"))
    inspection = {"path": "/media/chill", "config": cfg, "has_saved_config": True, "needs_resume": False}
    actions, dialogs = [], []
    window._mutate = lambda *args, **kwargs: actions.append((args, kwargs))
    window.show_settings = lambda *args, **kwargs: dialogs.append((args, kwargs))
    window._check_models_and_enqueue = lambda *args: pytest.fail("Viewing must not check or load models")
    window._inspected(inspection)
    assert actions == [(("api/libraries", {"path": "/media/chill"}), {})]
    assert not dialogs


def test_unfinished_imported_mac_folder_requires_compatible_processing_settings(window):
    inspection = {
        "path": "/media/chill",
        "config": asdict(load_config(profile="mac")),
        "has_saved_config": True,
        "needs_resume": True,
    }
    actions, dialogs = [], []
    window._mutate = lambda *args, **kwargs: actions.append((args, kwargs))
    window.show_settings = lambda *args, **kwargs: dialogs.append((args, kwargs))
    window._inspected(inspection)
    assert not actions and dialogs == [((inspection,), {"initial": True})]
