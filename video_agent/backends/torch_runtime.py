"""Lazy CPU/CUDA helpers; importing backends must not initialize a GPU."""

from __future__ import annotations

import gc

from .common import ModelSetupError


def resolve_device(device):
    if device == "cpu":
        return "cpu"
    import torch

    available = torch.cuda.is_available()
    if device == "auto":
        return "cuda" if available else "cpu"
    if device != "cuda":
        raise ValueError("Device must be cpu, cuda or auto")
    if not available:
        raise ModelSetupError(
            "CUDA is selected but PyTorch cannot use an NVIDIA GPU. Install CUDA-enabled "
            "PyTorch and compatible NVIDIA drivers, or select the CPU preset."
        )
    return "cuda"


def release_torch(device):
    gc.collect()
    if device == "cuda":
        import torch

        torch.cuda.empty_cache()
