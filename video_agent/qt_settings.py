"""Per-library Qt settings; model inventory and presets come from the service."""

from __future__ import annotations

import platform
from copy import deepcopy
from dataclasses import asdict

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from .config import load_config, parse_config
from .model_catalog import backend_choices
from .speech_options import WHISPER_LANGUAGES

BACKEND_LABELS = {
    "transformers": "On this computer",
    "openai": "Compatible API server",
    "none": "Disabled",
    "mlx": "Apple MLX",
    "parakeet": "Parakeet · Apple MLX",
    "faster-whisper": "Local · Whisper",
    "vision": "Apple Vision",
    "easyocr": "Local · EasyOCR",
    "sentence-transformers": "Local · Sentence Transformers",
    "mlx-text": "Apple MLX · text",
    "transformers-text": "On this computer",
}
FORMATS = {
    "transformers": "transformers",
    "faster-whisper": "ctranslate2",
    "sentence-transformers": "sentence-transformers",
    "transformers-text": "transformers-text",
}
LOCAL_PORTABLE = set(FORMATS) | {"easyocr"}
ACTIVE_DOWNLOADS = {"downloading", "checking", "starting", "queued"}


class ModelChoice(QWidget):
    def __init__(self, section, model, changed, parent=None):
        super().__init__(parent)
        self.section, self.catalog, self.entries = section, {}, []
        self.backend = "none"
        self.busy = False
        self._changed = changed
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.combo = QComboBox()
        self.custom = QLineEdit(model)
        self.custom.setPlaceholderText("Repository ID or local model folder")
        self.browse = QPushButton("Choose local folder…")
        self.status = QLabel("Checking model…")
        self.status.setWordWrap(True)
        self.status.setObjectName("muted")
        self.download, self.delete = QPushButton("Download"), QPushButton("Delete download")
        row = QHBoxLayout()
        row.addWidget(self.download)
        row.addWidget(self.delete)
        row.addStretch()
        for widget in (self.combo, self.custom, self.browse, self.status):
            layout.addWidget(widget)
        layout.addLayout(row)
        self.combo.currentIndexChanged.connect(self._selection)
        self.custom.textEdited.connect(self._custom_changed)
        self.browse.clicked.connect(self._browse)
        self.populate([], model)

    def _browse(self):
        folder = QFileDialog.getExistingDirectory(self, "Local model folder")
        if folder:
            self.custom.setText(folder)
            self._custom_changed()

    def _custom_changed(self, *_):
        self.update_status()
        self._changed()

    def _selection(self, *_):
        self.custom.setVisible(self.combo.currentData() is None)
        self.browse.setVisible(self.combo.currentData() is None and self.backend not in {"openai", "none"})
        self.update_status()
        self._changed()

    def populate(self, models, selected=None, *, backend=None):
        selected = self.value() if selected is None else selected
        self.entries = list(models)
        if backend is not None:
            self.backend = backend
        expected = FORMATS.get(self.backend, "safetensors")
        self.catalog = {
            m["id"]: m
            for m in models
            if m.get("section") == self.section
            and self.backend not in {"openai", "none"}
            and m.get("format", "safetensors") == expected
        }
        self.combo.blockSignals(True)
        self.combo.clear()
        for entry in self.catalog.values():
            self.combo.addItem(entry.get("name", entry["id"]), entry["id"])
        self.combo.addItem("API model name" if self.backend == "openai" else "Third-party model…", None)
        index = self.combo.findData(selected)
        self.combo.setCurrentIndex(index if index >= 0 else self.combo.count() - 1)
        self.custom.setText(selected or "")
        self.custom.setPlaceholderText(
            "Model name on your server" if self.backend == "openai" else "Repository ID or local model folder"
        )
        self.combo.blockSignals(False)
        custom = self.combo.currentData() is None
        self.custom.setVisible(custom)
        self.browse.setVisible(custom and self.backend not in {"openai", "none"})
        self.combo.setVisible(self.backend != "openai")
        self.update_status()

    def value(self):
        return self.combo.currentData() or self.custom.text().strip()

    def set_busy(self, busy):
        self.busy = busy
        self.combo.setEnabled(not busy)
        self.custom.setEnabled(not busy)
        self.browse.setEnabled(not busy)
        self.update_status()

    def update_status(self):
        entry = self.catalog.get(self.value())
        state = entry.get("status", "missing") if entry else "custom"
        detail = entry.get("detail", "") if entry else "Use a model compatible with the selected backend."
        if self.backend == "openai":
            self.status.setText("Provided by your API server. No local download is needed.")
        elif self.backend == "none":
            self.status.setText("This layer is disabled.")
        else:
            labels = {
                "ready": "Downloaded · ready",
                "missing": "Download required",
                "downloading": "Downloading…",
                "checking": "Checking download…",
                "failed": "Download failed",
                "custom": "Third-party model",
            }
            self.status.setText(labels.get(state, state) + ("\n" + detail if detail else ""))
            if entry and entry.get("error"):
                self.status.setText(self.status.text() + "\n" + str(entry["error"]))
        self.download.setText("Retry download" if state == "failed" else "Download")
        self.download.setEnabled(bool(entry) and not self.busy and state not in ACTIVE_DOWNLOADS | {"ready"})
        self.delete.setEnabled(bool(entry) and not self.busy and state in {"ready", "failed"})
        self.download.setVisible(bool(entry))
        self.delete.setVisible(bool(entry))


class IndexSettingsDialog(QDialog):
    def __init__(self, client, inspection, on_saved, parent=None, *, initial=False):
        super().__init__(parent)
        self.client, self.inspection, self.on_saved = client, deepcopy(inspection), on_saved
        self.config = deepcopy(inspection["config"])
        self.resources, self.models = {}, {}
        self.closed, self.saving, self._rendering = False, False, False
        self._revision = self._save_generation = self._resource_generation = 0
        self._resource_reply = self._save_reply = None
        self._actions = {}
        self._pending_enqueue = False
        self.setWindowTitle("Indexing settings · " + inspection["path"])
        self.resize(800, 820)
        root = QVBoxLayout(self)
        title = QLabel("Choose how to index this folder")
        title.setObjectName("sectionTitle")
        root.addWidget(title)
        path = QLabel(inspection["path"])
        path.setWordWrap(True)
        path.setObjectName("muted")
        root.addWidget(path)
        self.presets = QHBoxLayout()
        self.preset_buttons = {}
        for label, key in [
            ("Choose for this computer", "recommended"),
            ("NVIDIA · CUDA", "cuda"),
            ("CPU", "cpu"),
        ]:
            button = QPushButton(label)
            button.clicked.connect(lambda _, k=key: self.apply_profile(k))
            self.presets.addWidget(button)
            self.preset_buttons[key] = button
        root.addLayout(self.presets)
        self.hardware = QLabel("Detecting available hardware…")
        self.hardware.setWordWrap(True)
        self.hardware.setObjectName("muted")
        root.addWidget(self.hardware)
        self.compatibility = QLabel()
        self.compatibility.setWordWrap(True)
        self.compatibility.setObjectName("notice")
        root.addWidget(self.compatibility)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.body = QWidget()
        self.fields = QVBoxLayout(self.body)
        self.scroll.setWidget(self.body)
        root.addWidget(self.scroll, 1)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        self.notice.setObjectName("notice")
        root.addWidget(self.notice)
        self.enqueue = QCheckBox("Add this folder to the queue after saving")
        self.enqueue.setChecked(initial)
        self.enqueue.toggled.connect(self._enqueue_changed)
        root.addWidget(self.enqueue)
        buttons = QHBoxLayout()
        self.cancel, self.save = QPushButton("Cancel"), QPushButton("Save settings")
        self.save.setObjectName("primary")
        self.cancel.clicked.connect(self.reject)
        self.save.clicked.connect(self._save)
        buttons.addStretch()
        buttons.addWidget(self.cancel)
        buttons.addWidget(self.save)
        root.addLayout(buttons)
        self.debounce = QTimer(self)
        self.debounce.setSingleShot(True)
        self.debounce.setInterval(300)
        self.debounce.timeout.connect(self.refresh_models)
        self.poll = QTimer(self)
        self.poll.setInterval(3000)
        self.poll.timeout.connect(self.refresh_models)
        self.finished.connect(self._finished)
        self.render()
        QTimer.singleShot(0, self.refresh_models)
        self.poll.start()
        self._enqueue_changed()

    def reject(self):
        if not self.saving:
            super().reject()

    def closeEvent(self, event):
        if self.saving:
            event.ignore()
        else:
            super().closeEvent(event)

    def _finished(self, _):
        self.closed = True
        self._revision += 1
        self._resource_generation += 1
        self._save_generation += 1
        self.poll.stop()
        self.debounce.stop()
        for reply in [self._resource_reply, self._save_reply, *self._actions.values()]:
            self.client.abort(reply)
        self._resource_reply = self._save_reply = None
        self._actions.clear()

    def changed(self, *_):
        if self.closed or self.saving or self._rendering:
            return
        self._revision += 1
        self._resource_generation += 1
        self.client.abort(self._resource_reply)
        self._resource_reply = None
        self._update_compatibility()
        self.debounce.start()

    def _enqueue_changed(self, *_):
        if not self.saving:
            self.save.setText("Save & queue" if self.enqueue.isChecked() else "Save settings")

    def group(self, title):
        box = QGroupBox(title)
        form = QFormLayout(box)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.setVerticalSpacing(12)
        self.fields.addWidget(box)
        return form

    @staticmethod
    def combo(options, value):
        widget = QComboBox()
        for label, data in options:
            widget.addItem(label, data)
        index = widget.findData(value)
        if index < 0:
            widget.addItem(f"Saved value · {value}", value)
            index = widget.count() - 1
        widget.setCurrentIndex(index)
        return widget

    @staticmethod
    def number(value, lower, upper, *, fractional=False):
        widget = QDoubleSpinBox() if fractional else QSpinBox()
        widget.setRange(min(lower, value), max(upper, value))
        if fractional:
            widget.setDecimals(3)
        widget.setValue(value)
        return widget

    def _choices(self):
        hardware = self.resources.get("hardware", {})
        current_platform = self.resources.get("platform", hardware.get("platform", platform.system()))
        return self.resources.get("backend_choices") or backend_choices({"platform": current_platform})

    def _backend_combo(self, section):
        supported = self._choices().get(section, [])
        current = self.config[section]["backend"]
        options = [(BACKEND_LABELS.get(value, value), value) for value in supported]
        if current not in supported:
            options.append((f"Saved · {BACKEND_LABELS.get(current, current)} (unsupported here)", current))
        widget = self.combo(options, current)
        if current not in supported:
            widget.model().item(widget.count() - 1).setEnabled(False)
        widget.currentIndexChanged.connect(lambda _: self._backend_changed(section))
        return widget

    def model(self, section, form):
        model = ModelChoice(section, self.config[section].get("model", ""), self.changed)
        model.populate(
            self.resources.get("models", []),
            self.config[section].get("model", ""),
            backend=self.config[section]["backend"],
        )
        model.download.clicked.connect(lambda: self.model_action(section, "download"))
        model.delete.clicked.connect(lambda: self.model_action(section, "delete"))
        self.models[section] = model
        model.set_busy(section in self._actions)
        form.addRow("Model", model)
        return model

    def _watch(self, *widgets):
        for widget in widgets:
            signal = (
                widget.valueChanged if isinstance(widget, (QSpinBox, QDoubleSpinBox)) else widget.textEdited
            )
            signal.connect(self.changed)

    def render(self):
        self._rendering = True
        self.models, self.forms = {}, {}
        while self.fields.count():
            entry = self.fields.takeAt(0)
            if entry.widget():
                entry.widget().hide()
                entry.widget().deleteLater()
        cfg = self.config
        form = self.group("Analysis proxy")
        self.resolution = self.combo(
            [("Original", "original"), ("Up to 1080p", "1080p"), ("Up to 720p", "720p")],
            cfg.get("proxy", {}).get("resolution", "original"),
        )
        self.fps = self.combo(
            [("Original frame rate", 0), ("Up to 30 fps", 30), ("Up to 15 fps", 15), ("Up to 5 fps", 5)],
            cfg.get("proxy", {}).get("max_fps", 0),
        )
        self.resolution.currentIndexChanged.connect(self.changed)
        self.fps.currentIndexChanged.connect(self.changed)
        form.addRow("Resolution", self.resolution)
        form.addRow("Max frame rate", self.fps)
        note = QLabel(
            "Temporary smaller copies for visual analysis and OCR. Playback and speech use the original."
        )
        note.setWordWrap(True)
        note.setObjectName("muted")
        form.addRow(note)
        form = self.group("Visual understanding")
        self.forms["visual"] = form
        self.visual_backend = self._backend_combo("visual")
        self.device = self.combo(
            [("CPU", "cpu"), ("NVIDIA · CUDA", "cuda"), ("Automatic", "auto")],
            cfg["visual"].get("device", cfg["embedding"].get("device", "cpu")),
        )
        self._device_edited = False
        self.device.currentIndexChanged.connect(self._device_changed)
        form.addRow("Process with", self.visual_backend)
        self.device.setToolTip(
            "Applies to local visual analysis, speech, on-screen text and semantic search."
        )
        form.addRow("Compute device", self.device)
        self.model("visual", form)
        self.window = self.number(cfg["visual"]["window_s"], 0.01, 3600, fractional=True)
        self.images = self.number(cfg["visual"]["frames_per_window"], 1, 128)
        self.overlap = self.number(cfg["visual"]["overlap_s"], 0, 3600, fractional=True)
        form.addRow("Clip window · seconds", self.window)
        form.addRow("Images per window", self.images)
        form.addRow("Window overlap · seconds", self.overlap)
        self.server = QLineEdit(cfg["visual"].get("base_url", "http://localhost:8000/v1"))
        self.api_env = QLineEdit(cfg["visual"].get("api_key_env", "VIDEO_AGENT_API_KEY"))
        form.addRow("API server URL", self.server)
        form.addRow("API key environment variable", self.api_env)
        form = self.group("Speech transcription")
        self.forms["speech"] = form
        self.speech_backend = self._backend_combo("speech")
        form.addRow("Process with", self.speech_backend)
        self.model("speech", form)
        self.language = self.combo(
            [("Detect automatically", "auto"), *((name, code) for code, name in WHISPER_LANGUAGES.items())],
            cfg["speech"].get("language", "auto"),
        )
        self.language.currentIndexChanged.connect(self.changed)
        form.addRow("Language", self.language)
        note = QLabel(
            "Every audio track is transcribed separately. Timestamps and original languages are preserved."
        )
        note.setWordWrap(True)
        form.addRow(note)
        form = self.group("On-screen text")
        self.ocr_backend = self._backend_combo("ocr")
        self.ocr_fps = self.number(cfg["ocr"]["sample_fps"], 0.01, 30, fractional=True)
        form.addRow("Process with", self.ocr_backend)
        form.addRow("Frames per second", self.ocr_fps)
        note = QLabel("EasyOCR language files are downloaded on first use. CPU and CUDA are supported.")
        note.setWordWrap(True)
        form.addRow(note)
        form = self.group("Events & video tree")
        self.tree = QCheckBox("Build event tree")
        self.tree.setChecked(cfg["hierarchy"]["enabled"])
        self.group_size = self.number(cfg["hierarchy"]["group_size"], 2, 128)
        self.tree.toggled.connect(self.changed)
        form.addRow(self.tree)
        form.addRow("Windows per group", self.group_size)
        form = self.group("Semantic search")
        self.forms["embedding"] = form
        self.embedding_backend = self._backend_combo("embedding")
        form.addRow("Process with", self.embedding_backend)
        self.model("embedding", form)
        self.batch = self.number(cfg["embedding"]["batch_size"], 1, 256)
        form.addRow("Batch size", self.batch)
        self.advanced = QGroupBox("Advanced · answers for MCP and terminal")
        self.advanced.setCheckable(True)
        self.advanced.setChecked(False)
        advanced_layout = QVBoxLayout(self.advanced)
        self.answer_body = QWidget()
        form = QFormLayout(self.answer_body)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.setVerticalSpacing(12)
        self.forms["answer"] = form
        self.answer_backend = self._backend_combo("answer")
        form.addRow("Answer with", self.answer_backend)
        self.answer_device = self.combo(
            [("CPU", "cpu"), ("NVIDIA · CUDA", "cuda"), ("Automatic", "auto")],
            cfg["answer"].get("device", "cpu"),
        )
        self.answer_device.currentIndexChanged.connect(self.changed)
        form.addRow("Compute device", self.answer_device)
        self.model("answer", form)
        self.answer_server = QLineEdit(cfg["answer"].get("base_url", "http://localhost:8000/v1"))
        self.answer_env = QLineEdit(cfg["answer"].get("api_key_env", "VIDEO_AGENT_API_KEY"))
        self.answer_tokens = self.number(cfg["answer"].get("max_tokens", 768), 1, 16384)
        form.addRow("API server URL", self.answer_server)
        form.addRow("API key environment variable", self.answer_env)
        form.addRow("Max answer tokens", self.answer_tokens)
        note = QLabel(
            "Used when answering questions through MCP or the terminal. Indexing does not load this model."
        )
        note.setWordWrap(True)
        form.addRow(note)
        advanced_layout.addWidget(self.answer_body)
        self.answer_body.hide()
        self.advanced.toggled.connect(self.answer_body.setVisible)
        self.fields.addWidget(self.advanced)
        self.fields.addStretch()
        self._watch(
            self.window,
            self.images,
            self.overlap,
            self.server,
            self.api_env,
            self.ocr_fps,
            self.group_size,
            self.batch,
            self.answer_server,
            self.answer_env,
            self.answer_tokens,
        )
        self._rendering = False
        for section in self.models:
            self._apply_visibility(section)
        self._update_compatibility()

    def _device_changed(self, *_):
        if not self._rendering:
            self._device_edited = True
            self.changed()

    def _backend_changed(self, section):
        if self._rendering or self.closed or self.saving:
            return
        backend = getattr(self, section + "_backend").currentData()
        if section in self.models:
            self.models[section].populate(self.resources.get("models", []), backend=backend)
        if section == "visual" and backend == "none":
            self.tree.setChecked(False)
        self._apply_visibility(section)
        self.changed()

    def _apply_visibility(self, section):
        backend = getattr(self, section + "_backend").currentData()
        form = self.forms.get(section)
        if section in self.models and form:
            form.setRowVisible(self.models[section], backend != "none")
        if section == "visual":
            form.setRowVisible(self.server, backend == "openai")
            form.setRowVisible(self.api_env, backend == "openai")
            for field in (self.window, self.images, self.overlap):
                field.setEnabled(backend != "none")
            self.tree.setEnabled(backend != "none")
        if section == "speech":
            form.setRowVisible(self.language, backend == "faster-whisper")
        if section == "answer":
            form.setRowVisible(self.answer_server, backend == "openai")
            form.setRowVisible(self.answer_env, backend == "openai")
            form.setRowVisible(self.answer_device, backend == "transformers-text")
            self.answer_tokens.setEnabled(backend != "none")

    def collect(self):
        cfg = deepcopy(self.config)
        device = self.device.currentData()
        cfg.setdefault("proxy", {}).update(
            resolution=self.resolution.currentData(), max_fps=self.fps.currentData()
        )
        cfg["visual"].update(
            backend=self.visual_backend.currentData(),
            model=self.models["visual"].value(),
            window_s=self.window.value(),
            frames_per_window=self.images.value(),
            overlap_s=self.overlap.value(),
            base_url=self.server.text().strip(),
            api_key_env=self.api_env.text().strip(),
        )
        cfg["speech"].update(
            backend=self.speech_backend.currentData(),
            model=self.models["speech"].value(),
            language=self.language.currentData(),
        )
        cfg["ocr"].update(backend=self.ocr_backend.currentData(), sample_fps=self.ocr_fps.value())
        cfg["hierarchy"].update(enabled=self.tree.isChecked(), group_size=self.group_size.value())
        cfg["embedding"].update(
            backend=self.embedding_backend.currentData(),
            model=self.models["embedding"].value(),
            batch_size=self.batch.value(),
        )
        cfg["answer"].update(
            backend=self.answer_backend.currentData(),
            model=self.models["answer"].value(),
            device=self.answer_device.currentData(),
            base_url=self.answer_server.text().strip(),
            api_key_env=self.answer_env.text().strip(),
            max_tokens=self.answer_tokens.value(),
        )
        if self._device_edited:
            for section in ("visual", "speech", "ocr", "embedding"):
                if cfg[section]["backend"] in LOCAL_PORTABLE:
                    cfg[section]["device"] = device
            if cfg["speech"]["backend"] == "faster-whisper":
                cfg["speech"]["compute_type"] = {"cpu": "int8", "cuda": "float16", "auto": "default"}[device]
        return cfg

    def _compatibility_reasons(self, config, resources=None, *, indexing_only=False):
        resources = self.resources if resources is None else resources
        hardware = resources.get("hardware", {})
        choices = resources.get("backend_choices") or self._choices()
        reasons = []
        sections = (
            ("visual", "speech", "ocr", "embedding")
            if indexing_only
            else ("visual", "speech", "ocr", "embedding", "answer")
        )
        for section in sections:
            backend = config[section]["backend"]
            if backend not in choices.get(section, []):
                reasons.append(
                    f"{section}: {BACKEND_LABELS.get(backend, backend)} is not supported on this platform"
                )
            if (
                backend in LOCAL_PORTABLE
                and config[section].get("device") == "cuda"
                and hardware.get("cuda_available") is False
            ):
                reasons.append(f"{section}: NVIDIA CUDA is not available on this computer")
        return reasons

    def _update_compatibility(self):
        reasons = self._compatibility_reasons(self.collect())
        self.compatibility.setText(
            "Saved results can be browsed on this computer. To update the index, choose a compatible preset.\n"
            "Changing models rebuilds the affected saved layers.\nUnavailable processing settings:\n"
            + "\n".join(reasons) if reasons else ""
        )
        self.compatibility.setVisible(bool(reasons))

    def apply_profile(self, key):
        if self.closed or self.saving:
            return
        if key == "recommended":
            config = self.resources.get("recommended")
        else:
            config = self.resources.get("presets", {}).get(key)
            if config is None and not self.resources:
                config = asdict(load_config(profile=key))
        if not config:
            self.notice.setText(
                "Hardware recommendations are still loading. Try again when the hardware check completes."
            )
            return
        current = self.collect()
        self.config = deepcopy(config)
        # Hardware/model choices must not overwrite the user's analysis quality.
        self.config["proxy"] = deepcopy(current.get("proxy", {}))
        self.changed()
        self.render()
        self.notice.setText("Preset applied. Review the selected models before saving.")
        self.refresh_models()

    def refresh_models(self):
        if self.closed or self.saving or self._resource_reply is not None:
            return
        self._resource_generation += 1
        generation, revision = self._resource_generation, self._revision
        config = self.collect()

        def received(value):
            if generation != self._resource_generation or revision != self._revision or self.closed:
                return
            self._resource_reply = None
            self._resources(value)

        def failed(message):
            if generation != self._resource_generation or self.closed:
                return
            self._resource_reply = None
            self.notice.setText(message)

        self._resource_reply = self.client.request(
            "api/models/status", method="POST", body={"config": config}, on_success=received, on_error=failed
        )

    def _resources(self, value):
        if self.closed:
            return
        current, previous_choices = self.collect(), self._choices()
        self.resources = value
        hardware = value.get("hardware", {})
        detail = hardware.get("gpu_name") or (
            "NVIDIA CUDA available" if hardware.get("cuda_available") else "CPU processing"
        )
        self.hardware.setText(
            f"{hardware.get('chip', hardware.get('platform', 'This computer'))} · {hardware.get('memory_gb', '?')} GB RAM · {detail}"
        )
        self.preset_buttons["recommended"].setEnabled(bool(value.get("recommended")))
        if previous_choices != self._choices():
            self.config = current
            self.render()
        else:
            for section, model in self.models.items():
                model.populate(
                    value.get("models", []), backend=getattr(self, section + "_backend").currentData()
                )
        self._update_compatibility()

    def model_action(self, section, action):
        if self.closed or self.saving or section in self._actions:
            return
        model = self.models[section]
        entry = model.catalog.get(model.value())
        if not entry or entry.get("status") in ACTIVE_DOWNLOADS:
            return
        if (
            action == "delete"
            and QMessageBox.question(
                self,
                "Delete downloaded model?",
                "Other libraries using this model will need it downloaded again. Original videos and saved indexes are preserved.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            )
            != QMessageBox.StandardButton.Yes
        ):
            return
        body = {"config": self.collect(), "model": model.value()}
        if action == "delete":
            body["confirmed"] = True
        model.set_busy(True)

        def finished(message=None):
            self._actions.pop(section, None)
            if self.closed:
                return
            if section in self.models:
                self.models[section].set_busy(False)
            if message:
                self.notice.setText(message)
            self.changed()
            self.refresh_models()

        self._actions[section] = self.client.request(
            f"api/models/{action}",
            method="POST",
            body=body,
            on_success=lambda _: finished(),
            on_error=finished,
        )

    def _set_saving(self, saving):
        self.saving = saving
        self.body.setEnabled(not saving)
        self.enqueue.setEnabled(not saving)
        self.cancel.setEnabled(not saving)
        self.save.setEnabled(not saving)
        for button in self.preset_buttons.values():
            button.setEnabled(not saving)
        self.save.setText(
            "Saving…" if saving else "Save & queue" if self.enqueue.isChecked() else "Save settings"
        )
        if saving:
            self.debounce.stop()
            self._resource_generation += 1
            self.client.abort(self._resource_reply)
            self._resource_reply = None

    def _save(self):
        if self.saving or self.closed:
            return
        try:
            config = self.collect()
            parse_config(config)
        except (ValueError, KeyError, TypeError) as exc:
            self.notice.setText(str(exc))
            return
        self._pending_enqueue = self.enqueue.isChecked()
        self._save_generation += 1
        generation = self._save_generation
        self._set_saving(True)
        self.notice.setText("Checking selected models…" if self._pending_enqueue else "Saving settings…")
        self._save_reply = self.client.request(
            "api/models/status",
            method="POST",
            body={"config": config},
            on_success=lambda result: self._validated(config, result, generation),
            on_error=lambda message: self._save_error(message, generation),
        )

    def _validated(self, config, result, generation):
        if self.closed or generation != self._save_generation:
            return
        if self._pending_enqueue:
            reasons = self._compatibility_reasons(config, result, indexing_only=True)
            if reasons:
                self._save_error(
                    "Choose a compatible preset before indexing: " + "; ".join(reasons), generation
                )
                return
            required = set(result.get("required", []))
            states = {m["id"]: m for m in result.get("models", [])}
            unavailable = [
                states.get(repo, {"name": repo})
                for repo in sorted(required)
                if states.get(repo, {}).get("status") != "ready"
            ]
            if unavailable:
                self._save_error(
                    "Download the selected models before indexing: "
                    + ", ".join(m.get("name", m.get("id", "Unknown model")) for m in unavailable),
                    generation,
                )
                return
        self._save_reply = self.client.request(
            "api/libraries/configure",
            method="POST",
            body={"path": self.inspection["path"], "config": config},
            on_success=lambda library: self._saved(library, generation),
            on_error=lambda message: self._save_error(message, generation),
        )

    def _saved(self, library, generation):
        if not self.closed and generation == self._save_generation:
            self.on_saved(library, self._pending_enqueue)
            self.saving = False
            self.accept()

    def _save_error(self, message, generation):
        if not self.closed and generation == self._save_generation:
            self._set_saving(False)
            self.notice.setText(message)
