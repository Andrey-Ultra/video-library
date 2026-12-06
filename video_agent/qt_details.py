"""Native Qt clip evidence browser and source playback, scoped to one library."""

from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import quote

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSlider,
    QSplitter,
    QStackedWidget,
    QTabBar,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

try:
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
    from PySide6.QtMultimediaWidgets import QVideoWidget
except ImportError:
    QAudioOutput = QMediaPlayer = QVideoWidget = None


DETAIL_STYLE = """
QMainWindow, QWidget#clipBody { background: #171919; color: #e7e9e9; }
QLabel { color: #e7e9e9; }
QLabel#muted { color: #999f9f; }
QLabel#clipTitle { font-size: 24px; font-weight: 600; }
QLabel#sectionTitle { font-size: 16px; font-weight: 600; }
QLabel#timecode { color: #62d8d2; font-family: monospace; }
QFrame#panel { background: #242626; border: 1px solid #393d3d; border-radius: 9px; }
QPushButton, QComboBox { color: #e7e9e9; background: #303434; border: 1px solid #444949;
    border-radius: 6px; padding: 8px 12px; }
QPushButton:hover, QComboBox:hover { background: #3a4040; }
QPushButton:disabled { color: #777d7d; }
QPushButton#primary { color: #102323; background: #62d8d2; border-color: #62d8d2; }
QLineEdit, QPlainTextEdit { background: #1c1e1e; color: #e7e9e9; border: 1px solid #3b4141;
    border-radius: 6px; padding: 10px; selection-background-color: #356763; }
QTabBar::tab { background: #242626; color: #9da3a3; border: none; padding: 12px 20px; }
QTabBar::tab:selected { background: #2b4442; color: #f0f7f6; }
QScrollArea, QScrollArea > QWidget > QWidget { background: #171919; color: #e7e9e9; border: none; }
QListWidget, QTreeWidget { background: #171919; color: #e7e9e9; border: none; outline: none; }
QListWidget::item { background: #252929; border: 1px solid #3c4242; border-radius: 7px;
    margin: 0 0 10px 0; padding: 14px; }
QListWidget::item:selected, QTreeWidget::item:selected { background: #263d3b; color: #f0f7f6; }
QHeaderView::section { background: #242626; color: #a4aaaa; border: none; padding: 9px; }
QSplitter::handle { background: #373d3d; }
QSlider::groove:horizontal { height: 5px; background: #4a5050; border-radius: 2px; }
QSlider::handle:horizontal { background: #62d8d2; width: 13px; margin: -4px 0; border-radius: 6px; }
"""


TABS = ["Overview", "Video tree", "Visual windows", "Speech", "On-screen text", "Index details"]
KINDS = {2: "window", 3: "speech", 4: "ocr"}
KIND_LABELS = {
    "window": "Visual window",
    "speech": "Speech",
    "ocr": "On-screen text",
    "summary": "Video summary",
    "episode": "Episode",
    "event": "Event",
}


def timecode(milliseconds: int | float) -> str:
    seconds, ms = divmod(max(0, round(milliseconds)), 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02}:{minutes:02}:{seconds:02}.{ms:03}"


def audio_track_options(metadata: dict) -> list[tuple[int, str]]:
    tracks = metadata.get("audio_tracks")
    if tracks is None:
        tracks = [{"index": 0}] if metadata.get("has_audio") else []
    if not isinstance(tracks, list):
        return []
    found = {}
    for track in tracks:
        if not isinstance(track, dict):
            continue
        ordinal = track.get("index")
        if type(ordinal) is not int or ordinal < 0 or ordinal in found:
            continue
        title = str(track.get("title") or "").strip()
        found[ordinal] = f"Track {ordinal + 1}" + (f" · {title}" if title else "")
    return sorted(found.items())


def speech_track_label(node: dict, tracks: list[tuple[int, str]]) -> str:
    if node.get("kind") != "speech":
        return ""
    payload = node.get("payload") or {}
    ordinal = payload.get("audio_track", 0)
    if type(ordinal) is not int or ordinal < 0:
        ordinal = 0
    return dict(tracks).get(ordinal, f"Track {ordinal + 1}")


class ClipDetailsWindow(QMainWindow):
    PAGE_SIZE = 40

    def __init__(self, client, library_id: str, video_id: int, parent=None, *, enable_playback: bool = True):
        super().__init__(parent, Qt.WindowType.Window)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.client, self.library_id, self.video_id = client, library_id, video_id
        self.prefix = f"api/libraries/{quote(str(library_id), safe='')}/videos/{video_id}"
        self.video = None
        self.selected = None
        self.tracks = []
        self._closed = False
        self._revisions = {"load": 0, "list": 0, "selection": 0, "frame": 0, "tree": 0}
        self._requests = {}
        self._tree_replies = []
        self._tree_generation = 0
        self._rows = []
        self._total = 0
        self._selection_end = None
        self._source_identity = None
        self.player = self.audio_output = None
        self.setWindowTitle("Clip details — Video library")
        self.resize(1240, 850)
        self.setMinimumSize(940, 630)
        self.setStyleSheet(DETAIL_STYLE)
        self._build(enable_playback)
        self.reload()

    def _build(self, enable_playback):
        body = QWidget()
        body.setObjectName("clipBody")
        layout = QVBoxLayout(body)
        layout.setContentsMargins(26, 22, 26, 20)
        layout.setSpacing(18)
        heading = QHBoxLayout()
        labels = QVBoxLayout()
        self.title = QLabel("Loading clip…")
        self.title.setObjectName("clipTitle")
        self.title.setTextFormat(Qt.TextFormat.PlainText)
        self.path_label = QLabel("")
        self.path_label.setObjectName("muted")
        self.path_label.setTextFormat(Qt.TextFormat.PlainText)
        self.path_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.path_label.setWordWrap(True)
        labels.addWidget(self.title)
        labels.addWidget(self.path_label)
        heading.addLayout(labels, 1)
        reload_button = QPushButton("Reload")
        reload_button.clicked.connect(self.reload)
        heading.addWidget(reload_button)
        layout.addLayout(heading)
        self.tabs = QTabBar()
        self.tabs.setExpanding(True)
        for name in TABS:
            self.tabs.addTab(name)
        self.tabs.currentChanged.connect(self._tab_changed)
        layout.addWidget(self.tabs)
        self.notice = QLabel("")
        self.notice.setObjectName("muted")
        self.notice.setWordWrap(True)
        self.notice.hide()
        layout.addWidget(self.notice)
        self.content = QStackedWidget()
        layout.addWidget(self.content, 1)
        split = QSplitter(Qt.Orientation.Horizontal)
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 16, 0)
        controls = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Find text in this clip")
        self.search.setMaxLength(2000)
        self.search.textChanged.connect(self._search_changed)
        controls.addWidget(self.search, 1)
        self.track_picker = QComboBox()
        self.track_picker.setToolTip(
            "Filter saved transcripts by audio track; this does not change playback audio."
        )
        self.track_picker.currentIndexChanged.connect(self._track_changed)
        controls.addWidget(self.track_picker)
        left_layout.addLayout(controls)
        self.page_label = QLabel("")
        self.page_label.setObjectName("muted")
        left_layout.addWidget(self.page_label)
        self.left_pages = QStackedWidget()
        self.overview = QScrollArea()
        self.overview.setWidgetResizable(True)
        self.overview.setFrameShape(QFrame.Shape.NoFrame)
        self.left_pages.addWidget(self.overview)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Time", "Events & video tree"])
        self.tree.setColumnWidth(0, 180)
        self.tree.itemExpanded.connect(self._expand_tree)
        self.tree.itemClicked.connect(lambda row, _: self._select_node(row.data(0, Qt.ItemDataRole.UserRole)))
        self.left_pages.addWidget(self.tree)
        self.observations = QListWidget()
        self.observations.setWordWrap(True)
        self.observations.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.observations.itemSelectionChanged.connect(self._observation_selected)
        self.left_pages.addWidget(self.observations)
        left_layout.addWidget(self.left_pages, 1)
        self.more = QPushButton("Load more")
        self.more.clicked.connect(lambda: self._list_observations(more=True))
        left_layout.addWidget(self.more)
        split.addWidget(left)
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(18, 0, 0, 0)
        player_panel = QFrame()
        player_panel.setObjectName("panel")
        player_layout = QVBoxLayout(player_panel)
        player_layout.setContentsMargins(14, 14, 14, 14)
        if enable_playback and QMediaPlayer is not None:
            self.video_widget = QVideoWidget()
            self.video_widget.setMinimumHeight(230)
            self.player = QMediaPlayer(self)
            self.audio_output = QAudioOutput(self)
            self.audio_output.setVolume(0.8)
            self.player.setAudioOutput(self.audio_output)
            self.player.setVideoOutput(self.video_widget)
            self.player.positionChanged.connect(self._position_changed)
            self.player.durationChanged.connect(lambda value: self.scrubber.setMaximum(max(1, value)))
            self.player.playbackStateChanged.connect(self._playback_state_changed)
            self.player.errorOccurred.connect(self._playback_error)
            player_layout.addWidget(self.video_widget)
        else:
            self.video_widget = QLabel("Source preview")
            self.video_widget.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.video_widget.setMinimumSize(320, 220)
            player_layout.addWidget(self.video_widget)
        self.playback_notice = QLabel("")
        self.playback_notice.setObjectName("muted")
        self.playback_notice.setWordWrap(True)
        player_layout.addWidget(self.playback_notice)
        self.scrubber = QSlider(Qt.Orientation.Horizontal)
        self.scrubber.setRange(0, 1)
        self.scrubber.sliderReleased.connect(self._seek_slider)
        player_layout.addWidget(self.scrubber)
        buttons = QHBoxLayout()
        self.play_button = QPushButton("Play")
        self.play_button.clicked.connect(self._toggle_play)
        buttons.addWidget(self.play_button)
        self.position_label = QLabel("00:00:00 / 00:00:00")
        self.position_label.setObjectName("muted")
        buttons.addWidget(self.position_label, 1)
        volume = QSlider(Qt.Orientation.Horizontal)
        volume.setRange(0, 100)
        volume.setValue(80)
        volume.setMaximumWidth(95)
        volume.setEnabled(self.audio_output is not None)
        volume.valueChanged.connect(
            lambda value: self.audio_output.setVolume(value / 100) if self.audio_output else None
        )
        buttons.addWidget(QLabel("Volume"))
        buttons.addWidget(volume)
        player_layout.addLayout(buttons)
        self.selection_time = QLabel("")
        self.selection_time.setObjectName("timecode")
        player_layout.addWidget(self.selection_time)
        right_layout.addWidget(player_panel)
        actions = QHBoxLayout()
        self.play_selection = QPushButton("Play selection")
        self.play_selection.clicked.connect(self._play_selection)
        self.play_selection.setEnabled(False)
        actions.addWidget(self.play_selection)
        self.open_source = QPushButton("Open original")
        self.open_source.clicked.connect(self._open_source)
        actions.addWidget(self.open_source)
        right_layout.addLayout(actions)
        inspector = QScrollArea()
        inspector.setWidgetResizable(True)
        inspector.setFrameShape(QFrame.Shape.NoFrame)
        self.selected_text = QLabel("Select an observation to inspect its exact saved text and source time.")
        self.selected_text.setWordWrap(True)
        self.selected_text.setTextFormat(Qt.TextFormat.PlainText)
        self.selected_text.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.selected_text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        inspector.setWidget(self.selected_text)
        right_layout.addWidget(inspector, 1)
        split.addWidget(right)
        split.setSizes([740, 460])
        self.content.addWidget(split)
        self.index_details = QPlainTextEdit()
        self.index_details.setReadOnly(True)
        self.content.addWidget(self.index_details)
        self.setCentralWidget(body)
        self.search_timer = QTimer(self)
        self.search_timer.setSingleShot(True)
        self.search_timer.setInterval(250)
        self.search_timer.timeout.connect(self._list_observations)
        self._update_tab_controls()

    def _send(self, slot, path, success, *, params=None):
        self._revisions[slot] += 1
        revision = self._revisions[slot]
        self.client.abort(self._requests.get(slot))

        def current():
            return not self._closed and self._revisions[slot] == revision

        def received(value):
            if current():
                success(value)

        def failed(message):
            if current():
                self._show_error(message)
                if slot == "list":
                    self.more.setEnabled(True)

        self._requests[slot] = self.client.request(path, params=params, on_success=received, on_error=failed)

    def reload(self):
        if self._closed:
            return
        self.notice.hide()
        self._send("load", self.prefix, self._loaded)

    def _loaded(self, video):
        self.video = video
        self.title.setText(Path(video["path"]).name)
        self.path_label.setText(video["path"])
        self.setWindowTitle(self.title.text() + " — Clip details")
        self.tracks = audio_track_options(video.get("metadata") or {})
        selected_track = self.track_picker.currentData()
        self.track_picker.blockSignals(True)
        self.track_picker.clear()
        self.track_picker.addItem("All tracks", None)
        for index, label in self.tracks:
            self.track_picker.addItem(label, index)
        if selected_track is not None:
            match = self.track_picker.findData(selected_track)
            self.track_picker.setCurrentIndex(max(0, match))
        self.track_picker.blockSignals(False)
        available = video.get("source_available") is True
        self.open_source.setEnabled(available)
        self.play_button.setEnabled(available and self.player is not None)
        self.scrubber.setEnabled(available and self.player is not None)
        if available:
            identity = (video["path"], video.get("fingerprint"))
            if self.player is not None and identity != self._source_identity:
                self._source_identity = identity
                self.player.setSource(QUrl.fromLocalFile(video["path"]))
            self.playback_notice.setText(
                "" if self.player else "Use Open original to play this file in your video player."
            )
            if self.player is None:
                self._preview_frame(0)
        else:
            self._source_identity = None
            if self.player:
                self.player.stop()
                self.player.setSource(QUrl())
            else:
                self.video_widget.clear()
                self.video_widget.setText("Source preview unavailable")
            self.playback_notice.setText(
                "The original is unavailable or has changed. Saved observations are still readable."
            )
        self.index_details.setPlainText(json.dumps(video, ensure_ascii=False, indent=2))
        self._build_overview()
        self._tab_changed(self.tabs.currentIndex())

    def _build_overview(self):
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(0, 0, 0, 0)
        summary = QLabel(self.video.get("summary") or "No completed visual summary yet.")
        summary.setWordWrap(True)
        summary.setTextFormat(Qt.TextFormat.PlainText)
        summary.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(QLabel("VISUAL SUMMARY"))
        layout.addWidget(summary)
        metadata = self.video.get("metadata") or {}
        metrics = QGridLayout()
        for column, (name, value) in enumerate(
            [
                ("Duration", timecode(metadata.get("duration_ms", 0)).split(".")[0]),
                ("Resolution", f"{metadata.get('width', 0)} × {metadata.get('height', 0)}"),
                ("Frames / sec", str(round(metadata.get("fps") or 0, 2))),
            ]
        ):
            metrics.addWidget(QLabel(value), 0, column)
            label = QLabel(name)
            label.setObjectName("muted")
            metrics.addWidget(label, 1, column)
        layout.addLayout(metrics)
        counts = self.video.get("counts") or {}
        for name, kind, tab in [
            ("Video tree", "event", 1),
            ("Visual windows", "window", 2),
            ("Speech", "speech", 3),
            ("On-screen text", "ocr", 4),
        ]:
            button = QPushButton(f"{name}    {counts.get(kind, 0):,}")
            button.clicked.connect(lambda checked=False, index=tab: self.tabs.setCurrentIndex(index))
            layout.addWidget(button)
        layout.addStretch()
        self.overview.setWidget(widget)

    def _tab_changed(self, tab):
        self.search_timer.stop()
        self._revisions["list"] += 1
        self._revisions["tree"] += 1
        self._tree_generation += 1
        self.client.abort(self._requests.get("list"))
        self.client.abort(self._requests.get("tree"))
        for reply in self._tree_replies:
            self.client.abort(reply)
        self._tree_replies = []
        self.search.blockSignals(True)
        self.search.clear()
        self.search.blockSignals(False)
        self._clear_selection()
        self._update_tab_controls()
        if self.video is None:
            return
        stage = {"window": "visual"}.get(KINDS.get(tab), KINDS.get(tab))
        if stage in (self.video.get("outdated") or []):
            self._show_error(
                "This layer was indexed with older settings. Add the library to the queue to update it."
            )
        else:
            self.notice.hide()
        if tab == 1:
            self._load_tree()
        elif tab in KINDS:
            self._list_observations()

    def _update_tab_controls(self):
        tab = self.tabs.currentIndex()
        self.content.setCurrentIndex(1 if tab == 5 else 0)
        self.left_pages.setCurrentIndex(0 if tab == 0 else 1 if tab == 1 else 2)
        self.search.setVisible(tab in KINDS)
        self.track_picker.setVisible(tab == 3 and len(self.tracks) > 1)
        self.page_label.setVisible(tab in KINDS or tab == 1)
        self.more.setVisible(tab in KINDS)

    def _search_changed(self):
        self._revisions["list"] += 1
        self.client.abort(self._requests.get("list"))
        self.observations.clear()
        self._rows = []
        self.search_timer.start()

    def _track_changed(self):
        if self.tabs.currentIndex() == 3:
            self._clear_selection()
            self._list_observations()

    def _list_observations(self, more=False):
        tab = self.tabs.currentIndex()
        if tab not in KINDS or self.video is None or self._closed:
            return
        params = {
            "kind": KINDS[tab],
            "q": self.search.text(),
            "limit": self.PAGE_SIZE,
            "offset": len(self._rows) if more else 0,
        }
        if tab == 3 and self.track_picker.currentData() is not None:
            params["audio_track"] = self.track_picker.currentData()
        if not more:
            self._rows = []
            self.observations.clear()
            self._clear_selection()
        self.more.setEnabled(False)
        self.page_label.setText("Loading saved observations…")

        def received(page):
            nodes = page.get("items") or []
            self._total = page.get("total", 0)
            self._rows.extend(nodes)
            for node in nodes:
                label = self._node_label(node)
                row = QListWidgetItem(label)
                row.setData(Qt.ItemDataRole.UserRole, node)
                self.observations.addItem(row)
            self.page_label.setText(f"{self._total:,} saved observations · {len(self._rows):,} shown")
            self.more.setEnabled(len(self._rows) < self._total)
            if not nodes and not self._rows:
                stage = next(
                    (
                        s
                        for s in self.video.get("stages", [])
                        if s.get("name") == {"window": "visual"}.get(KINDS[tab], KINDS[tab])
                    ),
                    None,
                )
                if stage and stage.get("status") != "complete":
                    self.page_label.setText("This layer is not complete yet. Saved progress is retained.")

        self._send("list", self.prefix + "/observations", received, params=params)

    def _node_label(self, node):
        times = timecode(node["start_ms"]) + " – " + timecode(node["end_ms"])
        track = speech_track_label(node, self.tracks)
        return times + ("   ·   " + track if track else "") + "\n\n" + node.get("text", "")

    def _observation_selected(self):
        rows = self.observations.selectedItems()
        if rows:
            self._select_node(rows[0].data(Qt.ItemDataRole.UserRole))

    def _clear_selection(self):
        for slot in ("selection", "frame"):
            self._revisions[slot] += 1
            self.client.abort(self._requests.get(slot))
        self.selected = None
        self._selection_end = None
        self.play_selection.setEnabled(False)
        self.selection_time.clear()
        if self.player:
            self.player.pause()
        self.selected_text.setText("Select an observation to inspect its saved text and source time.")

    def _select_node(self, node):
        if not isinstance(node, dict):
            return
        self.selected = node
        self._selection_end = node["end_ms"] if node.get("kind") != "ocr" else None
        self.selection_time.setText(
            "SELECTED  " + timecode(node["start_ms"]) + " – " + timecode(node["end_ms"])
        )
        self.play_selection.setEnabled(
            self.player is not None
            and self.video.get("source_available") is True
            and self._selection_end is not None
        )
        self._render_selected(node)
        if self.player:
            self.player.pause()
            self.player.setPosition(node["start_ms"])
        elif self.video.get("source_available") is True:
            self._preview_frame(node["start_ms"])
        self._send("selection", self.prefix + "/items/" + quote(node["id"], safe=""), self._render_selected)

    def _render_selected(self, node):
        track = speech_track_label(node, self.tracks)
        parts = [
            KIND_LABELS.get(node.get("kind"), "Observation") + (" · " + track if track else ""),
            timecode(node["start_ms"]) + " – " + timecode(node["end_ms"]),
            node.get("text", ""),
        ]
        for other in node.get("speech_and_ocr") or []:
            label = KIND_LABELS.get(other.get("kind"), "Observation")
            track = speech_track_label(other, self.tracks)
            parts.append(
                f"{label}{' · ' + track if track else ''} · {timecode(other['start_ms'])}\n{other.get('text', '')}"
            )
        self.selected_text.setText("\n\n".join(parts))

    def _load_tree(self):
        self._tree_generation += 1
        generation = self._tree_generation
        self.tree.clear()
        for reply in self._tree_replies:
            self.client.abort(reply)
        self._tree_replies = []
        self.page_label.setText("Loading video tree…")

        def received(page):
            if generation != self._tree_generation:
                return
            nodes = page.get("items") or []
            for node in nodes:
                self.tree.addTopLevelItem(self._tree_row(node))
            self.page_label.setText(
                "Expand an event to inspect its source windows." if nodes else "No completed video tree yet."
            )

        self._send("tree", self.prefix + "/observations", received, params={"kind": "summary", "limit": 100})

    def _tree_row(self, node):
        row = QTreeWidgetItem(
            [timecode(node["start_ms"]) + " – " + timecode(node["end_ms"]), node.get("text", "")]
        )
        row.setData(0, Qt.ItemDataRole.UserRole, node)
        if node.get("kind") in {"summary", "episode", "event"}:
            row.setChildIndicatorPolicy(QTreeWidgetItem.ChildIndicatorPolicy.ShowIndicator)
        return row

    def _expand_tree(self, row):
        if row.data(0, Qt.ItemDataRole.UserRole + 1):
            return
        row.setData(0, Qt.ItemDataRole.UserRole + 1, True)
        node = row.data(0, Qt.ItemDataRole.UserRole)
        generation = self._tree_generation

        def received(page):
            if self._closed or generation != self._tree_generation:
                return
            for child in page.get("items") or []:
                row.addChild(self._tree_row(child))
            row.setChildIndicatorPolicy(QTreeWidgetItem.ChildIndicatorPolicy.DontShowIndicatorWhenChildless)

        def failed(message):
            if not self._closed and generation == self._tree_generation:
                row.setData(0, Qt.ItemDataRole.UserRole + 1, False)
                self._show_error(message)

        reply = self.client.request(
            self.prefix + "/children/" + quote(node["id"], safe=""), on_success=received, on_error=failed
        )
        self._tree_replies.append(reply)

    def _preview_frame(self, milliseconds):
        def received(data):
            pixmap = QPixmap()
            if pixmap.loadFromData(data):
                self.video_widget.setPixmap(
                    pixmap.scaled(
                        500,
                        300,
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                )

        self._send("frame", self.prefix + "/frame", received, params={"time_s": milliseconds / 1000})

    def _toggle_play(self):
        if not self.player:
            return
        self._selection_end = None
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()
        else:
            self.player.play()

    def _play_selection(self):
        if self.player and self.selected and self.selected.get("kind") != "ocr":
            self._selection_end = self.selected["end_ms"]
            self.player.setPosition(self.selected["start_ms"])
            self.player.play()

    def _seek_slider(self):
        if self.player:
            self._selection_end = None
            self.player.setPosition(self.scrubber.value())

    def _position_changed(self, position):
        if not self.scrubber.isSliderDown():
            self.scrubber.setValue(position)
        total = self.player.duration() if self.player else 0
        self.position_label.setText(timecode(position).split(".")[0] + " / " + timecode(total).split(".")[0])
        if self._selection_end is not None and position >= self._selection_end and self.player:
            self.player.pause()
            self._selection_end = None

    def _playback_state_changed(self, state):
        self.play_button.setText("Pause" if state == QMediaPlayer.PlaybackState.PlayingState else "Play")

    def _playback_error(self, *args):
        self.playback_notice.setText(
            "This video cannot be played here. Use Open original to open it in your video player."
        )

    def _open_source(self):
        if self.video and self.video.get("source_available") is True:
            QDesktopServices.openUrl(QUrl.fromLocalFile(self.video["path"]))

    def _show_error(self, message):
        self.notice.setText(str(message))
        self.notice.show()

    def closeEvent(self, event):
        self._closed = True
        self.search_timer.stop()
        for slot in self._revisions:
            self._revisions[slot] += 1
        self._tree_generation += 1
        for reply in [*self._requests.values(), *self._tree_replies]:
            self.client.abort(reply)
        if self.player:
            self.player.stop()
            self.player.setSource(QUrl())
        super().closeEvent(event)
