"""Model-Agnostic EmbeddingProvider ABC decoupling AlloyDB ScaNN from model origin."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

import numpy as np


@dataclass(frozen=True)
class EmbeddingResult:
    """L2-normalized embedding vector with transparent WAN RTT / inference telemetry."""

    vector: list[float]
    dim: int
    model_id: str
    profile_id: str
    endpoint_region: str
    wan_rtt_ms: float
    modality: str  # "text" | "image" | "cir_interleaved"
    metadata: dict[str, Any] = field(default_factory=dict)


def l2_normalize(vec: list[float] | np.ndarray, expected_dim: int) -> list[float]:
    """Validate finiteness & dimensionality, then L2-normalize to unit length."""
    arr = np.asarray(vec, dtype=np.float32)
    if arr.shape != (expected_dim,):
        raise ValueError(f"Expected {expected_dim}-d embedding, got shape {arr.shape}")
    if not np.all(np.isfinite(arr)):
        raise ValueError("Embedding vector contains NaN or Inf values.")
    norm = float(np.linalg.norm(arr))
    if norm < 1e-6:
        raise ValueError(f"Zero-norm embedding returned (norm={norm}).")
    arr = arr / norm
    return [float(x) for x in arr]


class EmbeddingProvider(ABC):
    """Pluggable embedding contract (Unified Gemini Embedding 2, Profile B: Gemma 2, Profile C: BYO)."""

    @property
    @abstractmethod
    def profile_id(self) -> str: ...

    @property
    @abstractmethod
    def model_id(self) -> str: ...

    @property
    @abstractmethod
    def dim(self) -> int: ...

    @property
    @abstractmethod
    def endpoint_region(self) -> str: ...

    @abstractmethod
    def embed_text(self, text: str) -> EmbeddingResult: ...

    @abstractmethod
    def embed_image(self, image_bytes: bytes, mime_type: str = "image/jpeg") -> EmbeddingResult: ...

    @abstractmethod
    def embed_cir(
        self, image_bytes: bytes, modifier_text: str, mime_type: str = "image/jpeg"
    ) -> EmbeddingResult: ...

    def describe(self) -> dict[str, Any]:
        return {
            "profile_id": self.profile_id,
            "model_id": self.model_id,
            "dim": self.dim,
            "endpoint_region": self.endpoint_region,
            "status": "LIVE_ACTIVE",
        }
