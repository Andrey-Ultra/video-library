"""Curated platform model choices and conservative CPU/CUDA/Apple defaults.

No model weights, cache scanning or network work belongs in this module.
"""

from __future__ import annotations

import os
import platform
import subprocess
from dataclasses import asdict

from .config import cuda_available, load_config

CATALOG = [
    {
        "id": "mlx-community/Qwen3-VL-2B-Instruct-4bit",
        "section": "visual",
        "name": "Qwen3 VL 2B · Fast",
        "detail": "Smaller local model. A good starting point for 8–24 GB Macs.",
    },
    {
        "id": "mlx-community/Qwen3-VL-4B-Instruct-4bit",
        "section": "visual",
        "name": "Qwen3 VL 4B · More detail",
        "detail": "Larger local model. More memory and processing time; suggested for 32 GB or more.",
    },
    {
        "id": "mlx-community/parakeet-tdt-0.6b-v3",
        "section": "speech",
        "name": "Parakeet v3 · Multilingual",
        "detail": "Automatic recognition of 25 languages, including English and Russian.",
    },
    {
        "id": "mlx-community/parakeet-tdt-0.6b-v2",
        "section": "speech",
        "name": "Parakeet v2 · English",
        "detail": "For English-only recordings. Choose v3 for Russian.",
    },
    {
        "id": "mlx-community/Qwen3-Embedding-0.6B-4bit-DWQ",
        "section": "embedding",
        "name": "Qwen3 Embedding · Multilingual",
        "detail": "Enables searching by meaning instead of exact words.",
    },
]
PORTABLE_CATALOG = [
    {"id": "HuggingFaceTB/SmolVLM-500M-Instruct", "section": "visual", "format": "transformers",
     "name": "SmolVLM 500M · CPU baseline",
     "detail": "Small local model for CPU processing. Descriptions are primarily English; less detail than Qwen."},
    {"id": "Qwen/Qwen3-VL-2B-Instruct", "section": "visual", "format": "transformers",
     "name": "Qwen3 VL 2B · NVIDIA CUDA",
     "detail": "Local CPU/CUDA model; NVIDIA CUDA is recommended. Allow at least 6 GB of GPU memory."},
    {"id": "Systran/faster-whisper-small", "section": "speech", "format": "ctranslate2",
     "name": "Whisper Small · CPU",
     "detail": "Multilingual speech, including Russian. Uses int8 on CPU."},
    {"id": "mobiuslabsgmbh/faster-whisper-large-v3-turbo", "section": "speech", "format": "ctranslate2",
     "name": "Whisper Large v3 Turbo · CUDA",
     "detail": "Multilingual speech, including Russian. CUDA preset uses float16."},
    {"id": "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2", "section": "embedding",
     "format": "sentence-transformers", "name": "Multilingual MiniLM · CPU",
     "detail": "Small local semantic-search model for CPU processing."},
    {"id": "Qwen/Qwen3-Embedding-0.6B", "section": "embedding", "format": "sentence-transformers",
     "name": "Qwen3 Embedding · CUDA", "detail": "Local multilingual search; CUDA is recommended."},
    {"id": "Qwen/Qwen3-0.6B", "section": "answer", "format": "transformers-text",
     "name": "Qwen3 0.6B · CPU answers", "detail": "Small local text model for answering over retrieved evidence."},
    {"id": "Qwen/Qwen3-1.7B", "section": "answer", "format": "transformers-text",
     "name": "Qwen3 1.7B · CUDA answers", "detail": "Local text answers on NVIDIA CUDA."},
]
ALL_CATALOG = [*CATALOG, *PORTABLE_CATALOG]
IDS = {entry["id"] for entry in ALL_CATALOG}


def mac_hardware():
    def sysctl(name, fallback):
        try:
            return subprocess.check_output(["/usr/sbin/sysctl", "-n", name], text=True, timeout=3).strip()
        except (OSError, subprocess.SubprocessError):
            return fallback

    apple = platform.system() == "Darwin" and platform.machine() == "arm64"
    try:
        memory = max(0, int(sysctl("hw.memsize", "0"))) if apple else 0
    except ValueError:
        memory = 0
    return {
        "supported": apple,
        "chip": sysctl("machdep.cpu.brand_string", platform.machine()) if apple else platform.machine(),
        "memory_gb": round(memory / 1024**3),
        "cpu_cores": os.cpu_count() or 1,
    }


def system_hardware():
    system = platform.system()
    if system == "Darwin":
        return {**mac_hardware(), "platform": system, "cuda_available": False, "gpu_name": "Apple Silicon"}
    memory = 0
    try:
        if system == "Windows":
            import ctypes

            class MemoryStatus(ctypes.Structure):
                _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
                    (name, ctypes.c_ulonglong) for name in (
                        "total_phys", "available_phys", "total_page", "available_page",
                        "total_virtual", "available_virtual", "available_extended_virtual"
                    )
                ]

            info = MemoryStatus()
            info.length = ctypes.sizeof(info)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(info)):
                memory = info.total_phys
        else:
            memory = os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
    except (AttributeError, OSError, ValueError):
        pass
    cuda = cuda_available()
    gpu_name, gpu_memory = "", 0
    if cuda:
        try:
            import torch

            gpu_name = torch.cuda.get_device_name(0)
            gpu_memory = round(torch.cuda.get_device_properties(0).total_memory / 1024**3, 1)
        except (AttributeError, OSError, RuntimeError):
            pass
    return {
        "supported": system in {"Linux", "Windows"}, "platform": system,
        "chip": platform.processor() or platform.machine(), "memory_gb": round(memory / 1024**3),
        "cpu_cores": os.cpu_count() or 1, "cuda_available": cuda,
        "gpu_name": gpu_name, "gpu_memory_gb": gpu_memory,
    }


def recommended_preset(hardware):
    if hardware.get("platform", "Darwin") == "Darwin":
        return "mac"
    vram = hardware.get("gpu_memory_gb", 0)
    return "cuda" if hardware.get("cuda_available") and (not vram or vram >= 6) else "cpu"


def recommended_config(hardware):
    preset = recommended_preset(hardware)
    cfg = load_config(profile=preset)
    if preset != "mac":
        return asdict(cfg)
    memory = hardware["memory_gb"]
    if memory >= 32:
        cfg.visual.model = CATALOG[1]["id"]
        cfg.visual.frames_per_window, cfg.visual.max_side = 8, 672
        cfg.embedding.batch_size = 16
    elif memory and memory <= 8:
        cfg.visual.frames_per_window, cfg.visual.max_side = 4, 384
        cfg.embedding.batch_size = 4
    return asdict(cfg)


def catalog_for_platform(hardware):
    return CATALOG if hardware.get("platform", "Darwin") == "Darwin" else PORTABLE_CATALOG


def backend_choices(hardware):
    if hardware.get("platform", "Darwin") == "Darwin":
        return {
            "visual": ["mlx", "openai", "none"], "speech": ["parakeet", "faster-whisper", "none"],
            "ocr": ["vision", "easyocr", "none"], "embedding": ["mlx", "sentence-transformers", "none"],
            "answer": ["mlx-text", "openai", "none"],
        }
    return {
        "visual": ["transformers", "openai", "none"], "speech": ["faster-whisper", "none"],
        "ocr": ["easyocr", "none"], "embedding": ["sentence-transformers", "none"],
        "answer": ["transformers-text", "openai", "none"],
    }


def required_models(config):
    result = []
    for section, backends in (
        ("visual", {"mlx", "transformers"}), ("speech", {"parakeet", "faster-whisper"}),
        ("embedding", {"mlx", "sentence-transformers"}),
    ):
        settings = getattr(config, section)
        if settings.backend in backends and settings.model in IDS:
            result.append(settings.model)
    return result


def unavailable_backends(config, hardware):
    """Report processing constraints without changing a saved configuration."""
    issues = {}
    for section, choices in backend_choices(hardware).items():
        settings = getattr(config, section)
        if settings.backend not in choices:
            issues[section] = f"{settings.backend} is unavailable on this platform"
        elif (
            settings.backend in {"transformers", "transformers-text", "easyocr", "faster-whisper", "sentence-transformers"}
            and settings.device == "cuda" and not hardware.get("cuda_available")
        ):
            issues[section] = "NVIDIA CUDA is unavailable on this computer"
    return issues
