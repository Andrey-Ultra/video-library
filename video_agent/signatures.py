"""Shared fingerprints for indexing and retrieval compatibility."""

from __future__ import annotations

import importlib.metadata
from dataclasses import asdict

from . import backends, prompts
from .config import Config, signature


def backend_version(package):
    try:
        return importlib.metadata.version(package)
    except importlib.metadata.PackageNotFoundError:
        return "not-installed"


def stage_signatures(config: Config, *, version_lookup=None):
    version_lookup = version_lookup or backend_version
    visual_settings = asdict(config.visual)
    if config.visual.backend != "transformers":
        visual_settings.pop("device")  # Keep all existing Mac and API fingerprints.
    visual = signature(
        "visual-v1",
        visual_settings,
        prompts.PROMPT_VERSION,
        version_lookup({"mlx": "mlx-vlm", "transformers": "transformers"}.get(config.visual.backend, "httpx")),
    )
    speech_config = asdict(config.speech)
    # Legacy English Whisper settings still mean English. The implementation
    # version covers track extraction and timeline fixes; Store's dependency
    # graph invalidates only speech and its search embeddings.
    if config.speech.backend != "faster-whisper" or config.speech.language == "en":
        speech_config.pop("language")
    speech = signature(
        "speech-v3-audio-timeline",
        speech_config,
        version_lookup("parakeet-mlx" if config.speech.backend == "parakeet" else "faster-whisper"),
    )
    ocr_settings = asdict(config.ocr)
    if config.ocr.backend != "easyocr" or config.ocr.device == "cuda":
        ocr_settings.pop("device")  # Legacy EasyOCR already used CUDA.
    ocr = signature(
        "ocr-v1",
        ocr_settings,
        version_lookup("pyobjc-framework-Vision" if config.ocr.backend == "vision" else "easyocr"),
    )
    # Off preserves all existing fingerprints. Proxies alter visual/OCR evidence,
    # so invalidate those stages and their normal dependents, never speech.
    if config.proxy.enabled:
        proxy_settings = {"resolution": config.proxy.resolution, "max_fps": config.proxy.max_fps}
        visual = signature("analysis-proxy-v1", visual, proxy_settings)
        ocr = signature("analysis-proxy-v1", ocr, proxy_settings)
    hierarchy = signature("hierarchy-v2", config.hierarchy, visual)
    embedding = embedding_namespace(config, version_lookup=version_lookup)
    return {"visual": visual, "speech": speech, "ocr": ocr, "hierarchy": hierarchy, "embedding": embedding}


def embedding_namespace(config, *, version_lookup=None):
    version_lookup = version_lookup or backend_version
    return signature(
        "embedding-v1",
        config.embedding,
        backends.QUERY_INSTRUCTION,
        version_lookup("mlx-embeddings" if config.embedding.backend == "mlx" else "sentence-transformers"),
    )
