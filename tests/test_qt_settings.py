"""Portable settings retain saved choices and reject stale/unsafe queue updates."""

import importlib
import os
from copy import deepcopy
from dataclasses import asdict

import pytest

from video_agent.config import load_config
from video_agent.model_catalog import CATALOG, PORTABLE_CATALOG, backend_choices

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")
settings = importlib.import_module("video_agent.qt_settings")


class FakeClient:
    def __init__(self):
        self.requests = []

    def request(self, path, **kwargs):
        reply = {"path": path, **kwargs, "aborted": False}
        reply["body"] = deepcopy(kwargs.get("body"))
        self.requests.append(reply)
        return reply

    @staticmethod
    def abort(reply):
        if reply is not None:
            reply["aborted"] = True


def resources(config, *, system="Linux", cuda=True):
    models = [{**entry, "status": "ready"} for entry in [*CATALOG, *PORTABLE_CATALOG]]
    return {
        "platform": system,
        "hardware": {"platform": system, "chip": "Test CPU", "memory_gb": 32, "cuda_available": cuda},
        "backend_choices": backend_choices({"platform": system}),
        "presets": {key: asdict(load_config(profile=key)) for key in ("cpu", "cuda")},
        "recommended": asdict(load_config(profile="cpu")),
        "models": models,
        "required": [
            config[section]["model"]
            for section in ("visual", "speech", "embedding")
            if config[section]["backend"] not in {"none", "openai"}
        ],
    }


@pytest.fixture
def dialog_factory(qapp, monkeypatch):
    monkeypatch.setattr(settings.platform, "system", lambda: "Linux")
    dialogs = []

    def create(config=None, *, initial=False):
        config = deepcopy(config) if config is not None else asdict(load_config(profile="cpu"))
        client, saved = FakeClient(), []
        dialog = settings.IndexSettingsDialog(
            client,
            {"config": config, "path": "/fixtures/media"},
            lambda library, enqueue: saved.append((library, enqueue)),
            initial=initial,
        )
        dialog.poll.stop()
        dialog.debounce.stop()
        dialogs.append(dialog)
        return dialog, client, saved

    yield create
    for dialog in dialogs:
        dialog.done(QtWidgets.QDialog.DialogCode.Rejected)


def data(combo):
    return [combo.itemData(index) for index in range(combo.count())]


def choose(combo, value):
    index = combo.findData(value)
    assert index >= 0
    combo.setCurrentIndex(index)


@pytest.mark.parametrize("system", ["Linux", "Windows"])
def test_imported_mac_settings_remain_visible_without_silent_migration(dialog_factory, system):
    original = asdict(load_config(profile="mac"))
    dialog, _, _ = dialog_factory(original)
    dialog._resources(resources(original, system=system))
    collected = dialog.collect()
    for section in ("visual", "speech", "ocr", "embedding", "answer"):
        combo = getattr(dialog, section + "_backend")
        expected = backend_choices({"platform": system})[section]
        assert data(combo) == [*expected, original[section]["backend"]]
        assert "unsupported here" in combo.currentText()
        assert not combo.model().item(combo.currentIndex()).isEnabled()
        assert collected[section] == original[section]
    assert "Apple MLX" in dialog.compatibility.text()
    assert dialog.inspection["config"] == original


@pytest.mark.parametrize("profile", ["cpu", "cuda"])
def test_explicit_hardware_presets_replace_compute_but_preserve_proxy(dialog_factory, profile):
    original = asdict(load_config(profile="mac"))
    original["proxy"] = {"resolution": "1080p", "max_fps": 30, "cache_mb": 731}
    dialog, client, _ = dialog_factory(original)
    dialog._resources(resources(original))
    dialog.apply_profile(profile)
    collected = dialog.collect()
    assert collected["proxy"] == original["proxy"]
    for section in ("visual", "speech", "ocr", "embedding", "answer"):
        assert collected[section] == asdict(load_config(profile=profile))[section]
    assert collected["visual"]["backend"] == "transformers"
    assert collected["speech"]["compute_type"] == ("int8" if profile == "cpu" else "float16")
    assert not dialog.compatibility.text()
    assert client.requests[-1]["body"]["config"] == collected


def test_catalog_filters_backend_format_and_preserves_custom_models(dialog_factory):
    dialog, _, _ = dialog_factory()
    dialog._resources(resources(dialog.collect()))
    model = dialog.models["visual"]
    assert set(model.catalog) == {m["id"] for m in PORTABLE_CATALOG if m["section"] == "visual"}
    model.populate([*CATALOG, *PORTABLE_CATALOG], "custom/my-model", backend="transformers")
    assert model.value() == "custom/my-model" and not model.custom.isHidden()
    assert model.download.isHidden() and model.delete.isHidden()
    choose(dialog.visual_backend, "openai")
    assert model.value() == "custom/my-model"
    assert model.combo.isHidden() and model.browse.isHidden()
    assert dialog.forms["visual"].isRowVisible(dialog.server)
    choose(dialog.visual_backend, "none")
    assert not dialog.forms["visual"].isRowVisible(model)
    assert not dialog.forms["visual"].isRowVisible(dialog.server)
    assert not dialog.tree.isChecked() and not dialog.tree.isEnabled()


def test_answer_settings_have_independent_device_api_and_download_controls(dialog_factory):
    dialog, _, _ = dialog_factory()
    dialog._resources(resources(dialog.collect()))
    assert dialog.answer_body.isHidden()
    dialog.advanced.setChecked(True)
    assert not dialog.answer_body.isHidden()
    assert dialog.forms["answer"].isRowVisible(dialog.answer_device)
    assert not dialog.forms["answer"].isRowVisible(dialog.answer_server)
    model = dialog.models["answer"]
    assert model.value() in model.catalog
    assert model.delete.isEnabled() and not model.download.isEnabled()
    choose(dialog.answer_device, "auto")
    choose(dialog.device, "cuda")
    cfg = dialog.collect()
    assert cfg["answer"]["device"] == "auto"
    assert all(cfg[s]["device"] == "cuda" for s in ("visual", "speech", "ocr", "embedding"))
    choose(dialog.answer_backend, "openai")
    assert dialog.forms["answer"].isRowVisible(dialog.answer_server)
    assert not dialog.forms["answer"].isRowVisible(dialog.answer_device)
    model.custom.setText("server-answer")
    dialog.answer_server.setText("http://localhost:9000/v1")
    dialog.answer_env.setText("MY_API_KEY")
    cfg = dialog.collect()["answer"]
    assert cfg["model"] == "server-answer" and cfg["base_url"] == "http://localhost:9000/v1"
    assert cfg["api_key_env"] == "MY_API_KEY" and cfg["device"] == "auto"
    assert model.download.isHidden() and model.browse.isHidden()


def test_stale_resource_responses_do_not_reset_edited_model_or_new_request(dialog_factory):
    dialog, client, _ = dialog_factory()
    initial = dialog.collect()
    dialog.refresh_models()
    old = client.requests[-1]
    dialog.models["visual"].custom.setText("custom/new-model")
    dialog.changed()
    assert old["aborted"] and dialog._resource_reply is None
    dialog.refresh_models()
    latest = client.requests[-1]
    old["on_success"](resources(initial, system="Darwin"))
    assert dialog._resource_reply is latest and dialog.resources == {}
    latest["on_success"](resources(dialog.collect()))
    assert dialog.models["visual"].value() == "custom/new-model"
    assert dialog._resource_reply is None and dialog.resources["platform"] == "Linux"
    dialog.done(QtWidgets.QDialog.DialogCode.Rejected)
    latest["on_success"](resources(initial, system="Darwin"))
    assert dialog.resources["platform"] == "Linux"


def test_save_freezes_config_and_queue_intent_across_responses(dialog_factory):
    dialog, client, saved = dialog_factory(initial=True)
    dialog._resources(resources(dialog.collect()))
    frozen = dialog.collect()
    dialog._save()
    check = client.requests[-1]
    assert dialog.saving and not dialog.save.isEnabled() and not dialog.cancel.isEnabled()
    dialog.images.setValue(frozen["visual"]["frames_per_window"] + 2)
    dialog.enqueue.setChecked(False)
    check["on_success"](resources(frozen))
    configure = client.requests[-1]
    assert configure["path"] == "api/libraries/configure"
    assert configure["body"]["config"] == frozen
    configure["on_success"]({"id": "library"})
    assert saved == [({"id": "library"}, True)] and dialog.closed


@pytest.mark.parametrize("unavailable", ["missing", "checking", "downloading", "absent"])
def test_queue_requires_every_selected_indexing_model_in_inventory(dialog_factory, unavailable):
    dialog, client, saved = dialog_factory(initial=True)
    cfg = dialog.collect()
    response = resources(cfg)
    repo = cfg["visual"]["model"]
    response["models"] = [m for m in response["models"] if m["id"] != repo]
    if unavailable != "absent":
        response["models"].append({"id": repo, "status": unavailable})
    dialog._save()
    client.requests[-1]["on_success"](response)
    assert not dialog.saving and not saved
    assert client.requests[-1]["path"] == "api/models/status"
    assert "Download the selected models" in dialog.notice.text()


def test_save_only_can_preserve_unsupported_missing_settings_without_queueing(dialog_factory):
    cfg = asdict(load_config(profile="mac"))
    dialog, client, saved = dialog_factory(cfg)
    response = resources(cfg)
    response["models"] = []
    dialog._save()
    client.requests[-1]["on_success"](response)
    configure = client.requests[-1]
    assert configure["path"] == "api/libraries/configure" and configure["body"]["config"] == cfg
    configure["on_success"]({"id": "saved-mac-project"})
    assert saved == [({"id": "saved-mac-project"}, False)]


def test_queue_rejects_incompatible_platform_or_missing_cuda_but_optional_answer_is_independent(
    dialog_factory,
):
    dialog, client, _ = dialog_factory(asdict(load_config(profile="mac")), initial=True)
    dialog._save()
    client.requests[-1]["on_success"](resources(dialog.collect()))
    assert not dialog.saving and "compatible preset" in dialog.notice.text()
    dialog, client, _ = dialog_factory(asdict(load_config(profile="cuda")), initial=True)
    dialog._save()
    client.requests[-1]["on_success"](resources(dialog.collect(), cuda=False))
    assert not dialog.saving and "CUDA is not available" in dialog.notice.text()
    cfg = asdict(load_config(profile="cpu"))
    cfg["answer"] = asdict(load_config(profile="mac"))["answer"]
    dialog, client, _ = dialog_factory(cfg, initial=True)
    dialog._save()
    response = resources(cfg, cuda=False)
    response["models"] = [m for m in response["models"] if m["section"] != "answer"]
    client.requests[-1]["on_success"](response)
    assert client.requests[-1]["path"] == "api/libraries/configure"


def test_model_checking_and_action_busy_survive_inventory_render(dialog_factory):
    dialog, client, _ = dialog_factory()
    cfg = dialog.collect()
    response = resources(cfg)
    for model in response["models"]:
        if model["id"] == cfg["visual"]["model"]:
            model["status"] = "checking"
    dialog._resources(response)
    choice = dialog.models["visual"]
    assert not choice.download.isEnabled() and not choice.delete.isEnabled()
    for model in response["models"]:
        if model["id"] == cfg["visual"]["model"]:
            model["status"] = "missing"
    dialog._resources(response)
    dialog.model_action("visual", "download")
    action = client.requests[-1]
    assert action["path"] == "api/models/download" and dialog.models["visual"].busy
    dialog.config = dialog.collect()
    dialog.render()
    assert dialog.models["visual"].busy and not dialog.models["visual"].combo.isEnabled()
    action["on_success"]({})
    assert not dialog.models["visual"].busy
    assert client.requests[-1]["path"] == "api/models/status"


def test_closed_dialog_discards_save_validation_and_stale_failures(dialog_factory):
    dialog, client, saved = dialog_factory(initial=True)
    dialog.refresh_models()
    old_status = client.requests[-1]
    dialog._save()
    check = client.requests[-1]
    assert old_status["aborted"]
    dialog.done(QtWidgets.QDialog.DialogCode.Rejected)
    count = len(client.requests)
    check["on_success"](resources(dialog.collect()))
    old_status["on_error"]("old resource failure")
    assert len(client.requests) == count and not saved
    assert dialog.notice.text() == "Checking selected models…"
