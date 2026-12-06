"""Qt Widgets desktop for Windows/Linux; macOS keeps its SwiftUI launcher."""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import OrderedDict
from pathlib import Path

from PySide6.QtCore import QIODevice, QProcess, QProcessEnvironment, QRectF, QSize, QStandardPaths, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QIcon, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSplitter,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .qt_client import ApiClient
from .qt_details import ClipDetailsWindow
from .qt_settings import IndexSettingsDialog

METHODS = [
    ("visual", "V", "Visual understanding"),
    ("speech", "S", "Speech transcription"),
    ("ocr", "T", "On-screen text"),
    ("hierarchy", "H", "Events & video tree"),
    ("embedding", "E", "Semantic search"),
]
STYLE = """
QWidget { background: #191919; color: #dddddd; font-size: 13px; }
QLabel { background: transparent; }
QMainWindow { background: #191919; }
QFrame#sidebar, QListWidget { background: #212121; border: none; }
QListWidget::item { padding: 14px 12px; margin: 3px 4px; border-radius: 6px; }
QListWidget::item:selected { background: #263231; color: #69d6d3; }
QLabel#brand { font-size: 20px; font-weight: 600; }
QLabel#title { font-size: 30px; font-weight: 600; }
QLabel#stat { font-size: 25px; font-weight: 600; }
QLabel#sectionTitle { font-size: 18px; font-weight: 600; }
QLabel#muted { color: #989898; }
QLabel#notice { color: #ecc07d; padding: 4px; }
QFrame#panel, QGroupBox { background: #252525; border: 1px solid #383838; border-radius: 8px; }
QGroupBox { margin-top: 16px; padding: 20px 14px 12px; font-weight: 600; }
QGroupBox::title { subcontrol-origin: margin; left: 14px; padding: 0 4px; }
QGroupBox QWidget { background: transparent; }
QPushButton, QComboBox { background: #303030; border: 1px solid #414141; border-radius: 6px; padding: 9px 13px; }
QPushButton:hover { background: #393939; }
QPushButton:disabled { color: #777777; border-color: #333333; }
QPushButton#primary { background: #66d6d3; color: #102323; border-color: #66d6d3; font-weight: 600; }
QLineEdit, QPlainTextEdit, QSpinBox, QDoubleSpinBox { background: #191919; border: 1px solid #383838; border-radius: 5px; padding: 8px; selection-background-color: #32615f; }
QLineEdit:focus, QComboBox:focus { border-color: #66d6d3; }
QTableWidget { background: #252525; border: none; gridline-color: #3a3a3a; selection-background-color: #293736; }
QTableWidget::item { padding: 8px; border-bottom: 1px solid #3a3a3a; }
QHeaderView::section { background: #252525; color: #999999; border: none; padding: 12px; font-size: 11px; }
QTabWidget::pane { border: none; background: #252525; }
QTabBar::tab { background: #252525; color: #999999; padding: 15px 20px; }
QTabBar::tab:selected { color: #eeeeee; border-bottom: 2px solid #66d6d3; }
QProgressBar { background: #3b3b3b; border: none; border-radius: 4px; min-height: 7px; max-height: 7px; }
QProgressBar::chunk { background: #66d6d3; border-radius: 4px; }
QScrollArea { border: none; }
QScrollBar:vertical { width: 10px; background: #222222; }
QScrollBar::handle:vertical { background: #555555; min-height: 24px; border-radius: 4px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QMenu { background: #303030; border: 1px solid #555555; }
QMenu::item { padding: 9px 20px; }
QMenu::item:selected { background: #356866; }
"""


def duration(seconds):
    value = max(0, int(seconds or 0))
    hours, remainder = divmod(value, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours}h {minutes}m" if hours else f"{minutes}m {secs}s" if minutes else f"{secs}s"


def video_status(video):
    stages = video.get("stages", [])
    if video.get("error") or any(s["status"] == "failed" for s in stages):
        return "Attention"
    if any(s["status"] == "running" for s in stages):
        return "Indexing"
    return "Pending" if video.get("needs_index", True) else "Indexed"


def stage_ready(video, name):
    return name not in video.get("outdated", []) and any(
        s["name"] == name and s["status"] == "complete" for s in video.get("stages", [])
    )


def eta_label(progress):
    if progress.get("eta_s") is not None:
        return "~" + duration(progress["eta_s"]) + " remaining"
    if progress.get("stage_eta_s") is not None:
        name = next(
            (title for key, _, title in METHODS if key == progress.get("stage_eta_name")), "Current stage"
        )
        return "~" + duration(progress["stage_eta_s"]) + " left · " + name
    return "ETA · measuring current stage"


class StageDelegate(QStyledItemDelegate):
    def paint(self, painter, option, index):
        painter.save()
        base = QStyleOptionViewItem(option)
        base.text = ""
        super().paint(painter, base, index)
        video = index.data(Qt.ItemDataRole.UserRole) or {}
        x = option.rect.x() + 8
        for name, letter, _ in METHODS:
            ready = stage_ready(video, name)
            rect = QRectF(x, option.rect.center().y() - 13, 23, 26)
            painter.setBrush(QColor("#2a4140") if ready else QColor("#252525"))
            painter.setPen(QPen(QColor("#3d6866") if ready else QColor("#444444")))
            painter.drawRoundedRect(rect, 4, 4)
            painter.setPen(QColor("#68d7d4") if ready else QColor("#999999"))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, letter)
            x += 27
        painter.restore()


class LibraryWindow(QMainWindow):
    def __init__(self, state_dir=None, *, client=None, autostart=True):
        super().__init__()
        self.setWindowTitle("Video library")
        asset = Path(__file__).parent / "assets" / "vl.svg"
        if not asset.exists():
            asset = Path(__file__).parent.parent / "docs" / "brand" / "vl.svg"
        self.brand_icon = QIcon(str(asset))
        self.setWindowIcon(self.brand_icon)
        self.resize(1380, 900)
        self.setMinimumSize(1080, 700)
        self.setStyleSheet(STYLE)
        self.state, self.videos, self.client = {}, [], client
        self._closing, self._polling, self._poll_token = False, False, 0
        self._poll_reply = None
        self._library_key = None
        self._table_ids = []
        self._thumbs, self._thumb_pending = OrderedDict(), set()
        self._windows, self._dialogs = [], []
        self._stdout = bytearray()
        self.state_dir = (
            Path(state_dir)
            if state_dir
            else Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation))
            / "state"
        )
        self.process = QProcess(self)
        self.process.readyReadStandardOutput.connect(self._service_output)
        self.process.errorOccurred.connect(self._service_error)
        self.process.finished.connect(self._service_finished)
        self._build()
        self.timer = QTimer(self)
        self.timer.setInterval(3000)
        self.timer.timeout.connect(self.poll)
        self.timer.start()
        self.thumb_timer = QTimer(self)
        self.thumb_timer.setSingleShot(True)
        self.thumb_timer.setInterval(80)
        self.thumb_timer.timeout.connect(self._load_visible_thumbnails)
        if client:
            QTimer.singleShot(0, self.poll)
        elif autostart:
            QTimer.singleShot(0, self.start_service)

    @staticmethod
    def label(text, name=None):
        widget = QLabel(text)
        if name:
            widget.setObjectName(name)
        return widget

    @staticmethod
    def button(text, callback, primary=False):
        widget = QPushButton(text)
        if primary:
            widget.setObjectName("primary")
        widget.clicked.connect(callback)
        return widget

    def _build(self):
        root = QWidget()
        self.setCentralWidget(root)
        layout = QHBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(225)
        side = QVBoxLayout(sidebar)
        side.setContentsMargins(18, 30, 18, 20)
        side.setSpacing(18)
        brand = QHBoxLayout()
        logo = QLabel()
        logo.setPixmap(self.brand_icon.pixmap(36, 36))
        brand.addWidget(logo)
        brand.addWidget(self.label("Video library", "brand"))
        brand.addStretch()
        side.addLayout(brand)
        side.addWidget(self.label("LOCAL WORKSPACE", "muted"))
        side.addSpacing(25)
        row = QHBoxLayout()
        row.addWidget(self.label("LIBRARIES", "muted"))
        row.addStretch()
        row.addWidget(self.button("+", self.choose_folder))
        side.addLayout(row)
        self.libraries = QListWidget()
        self.libraries.setSpacing(4)
        self.libraries.currentItemChanged.connect(self._select_library)
        self.libraries.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.libraries.customContextMenuRequested.connect(self._library_menu)
        side.addWidget(self.libraries, 1)
        side.addWidget(self.button("+  Add folder", self.choose_folder))
        side.addWidget(self.label("Stored locally", "muted"))
        side.addWidget(self.button("Connect your agent", self.show_mcp))
        layout.addWidget(sidebar)
        main = QVBoxLayout()
        main.setContentsMargins(28, 20, 28, 18)
        main.setSpacing(16)
        self.path_label = self.label("Choose a folder to begin", "muted")
        self.path_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        main.addWidget(self.path_label)
        self.notice = self.label("", "notice")
        self.notice.setWordWrap(True)
        self.notice.hide()
        main.addWidget(self.notice)
        head = QHBoxLayout()
        text = QVBoxLayout()
        text.addWidget(self.label("YOUR FOOTAGE, UNDERSTOOD", "muted"))
        self.title = self.label("Video library", "title")
        text.addWidget(self.title)
        self.subtitle = self.label("Choose a folder to begin", "muted")
        self.subtitle.setWordWrap(True)
        text.addWidget(self.subtitle)
        head.addLayout(text, 1)
        self.refresh = self.button("Add to queue", self.enqueue)
        head.addWidget(self.refresh)
        main.addLayout(head)
        self.statistics = self.label("0 videos    0s total footage    0 indexed observations", "stat")
        main.addWidget(self.statistics)
        split = QSplitter(Qt.Orientation.Horizontal)
        panel = QFrame()
        panel.setObjectName("panel")
        panel_layout = QVBoxLayout(panel)
        self.tabs = QTabWidget()
        media = QWidget()
        media_layout = QVBoxLayout(media)
        controls = QHBoxLayout()
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filter by filename")
        self.filter.textChanged.connect(self.filter_rows)
        from PySide6.QtWidgets import QComboBox

        self.status_filter = QComboBox()
        self.status_filter.addItems(["All media", "Indexed", "Needs indexing", "Attention"])
        self.status_filter.currentIndexChanged.connect(self.filter_rows)
        controls.addWidget(self.filter, 1)
        controls.addWidget(self.status_filter)
        media_layout.addLayout(controls)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["CLIP", "INDEX LAYERS", "STATUS"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(1, 150)
        self.table.setColumnWidth(2, 110)
        self.table.horizontalHeader().setDefaultAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        self.table.verticalHeader().hide()
        self.table.setShowGrid(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setIconSize(QSize(96, 60))
        self.table.setItemDelegateForColumn(1, StageDelegate(self.table))
        self.table.cellDoubleClicked.connect(self.open_clip)
        self.table.verticalScrollBar().valueChanged.connect(lambda _: self.thumb_timer.start())
        media_layout.addWidget(self.table)
        self.media_count = self.label("Double-click a clip to explore", "muted")
        media_layout.addWidget(self.media_count)
        self.activity = QPlainTextEdit()
        self.activity.setReadOnly(True)
        self.activity.setFont(QFont("monospace", 10))
        self.tabs.addTab(media, "Media · 0")
        self.tabs.addTab(self.activity, "Activity")
        panel_layout.addWidget(self.tabs)
        split.addWidget(panel)
        coverage = QFrame()
        coverage.setObjectName("panel")
        coverage.setMinimumWidth(260)
        coverage.setMaximumWidth(360)
        self.coverage_layout = QVBoxLayout(coverage)
        self.coverage_layout.setContentsMargins(20, 20, 20, 20)
        self.coverage_layout.addWidget(self.label("Index coverage", "sectionTitle"))
        self.coverage_note = self.label("Saved progress and selected settings.", "muted")
        self.coverage_note.setWordWrap(True)
        self.coverage_layout.addWidget(self.coverage_note)
        self.options_summary = self.label("", "muted")
        self.options_summary.setWordWrap(True)
        self.coverage_layout.addWidget(self.options_summary)
        self.coverage_rows = {}
        for name, _, title in METHODS:
            title_label = self.label(title)
            detail = self.label("—", "muted")
            detail.setWordWrap(True)
            self.coverage_layout.addWidget(title_label)
            self.coverage_layout.addWidget(detail)
            self.coverage_rows[name] = detail
            self.coverage_layout.addSpacing(12)
        self.coverage_layout.addStretch()
        self.settings_button = self.button("Indexing settings…", self.edit_settings)
        self.coverage_layout.addWidget(self.settings_button)
        split.addWidget(coverage)
        split.setStretchFactor(0, 1)
        main.addWidget(split, 1)
        self.queue_table = QTableWidget(0, 4)
        self.queue_table.setHorizontalHeaderLabels(["PROCESSING QUEUE", "TASK", "STATUS", "ACTIONS"])
        self.queue_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.queue_table.verticalHeader().hide()
        self.queue_table.setFixedHeight(180)
        self.queue_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.queue_table.hide()
        main.addWidget(self.queue_table)
        dock = QHBoxLayout()
        progress_text = QVBoxLayout()
        self.task_title = self.label("No tasks running")
        self.task_detail = self.label("Queue empty", "muted")
        self.task_detail.setWordWrap(True)
        progress_text.addWidget(self.task_title)
        progress_text.addWidget(self.task_detail)
        dock.addLayout(progress_text, 1)
        progress = QVBoxLayout()
        self.progress_label = self.label("", "muted")
        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.progress.setTextVisible(False)
        self.progress_detail = self.label("", "muted")
        progress.addWidget(self.progress_label)
        progress.addWidget(self.progress)
        progress.addWidget(self.progress_detail)
        dock.addLayout(progress, 2)
        self.queue_toggle = self.button("Queue · 0", self.toggle_queue)
        dock.addWidget(self.queue_toggle)
        self.pause = self.button("Pause queue", self.control_queue, True)
        dock.addWidget(self.pause)
        main.addLayout(dock)
        layout.addLayout(main, 1)
        self.refresh.setEnabled(False)
        self.settings_button.setEnabled(False)

    def start_service(self):
        if self._closing or self.process.state() != QProcess.ProcessState.NotRunning:
            return
        self.state_dir.mkdir(parents=True, exist_ok=True)
        environment = QProcessEnvironment.systemEnvironment()
        environment.insert("PYTHONUTF8", "1")
        environment.insert("PYTHONUNBUFFERED", "1")
        self.process.setProcessEnvironment(environment)
        self.process.setProgram(sys.executable)
        self.process.setWorkingDirectory(str(Path(__file__).resolve().parent.parent))
        self.process.setArguments(
            [
                "-m",
                "video_agent.desktop_service",
                "--state-dir",
                str(self.state_dir.resolve()),
                "--parent-pid",
                str(os.getpid()),
            ]
        )
        self.process.setStandardErrorFile(
            str(self.state_dir / "qt-service.log"), QIODevice.OpenModeFlag.Append
        )
        self._stdout.clear()
        self.set_notice("Opening your video library…")
        self.process.start()

    def _service_output(self):
        self._stdout.extend(bytes(self.process.readAllStandardOutput()))
        if b"\n" not in self._stdout:
            if len(self._stdout) > 8192:
                self.set_notice("The local service returned an invalid startup response.")
            return
        line, _, self._stdout = self._stdout.partition(b"\n")
        try:
            address = json.loads(line)["url"]
            self.client = ApiClient(address, self)
        except (ValueError, KeyError) as exc:
            self.set_notice("Could not connect to the local service: " + str(exc))
            return
        self.poll()

    def _service_error(self, _):
        if not self._closing:
            self.set_notice("Could not start the local service: " + self.process.errorString())

    def _service_finished(self, *_):
        if not self._closing:
            self.set_notice(
                "Local service stopped. Reopen the app to reconnect. Indexing checkpoints are saved."
            )

    def set_notice(self, message):
        self.notice.setText(message)
        self.notice.setVisible(bool(message))

    def poll(self):
        if not self.client or self._closing or self._polling:
            return
        self._polling = True
        self._poll_token += 1
        token = self._poll_token
        self._poll_reply = self.client.request(
            "api/state",
            on_success=lambda state: self._received(state, token),
            on_error=lambda message: self._failed(message, token),
        )

    def _received(self, state, token):
        if token != self._poll_token or self._closing:
            return
        self._polling = False
        self._poll_reply = None
        self.set_notice("")
        self.apply_state(state)

    def _failed(self, message, token):
        if token == self._poll_token and not self._closing:
            self._polling = False
            self._poll_reply = None
            self.set_notice("Could not refresh the library. Retrying… " + message)

    def apply_state(self, state):
        if self.state.get("folder_unavailable") and not state.get("folder_unavailable"):
            self._thumbs.clear()
        self.state = state
        libraries = state.get("libraries", [])
        queue = state.get("queue", {})
        statuses = {
            job["library_id"]: job["status"]
            for job in queue.get("jobs", [])
            if job.get("status") in {"queued", "starting", "running", "pausing", "paused", "interrupted"}
        }
        active = state.get("active") or {}
        key = tuple(
            (
                lib["id"],
                lib["path"],
                statuses.get(lib["id"]),
                json.dumps(lib.get("config", {}), sort_keys=True),
            )
            for lib in libraries
        )
        if key != self._library_key:
            self._library_key = key
            self.libraries.blockSignals(True)
            self.libraries.clear()
            for lib in libraries:
                status = statuses.get(lib["id"], "Video folder").capitalize()
                entry = QListWidgetItem("▱  " + Path(lib["path"]).name + "\n     " + status)
                entry.setData(Qt.ItemDataRole.UserRole, lib)
                entry.setToolTip(lib["path"])
                self.libraries.addItem(entry)
            self.libraries.blockSignals(False)
        self.libraries.blockSignals(True)
        for index in range(self.libraries.count()):
            if self.libraries.item(index).data(Qt.ItemDataRole.UserRole)["id"] == state.get("active_id"):
                self.libraries.setCurrentRow(index)
        self.libraries.blockSignals(False)
        self.path_label.setText(active.get("path", "Choose a folder to begin"))
        self.title.setText(Path(active["path"]).name if active else "Video library")
        self.subtitle.setText(active.get("path", "Choose a folder to begin"))
        busy = self.library_running(active.get("id"))
        self.refresh.setEnabled(bool(active) and not busy and not state.get("folder_unavailable"))
        self.refresh.setText("Running" if busy else "Add to queue")
        self.settings_button.setEnabled(bool(active) and not busy)
        self.videos = state.get("videos", [])
        seconds = sum(v.get("metadata", {}).get("duration_ms", 0) for v in self.videos) / 1000
        self.statistics.setText(
            f"{len(self.videos):,} videos    {duration(seconds)} total footage    {state.get('item_count', 0):,} observations"
        )
        self._update_table()
        self.tabs.setTabText(0, f"Media · {len(self.videos)}")
        self.media_count.setText(
            f"{state.get('file_count', len(self.videos))} files · {state.get('duplicate_count', 0)} duplicates · Double-click a clip to explore"
        )
        cfg = active.get("config", {})
        proxy, visual = cfg.get("proxy", {}), cfg.get("visual", {})
        resolution = {"original": "Original", "1080p": "Up to 1080p", "720p": "Up to 720p"}.get(
            proxy.get("resolution"), "Original"
        )
        self.options_summary.setText(
            f"Analysis source: {resolution}\nFrame rate cap: {proxy.get('max_fps') or 'Original'} fps\nVisual sampling: {visual.get('frames_per_window', '—')} images / {visual.get('window_s', '—')}s"
        )
        for name, _, _ in METHODS:
            settings = cfg.get(name, {})
            enabled = (
                settings.get("enabled", True)
                if name == "hierarchy"
                else settings.get("backend", "none") != "none"
            )
            ready = sum(stage_ready(v, name) for v in self.videos)
            model = str(settings.get("model", settings.get("backend", ""))).rsplit("/", 1)[-1]
            self.coverage_rows[name].setText(
                (model + "\n" if model else "")
                + (f"{ready} of {len(self.videos)} videos ready" if enabled else "Disabled")
            )
        log = (state.get("job") or {}).get("log", "")
        if log != self.activity.toPlainText():
            bar = self.activity.verticalScrollBar()
            at_end, old = bar.value() >= bar.maximum() - 4, bar.value()
            self.activity.setPlainText(log)
            bar.setValue(bar.maximum() if at_end else old)
        self._update_queue(queue)
        if state.get("folder_unavailable"):
            self.set_notice(
                "Folder unavailable. Reconnect its drive to resume indexing. You can still remove it from the list."
            )

    def _update_table(self):
        identities = [(self.state.get("active_id"), v["id"], v.get("fingerprint")) for v in self.videos]
        if identities != self._table_ids:
            self._table_ids = identities
            self.table.setRowCount(len(self.videos))
        for row, video in enumerate(self.videos):
            metadata = video.get("metadata", {})
            text = (
                Path(video["path"]).name
                + f"\n{metadata.get('width', '—')} × {metadata.get('height', '—')} · {duration(metadata.get('duration_ms', 0) / 1000)}"
            )
            for col, value in [(0, text), (1, ""), (2, "● " + video_status(video))]:
                current = self.table.item(row, col)
                if current is None:
                    current = QTableWidgetItem()
                    self.table.setItem(row, col, current)
                if current.text() != value:
                    current.setText(value)
                current.setData(Qt.ItemDataRole.UserRole, video)
                if col == 0:
                    thumb = self._thumbs.get(identities[row])
                    current.setData(Qt.ItemDataRole.DecorationRole, thumb)
            self.table.setRowHeight(row, 84)
        self.filter_rows()
        self.thumb_timer.start()

    def filter_rows(self, *_):
        needle, status = self.filter.text().casefold(), self.status_filter.currentText()
        for row, video in enumerate(self.videos):
            visible = needle in Path(video["path"]).name.casefold()
            if status == "Indexed":
                visible &= not video.get("needs_index", True)
            elif status == "Needs indexing":
                visible &= video.get("needs_index", True)
            elif status == "Attention":
                visible &= video_status(video) == "Attention"
            self.table.setRowHidden(row, not visible)

    def _load_visible_thumbnails(self):
        if not self.client or self._closing:
            return
        active = self.state.get("active_id")
        for row, video in enumerate(self.videos):
            if len(self._thumb_pending) >= 4:
                break
            if self.table.isRowHidden(row):
                continue
            item = self.table.item(row, 0)
            if not self.table.visualItemRect(item).intersects(self.table.viewport().rect()):
                continue
            key = (active, video["id"], video.get("fingerprint"))
            if key in self._thumbs or key in self._thumb_pending:
                continue
            self._thumb_pending.add(key)
            self.client.request(
                f"api/videos/{video['id']}/thumbnail",
                params={"library_id": active},
                on_success=lambda data, k=key: self._thumbnail(k, data),
                on_error=lambda _, k=key: self._thumbnail(k, None),
            )

    def _thumbnail(self, key, data):
        self._thumb_pending.discard(key)
        if self._closing:
            return
        pixmap = QPixmap()
        if data and pixmap.loadFromData(data):
            self._thumbs[key] = pixmap
            while len(self._thumbs) > 256:
                self._thumbs.popitem(last=False)
            if key in self._table_ids:
                self.table.item(self._table_ids.index(key), 0).setData(Qt.ItemDataRole.DecorationRole, pixmap)
        else:
            self._thumbs[key] = QPixmap()  # Avoid retrying an unavailable source every poll.
        while len(self._thumbs) > 256:
            self._thumbs.popitem(last=False)
        self.thumb_timer.start()

    def library_running(self, identity):
        return any(
            j.get("library_id") == identity and j.get("status") in {"starting", "running", "pausing"}
            for j in self.state.get("queue", {}).get("jobs", [])
        )

    def _mutate(self, path, body=None, *, method="POST", success=None):
        if not self.client:
            return

        def completed(value):
            if self._closing:
                return
            if success:
                success(value)
            self._poll_token += 1
            if self._poll_reply:
                self.client.abort(self._poll_reply)
            self._polling, self._poll_reply = False, None
            self.poll()

        self.client.request(
            path,
            method=method,
            body=body or {},
            on_success=completed,
            on_error=lambda message: self.set_notice(message) if not self._closing else None,
        )

    def _select_library(self, item, _):
        if item:
            self._mutate("api/libraries", {"path": item.data(Qt.ItemDataRole.UserRole)["path"]})

    def choose_folder(self):
        path = QFileDialog.getExistingDirectory(self, "Choose a video folder")
        if path and self.client:
            self.client.request(
                "api/libraries/inspect",
                method="POST",
                body={"path": path},
                on_success=self._inspected,
                on_error=self.set_notice,
            )

    def _inspected(self, inspection):
        if inspection.get("has_saved_config") and not inspection.get("needs_resume", True):
            self._mutate("api/libraries", {"path": inspection["path"]})
            return
        if not inspection.get("has_saved_config"):
            self.show_settings(inspection, initial=True)
            return
        cfg = inspection["config"]
        if any(
            cfg.get(s, {}).get("backend") in {"mlx", "mlx-text", "parakeet", "vision"}
            for s in ("visual", "speech", "ocr", "embedding")
        ):
            self.show_settings(inspection, initial=inspection.get("needs_resume", False))
            return

        def selected(lib):
            if inspection.get("needs_resume"):
                self._check_models_and_enqueue(lib)

        self._mutate("api/libraries", {"path": inspection["path"]}, success=selected)

    def enqueue(self):
        active = self.state.get("active")
        if active and not self.library_running(active["id"]):
            self._check_models_and_enqueue(active)

    def _check_models_and_enqueue(self, library):
        if not self.client or self._closing:
            return

        def checked(resources):
            if self._closing:
                return
            required = set(resources.get("required", []))
            ready = {m.get("id") for m in resources.get("models", []) if m.get("status") == "ready"}
            choices = resources.get("backend_choices", {})
            unsupported = any(
                library["config"].get(section, {}).get("backend") not in allowed
                for section, allowed in choices.items()
                if section != "answer"
            )
            cuda_unavailable = resources.get("hardware", {}).get("cuda_available") is False and any(
                library["config"].get(section, {}).get("device") == "cuda"
                and library["config"].get(section, {}).get("backend") not in {"none", "openai"}
                for section in ("visual", "speech", "ocr", "embedding")
            )
            if required - ready or unsupported or cuda_unavailable:
                self.show_settings(
                    {"path": library["path"], "config": library["config"], "library_id": library["id"]},
                    initial=True,
                )
            else:
                self._mutate(f"api/libraries/{library['id']}/jobs", {"kind": "index"})

        self.client.request(
            "api/models/status",
            method="POST",
            body={"config": library["config"]},
            on_success=checked,
            on_error=self.set_notice,
        )

    def edit_settings(self, *_):
        library = self.state.get("active")
        if library and not self.library_running(library["id"]):
            self.show_settings(
                {"path": library["path"], "config": library["config"], "library_id": library["id"]}
            )

    def show_settings(self, inspection, *, initial=False):
        if not self.client or self._closing:
            return
        dialog = IndexSettingsDialog(self.client, inspection, self._settings_saved, self, initial=initial)
        self._dialogs.append(dialog)
        dialog.finished.connect(lambda _: self._dialogs.remove(dialog) if dialog in self._dialogs else None)
        dialog.show()

    def _settings_saved(self, library, enqueue):
        if enqueue:
            self._mutate(f"api/libraries/{library['id']}/jobs", {"kind": "index"})
        else:
            self._poll_token += 1
            if self._poll_reply:
                self.client.abort(self._poll_reply)
            self._polling, self._poll_reply = False, None
            self.poll()

    def _library_menu(self, position):
        item = self.libraries.itemAt(position)
        if not item:
            return
        lib = item.data(Qt.ItemDataRole.UserRole)
        menu = QMenu(self)
        settings = menu.addAction("Indexing settings…")
        menu.addSeparator()
        reset = menu.addAction("Delete index…")
        forget = menu.addAction("Remove from list")
        erase = menu.addAction("Delete library and index…")
        for action in (settings, reset, forget, erase):
            action.setEnabled(not self.library_running(lib["id"]))
        selected = menu.exec(self.libraries.viewport().mapToGlobal(position))
        if selected == settings:
            self.show_settings({"path": lib["path"], "config": lib["config"], "library_id": lib["id"]})
        elif selected == forget:
            self._mutate(f"api/libraries/{lib['id']}/listing", {"confirmed": True}, method="DELETE")
        elif selected in (reset, erase):
            text = "Delete this folder's saved index? Original videos stay unchanged."
            if selected == erase:
                text += " The folder will also be removed from Libraries."
            if (
                QMessageBox.question(
                    self,
                    "Delete saved index?",
                    text,
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                    QMessageBox.StandardButton.Cancel,
                )
                != QMessageBox.StandardButton.Yes
            ):
                return
            suffix = "/index" if selected == reset else ""
            callback = (
                (
                    lambda result: self.show_settings(
                        {
                            "path": result["library"]["path"],
                            "config": result["library"]["config"],
                            "library_id": result["library"]["id"],
                        },
                        initial=True,
                    )
                )
                if selected == reset
                else None
            )
            self._mutate(
                f"api/libraries/{lib['id']}{suffix}", {"confirmed": True}, method="DELETE", success=callback
            )

    def open_clip(self, row, _column=0):
        if not self.client or row >= len(self.videos):
            return
        window = ClipDetailsWindow(self.client, self.state["active_id"], self.videos[row]["id"], self)
        self._windows.append(window)
        window.destroyed.connect(lambda _=None, child=window: self._forget_window(child))
        window.show()

    def _forget_window(self, window):
        self._windows[:] = [child for child in self._windows if child is not window]

    def _update_queue(self, queue):
        jobs, running = queue.get("jobs", []), queue.get("running")
        waiting = [j for j in jobs if j.get("status") in {"queued", "paused", "interrupted"}]
        self.queue_table.setRowCount(len(jobs))
        for row, job in enumerate(jobs):
            for col, value in enumerate([Path(job["folder"]).name, job.get("kind", "index"), job["status"]]):
                self.queue_table.setItem(row, col, QTableWidgetItem(value))
            actions = QWidget()
            buttons = QHBoxLayout(actions)
            buttons.setContentsMargins(0, 0, 0, 0)
            if job.get("status") in {"queued", "paused", "interrupted"}:
                for symbol, route, payload in [
                    ("↑", "move", {"direction": "up"}),
                    ("↓", "move", {"direction": "down"}),
                    ("×", "remove", {}),
                ]:
                    button = self.button(
                        symbol,
                        lambda _, j=job["id"], r=route, p=payload: self._mutate(f"api/jobs/{j}/{r}", p),
                    )
                    buttons.addWidget(button)
            elif job.get("status") == "failed":
                buttons.addWidget(
                    self.button("Retry", lambda _, j=job["id"]: self._mutate(f"api/jobs/{j}/retry"))
                )
            self.queue_table.setCellWidget(row, 3, actions)
        self.queue_toggle.setText(f"Queue · {len(waiting) + int(bool(running))}")
        self.pause.setText("Resume queue" if queue.get("paused") else "Pause queue")
        self.pause.setEnabled(
            bool(running or waiting) and not (running and running.get("status") == "pausing")
        )
        if running:
            p = running.get("progress", {})
            self.task_title.setText("Indexing · " + Path(running["folder"]).name)
            stage = next(
                (title for key, _, title in METHODS if key == running.get("current_stage")),
                "Preparing next step…",
            )
            self.task_detail.setText(
                stage + (" · " + Path(running["current_file"]).name if running.get("current_file") else "")
            )
            self.progress.setValue(round(p.get("fraction", 0) * 1000))
            self.progress_label.setText(f"{p.get('fraction', 0):.0%} · layer coverage     {eta_label(p)}")
            self.progress_detail.setText(
                f"{running.get('indexed_count', 0)} of {running.get('video_count', 0)} videos indexed"
            )
        else:
            self.task_title.setText("Queue paused" if queue.get("paused") else "No tasks running")
            self.task_detail.setText(
                "Tasks and checkpoints are saved." if waiting else "Queue empty · browse any library"
            )
            self.progress.setValue(0)
            self.progress_label.setText("")
            self.progress_detail.setText(f"{len(waiting)} tasks pending")

    def toggle_queue(self):
        self.queue_table.setVisible(not self.queue_table.isVisible())

    def control_queue(self):
        action = "resume" if self.state.get("queue", {}).get("paused") else "pause"
        self._mutate(f"api/queue/{action}")

    def show_mcp(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Connect your agent")
        dialog.resize(650, 400)
        layout = QVBoxLayout(dialog)
        layout.addWidget(self.label("MCP · active library", "sectionTitle"))
        text = json.dumps(self.state.get("mcp_config", {}), indent=2)
        editor = QPlainTextEdit(text)
        editor.setReadOnly(True)
        layout.addWidget(editor)
        layout.addWidget(self.button("Copy configuration", lambda: QApplication.clipboard().setText(text)))
        command = self.state.get("mcp_command", "")
        layout.addWidget(self.button("Copy command", lambda: QApplication.clipboard().setText(command)))
        dialog.exec()

    def closeEvent(self, event):
        self._closing = True
        self.timer.stop()
        self.thumb_timer.stop()
        if self.client:
            self.client.close()
        for window in list(self._windows):
            window.close()
        for dialog in list(self._dialogs):
            dialog.close()
        if self.process.state() != QProcess.ProcessState.NotRunning:
            self.process.terminate()
            if not self.process.waitForFinished(1500):
                self.process.kill()
                self.process.waitForFinished(1000)
        event.accept()


def run(state_dir=None):
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName("Video library")
    app.setStyle("Fusion")
    window = LibraryWindow(state_dir)
    window.show()
    return app.exec()


def main(argv=None):
    parser = argparse.ArgumentParser(description="Video library Qt desktop")
    parser.add_argument("--state-dir", type=Path)
    args = parser.parse_args(argv)
    return run(args.state_dir)


if __name__ == "__main__":
    raise SystemExit(main())
