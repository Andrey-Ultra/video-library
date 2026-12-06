"""CPU/CUDA integration contracts, without downloading or allocating real models."""

import contextlib
import json
import struct
import sys
from dataclasses import asdict
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from video_agent import backends, config, model_assets, model_catalog, prompts, signatures
from video_agent.backends.common import ModelSetupError
from video_agent.backends.embeddings import SentenceEmbedder
from video_agent.backends.generation import TransformersGenerator, TransformersTextGenerator
from video_agent.backends.text_recognition import EasyOCR
from video_agent.backends.torch_runtime import resolve_device
from video_agent.config import load_config, parse_config, signature
from video_agent.model_cache import validate_snapshot


@pytest.mark.parametrize("system", ["Linux", "Windows"])
def test_portable_default_is_cpu_without_probing_cuda(system, monkeypatch):
    monkeypatch.setattr(config.platform, "system", lambda: system)
    monkeypatch.setattr(config, "cuda_available", lambda: pytest.fail("default must not initialize CUDA"))
    cfg = load_config()
    assert cfg.visual.backend == "transformers" and cfg.visual.device == "cpu"
    assert cfg.speech.backend == "faster-whisper" and cfg.speech.compute_type == "int8"
    assert cfg.ocr.backend == "easyocr" and cfg.ocr.device == "cpu"
    assert cfg.embedding.backend == "sentence-transformers" and cfg.embedding.device == "cpu"
    assert cfg.answer.backend == "transformers-text" and cfg.answer.device == "cpu"


@pytest.mark.parametrize("available,preset", [(False, "cpu"), (True, "cuda")])
def test_auto_profile_uses_actual_cuda_capability(available, preset, monkeypatch):
    monkeypatch.setattr(config.platform, "system", lambda: "Linux")
    monkeypatch.setattr(config, "cuda_available", lambda: available)
    assert asdict(load_config(profile="auto")) == asdict(load_config(profile=preset))


@pytest.mark.parametrize("profile", ["cpu", "cuda"])
def test_portable_presets_have_local_backends_and_downloadable_models(profile):
    cfg = load_config(profile=profile)
    cfg.validate()
    assert isinstance(backends.generator(cfg), TransformersGenerator)
    assert isinstance(backends.answer_generator(cfg), TransformersTextGenerator)
    for section in ("visual", "speech", "ocr", "embedding", "answer"):
        assert getattr(cfg, section).device == profile
    required = model_catalog.required_models(cfg)
    assert len(required) == 3
    assert cfg.answer.model not in required  # Answers are loaded only for an explicit answer request.
    assert cfg.answer.model in model_catalog.IDS  # Still downloadable from settings.
    assert set(required) <= {entry["id"] for entry in model_catalog.PORTABLE_CATALOG}
    assert cfg.visual.frames_per_window <= 4
    assert cfg.proxy.enabled


def test_recommendation_requires_usable_cuda_memory():
    hardware = {"platform": "Windows", "memory_gb": 16, "cuda_available": False}
    assert model_catalog.recommended_preset(hardware) == "cpu"
    hardware.update(cuda_available=True, gpu_memory_gb=4)
    assert model_catalog.recommended_preset(hardware) == "cpu"
    hardware["gpu_memory_gb"] = 8
    assert model_catalog.recommended_preset(hardware) == "cuda"
    assert parse_config(model_catalog.recommended_config(hardware)).visual.device == "cuda"


def test_mac_defaults_and_all_legacy_stage_fingerprints_are_unchanged(monkeypatch):
    monkeypatch.setattr(config.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(signatures, "backend_version", lambda _: "stable-version")
    cfg = load_config()
    # These are the persisted fields before portable device selection was added.
    legacy_visual = {
        "backend": "mlx", "model": "mlx-community/Qwen3-VL-2B-Instruct-4bit",
        "window_s": 10.0, "overlap_s": 2.0, "frames_per_window": 6,
        "max_side": 448, "max_tokens": 384, "base_url": "http://localhost:8000/v1",
        "api_key_env": "VIDEO_AGENT_API_KEY",
    }
    legacy_ocr = {"backend": "vision", "sample_fps": 1.0, "max_side": 1280, "min_confidence": 0.4}
    legacy_speech = {
        "backend": "parakeet", "model": "mlx-community/parakeet-tdt-0.6b-v3",
        "chunk_s": 120.0, "device": "cuda", "compute_type": "float16",
    }
    visual = signature("visual-v1", legacy_visual, prompts.PROMPT_VERSION, "stable-version")
    expected = {
        "visual": visual,
        "speech": signature("speech-v3-audio-timeline", legacy_speech, "stable-version"),
        "ocr": signature("ocr-v1", legacy_ocr, "stable-version"),
        "hierarchy": signature("hierarchy-v2", cfg.hierarchy, visual),
        "embedding": signature("embedding-v1", cfg.embedding, backends.QUERY_INSTRUCTION, "stable-version"),
    }
    assert signatures.stage_signatures(cfg) == expected
    saved = asdict(cfg)
    for section in ("visual", "ocr", "answer"):
        saved[section].pop("device")
    assert signatures.stage_signatures(parse_config(saved)) == expected
    cfg.visual.device = cfg.ocr.device = cfg.answer.device = "cpu"
    assert signatures.stage_signatures(cfg) == expected
    assert cfg.speech.backend == "parakeet" and cfg.embedding.backend == "mlx"
    assert not cfg.proxy.enabled


def test_device_affects_only_portable_evidence_fingerprints():
    cfg = load_config(profile="cpu")
    before = signatures.stage_signatures(cfg)
    cfg.visual.device = "cuda"
    cfg.ocr.device = "cuda"
    after = signatures.stage_signatures(cfg)
    assert {key for key in before if before[key] != after[key]} == {"visual", "ocr", "hierarchy"}


@pytest.fixture
def fake_transformers(monkeypatch):
    events = SimpleNamespace(loads=[], moves=[], templates=[], inputs=[], decoded=[], generated=[])

    class Inputs(dict):
        def to(self, device, **kwargs):
            events.inputs.append((device, kwargs))
            return self

    class Model:
        dtype = "float32"

        def to(self, device):
            events.moves.append(device)
            return self

        def eval(self):
            return self

        def generate(self, **kwargs):
            events.generated.append(kwargs)
            return np.array([[11, 12, 21, 22]])

    class Processor:
        @classmethod
        def from_pretrained(cls, repo, **kwargs):
            events.loads.append((cls.__name__, repo, kwargs))
            return cls()

        def apply_chat_template(self, messages, **kwargs):
            events.templates.append((messages, kwargs))
            return "formatted prompt"

        def __call__(self, *args, **kwargs):
            pictures = kwargs.get("images")
            if pictures:
                assert all(image.mode == "RGB" for image in pictures)
            return Inputs(input_ids=np.array([[11, 12]]), attention_mask=np.array([[1, 1]]))

        def batch_decode(self, answer, **kwargs):
            events.decoded.append(answer.tolist())
            return ['{"description":"done"}']

    class ModelLoader:
        @classmethod
        def from_pretrained(cls, repo, **kwargs):
            events.loads.append((cls.__name__, repo, kwargs))
            model = Model()
            model.dtype = kwargs["dtype"]
            return model

    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(
        float16="float16", float32="float32", inference_mode=contextlib.nullcontext,
        cuda=SimpleNamespace(is_available=lambda: True, empty_cache=lambda: None),
    ))
    monkeypatch.setitem(sys.modules, "transformers", SimpleNamespace(
        AutoModelForImageTextToText=ModelLoader, AutoProcessor=Processor,
        AutoModelForCausalLM=ModelLoader, AutoTokenizer=Processor,
    ))
    return events


@pytest.mark.parametrize("device,dtype", [("cpu", "float32"), ("cuda", "float16")])
def test_visual_generation_moves_images_and_tensors_to_selected_device(device, dtype, fake_transformers, tmp_path):
    cfg = load_config(profile=device)
    paths = [tmp_path / "one.png", tmp_path / "two.png"]
    for path in paths:
        Image.new("RGBA", (4, 4)).save(path)
    generator = TransformersGenerator(cfg.visual)
    assert generator.generate("Describe", paths, max_tokens=50, schema={"type": "object"}) == '{"description":"done"}'
    events = fake_transformers
    assert events.moves == [device]
    assert events.loads[-1][2] == {"dtype": dtype, "low_cpu_mem_usage": True, "trust_remote_code": False}
    assert events.inputs == [(device, {"dtype": dtype})]
    content = events.templates[0][0][0]["content"]
    assert [item["type"] for item in content] == ["image", "image", "text"]
    assert "JSON object" in content[-1]["text"]
    assert events.decoded == [[[21, 22]]]  # Prompt tokens must never leak into parsed JSON.
    assert events.generated[0]["max_new_tokens"] == 50
    generator.generate("Again", paths)
    assert len(events.loads) == 2  # Reuse the same model/processor across windows.
    generator.close()
    assert generator.model is generator.processor is None


def test_text_answers_disable_thinking_trim_prompt_and_reject_images(fake_transformers):
    cfg = load_config(profile="cpu")
    generator = TransformersTextGenerator(cfg.answer)
    generator.generate("Evidence", max_tokens=25)
    assert fake_transformers.templates[0][1]["enable_thinking"] is False
    assert fake_transformers.decoded == [[[21, 22]]]
    assert fake_transformers.moves == ["cpu"]
    with pytest.raises(ValueError, match="text evidence"):
        generator.generate("Evidence", images=["frame.jpg"])
    generator.close()
    assert generator.model is generator.tokenizer is None


def test_unavailable_cuda_is_actionable_without_silently_using_cpu(monkeypatch):
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(cuda=SimpleNamespace(is_available=lambda: False)))
    assert resolve_device("auto") == "cpu"
    assert resolve_device("cpu") == "cpu"
    with pytest.raises(ModelSetupError, match="CPU"):
        resolve_device("cuda")


@pytest.mark.parametrize("device,gpu", [("cpu", False), ("cuda", True)])
def test_easyocr_respects_cpu_cuda_and_confidence(device, gpu, fake_transformers, monkeypatch):
    calls = []
    monkeypatch.setitem(sys.modules, "easyocr", SimpleNamespace(Reader=lambda languages, **kwargs: (
        calls.append((languages, kwargs)) or SimpleNamespace(readtext=lambda image: [
            ([[0, 0], [1, 0], [1, 1], [0, 1]], "visible", 0.9),
            ([], "noise", 0.1),
        ])
    )))
    ocr = EasyOCR(load_config(profile=device).ocr)
    result = ocr.recognize(Image.new("RGB", (2, 2)))
    assert calls == [(["en"], {"gpu": gpu})]
    assert [item["text"] for item in result] == ["visible"]
    assert result[0]["box_coordinates"] == "pixels_top_left"


@pytest.mark.parametrize("context,expected", [(128, 128), (4096, 1024)])
def test_sentence_embeddings_keep_model_context_limit(context, expected, monkeypatch):
    calls = []
    model = SimpleNamespace(max_seq_length=context, encode=lambda texts, **kwargs: np.array([[3, 4]]))
    monkeypatch.setitem(sys.modules, "sentence_transformers", SimpleNamespace(
        SentenceTransformer=lambda repo, **kwargs: calls.append((repo, kwargs)) or model,
    ))
    cfg = load_config(profile="cpu")
    vectors = SentenceEmbedder(cfg.embedding).encode(["speech"])
    assert model.max_seq_length == expected
    assert calls == [(cfg.embedding.model, {"device": "cpu"})]
    np.testing.assert_allclose(vectors, [[0.6, 0.8]])


def _tiny_snapshot(path):
    path.mkdir(parents=True)
    for name in ("config.json", "tokenizer.json", "tokenizer_config.json", "preprocessor_config.json"):
        (path / name).write_text("{}")
    header = json.dumps({"weight": {"dtype": "F32", "shape": [1], "data_offsets": [0, 4]}}).encode()
    (path / "model.safetensors").write_bytes(struct.pack("<Q", len(header)) + header + b"\0" * 4)
    return path


def test_sentence_snapshot_requires_pooling_config_but_normalize_has_no_files(tmp_path):
    path = _tiny_snapshot(tmp_path / "snapshot")
    modules = [
        {"path": "", "type": "sentence_transformers.models.Transformer"},
        {"path": "1_Pooling", "type": "sentence_transformers.models.Pooling"},
        {"path": "2_Normalize", "type": "sentence_transformers.models.Normalize"},
    ]
    (path / "modules.json").write_text(json.dumps(modules))
    with pytest.raises(ValueError, match="1_Pooling"):
        validate_snapshot(path, "embedding", "sentence-transformers")
    (path / "1_Pooling").mkdir()
    (path / "1_Pooling/config.json").write_text("{}")
    validate_snapshot(path, "embedding", "sentence-transformers")
    modules[1]["path"] = "../escape"
    (path / "modules.json").write_text(json.dumps(modules))
    with pytest.raises(ValueError, match="module path"):
        validate_snapshot(path, "embedding", "sentence-transformers")


def test_whisper_snapshot_validates_ctranslate_weights_and_vocabulary(tmp_path):
    (tmp_path / "config.json").write_text("{}")
    (tmp_path / "tokenizer.json").write_text("{}")
    (tmp_path / "model.bin").write_bytes(b"valid")
    with pytest.raises(ValueError, match="vocabulary"):
        validate_snapshot(tmp_path, "speech", "ctranslate2")
    (tmp_path / "vocabulary.txt").write_text("speech")
    validate_snapshot(tmp_path, "speech", "ctranslate2")
    (tmp_path / "model.bin").write_bytes(b"bad")
    with pytest.raises(ValueError, match="weights"):
        validate_snapshot(tmp_path, "speech", "ctranslate2")


def test_portable_download_selects_native_weights_and_nested_pooling_only():
    entry = next(item for item in model_catalog.PORTABLE_CATALOG if item["format"] == "sentence-transformers")
    files = [SimpleNamespace(rfilename=name) for name in (
        "config.json", "model.safetensors", "pytorch_model.bin", "1_Pooling/config.json",
        "modules.json", "onnx/model.onnx", "openvino/model.xml", "README.md", ".gitattributes",
    )]
    assert [file.rfilename for file in model_assets._download_files(entry, files)] == [
        "config.json", "model.safetensors", "1_Pooling/config.json", "modules.json",
    ]
    for name in ("../escape", "nested/../../escape", "C:/escape", "nested\\escape", "/absolute"):
        with pytest.raises(ValueError, match="filename"):
            model_assets._download_files(entry, [SimpleNamespace(rfilename=name)])


def test_portable_inventory_and_presets_remain_offline(tmp_path, monkeypatch):
    monkeypatch.setattr(model_assets, "system_hardware", lambda: {"platform": "Linux", "memory_gb": 16})
    monkeypatch.delenv("HF_HOME", raising=False)
    monkeypatch.delenv("HF_HUB_CACHE", raising=False)
    manager = model_assets.ModelAssets(tmp_path / "state")
    cfg = load_config(profile="cpu")
    cfg.runtime.cache_dir = str(tmp_path / "models")
    resources = manager.resources(asdict(cfg))
    assert resources["platform"] == "Linux" and resources["recommended_preset"] == "cpu"
    assert set(resources["presets"]) == {"cpu", "cuda"}
    assert set(resources["backend_choices"]["visual"]) == {"transformers", "openai", "none"}
    assert {entry["id"] for entry in resources["models"]} == {entry["id"] for entry in model_catalog.PORTABLE_CATALOG}
    assert all(entry["status"] == "missing" for entry in resources["models"])


def test_nested_sentence_download_verifies_all_modules_and_publishes_main(tmp_path, monkeypatch):
    import hashlib

    import huggingface_hub

    entry = next(item for item in model_catalog.PORTABLE_CATALOG if item["format"] == "sentence-transformers")
    hub = tmp_path / "hub"
    root = hub / ("models--" + entry["id"].replace("/", "--"))
    snapshot = _tiny_snapshot(root / "snapshots" / "revision")
    (snapshot / "modules.json").write_text(json.dumps([
        {"path": "", "type": "sentence_transformers.models.Transformer"},
        {"path": "1_Pooling", "type": "sentence_transformers.models.Pooling"},
    ]))
    (snapshot / "1_Pooling").mkdir()
    pool = snapshot / "1_Pooling/config.json"
    pool.write_text('{"pooling_mode_mean_tokens":true}')
    files = [SimpleNamespace(
        rfilename=path.relative_to(snapshot).as_posix(), size=path.stat().st_size,
        lfs=SimpleNamespace(sha256=hashlib.sha256(path.read_bytes()).hexdigest()),
    ) for path in snapshot.rglob("*") if path.is_file()]
    calls = []
    info = SimpleNamespace(sha="revision", siblings=files)
    monkeypatch.setattr(huggingface_hub, "HfApi", lambda: SimpleNamespace(model_info=lambda *a, **k: info))
    monkeypatch.setattr(huggingface_hub, "hf_hub_download", lambda repo, filename, **kwargs: (
        calls.append(filename) or str(snapshot / filename)
    ))
    state = tmp_path / "state.json"
    model_assets.download(entry["id"], hub, state)
    assert json.loads(state.read_text()) == {"status": "ready"}
    assert (root / "refs/main").read_text() == "revision"
    assert "1_Pooling/config.json" in calls
    monkeypatch.setattr(model_assets, "system_hardware", lambda: {"platform": "Linux", "memory_gb": 16})
    monkeypatch.setenv("HF_HUB_CACHE", str(hub))
    manager = model_assets.ModelAssets(tmp_path / "state")
    cfg = load_config(profile="cpu")
    assert manager.status(cfg, entry)["status"] == "ready"
    pool.write_text("invalid JSON")
    assert manager.status(cfg, entry)["status"] == "failed"  # Nested metadata invalidates cached validation.


def test_whisper_setup_failure_stops_once_with_model_settings_hint(monkeypatch):
    from video_agent.backends.speech import WhisperTranscriber

    def unavailable(*args, **kwargs):
        raise OSError("missing model or CUDA runtime")

    monkeypatch.setitem(sys.modules, "faster_whisper", SimpleNamespace(WhisperModel=unavailable))
    with pytest.raises(ModelSetupError, match="Indexing settings"):
        WhisperTranscriber(load_config(profile="cpu").speech).transcribe("audio.wav")
