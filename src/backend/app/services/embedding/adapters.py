"""Model-Agnostic Profile B & Profile C Pluggable Adapters + Factory."""

from __future__ import annotations

import base64
import time
from typing import Any

import httpx

from app.config import Settings
from app.services.embedding.base import EmbeddingProvider, EmbeddingResult, l2_normalize
from app.services.embedding.gemini_provider import GeminiUnifiedEmbeddingProvider


class EmbeddingGemma2Provider(EmbeddingProvider):
    """Profile B (Ready Slot): Self-hosted EmbeddingGemma 2 (440M, Apache 2.0, bfloat16 GPU)."""

    def __init__(self, endpoint_url: str, region: str = "us-west1", dim: int = 768) -> None:
        self._endpoint_url = endpoint_url.rstrip("/")
        self._region = region
        self._dim = dim

    @property
    def profile_id(self) -> str:
        return "profile_b"

    @property
    def model_id(self) -> str:
        return "embeddinggemma-2-440m-bf16"

    @property
    def dim(self) -> int:
        return self._dim

    @property
    def endpoint_region(self) -> str:
        return self._region

    def _post_infer(self, payload: dict[str, Any], modality: str) -> EmbeddingResult:
        if not self._endpoint_url:
            raise NotImplementedError(
                "Profile B (EmbeddingGemma 2) requires PROFILE_B_ENDPOINT_URL."
            )
        t0 = time.perf_counter()
        resp = httpx.post(f"{self._endpoint_url}/v1/embed", json=payload, timeout=5.0)
        resp.raise_for_status()
        rtt_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        vec = l2_normalize(resp.json()["embedding"], self._dim)
        return EmbeddingResult(
            vector=vec,
            dim=self._dim,
            model_id=self.model_id,
            profile_id=self.profile_id,
            endpoint_region=self._region,
            wan_rtt_ms=rtt_ms,
            modality=modality,
            metadata={"precision": "bfloat16"},
        )

    def embed_text(self, text: str) -> EmbeddingResult:
        return self._post_infer({"text": text, "dim": self._dim}, modality="text")

    def embed_image(self, image_bytes: bytes, mime_type: str = "image/jpeg") -> EmbeddingResult:
        return self._post_infer(
            {"image_b64": base64.b64encode(image_bytes).decode(), "mime_type": mime_type, "dim": self._dim},
            modality="image",
        )

    def embed_cir(
        self, image_bytes: bytes, modifier_text: str, mime_type: str = "image/jpeg"
    ) -> EmbeddingResult:
        return self._post_infer(
            {
                "image_b64": base64.b64encode(image_bytes).decode(),
                "mime_type": mime_type,
                "text": modifier_text,
                "dim": self._dim,
            },
            modality="cir_interleaved",
        )


class BYOEndpointProvider(EmbeddingProvider):
    """Profile C (Ready Slot): Bring-Your-Own 768/1408/1536-d Multimodal Encoder."""

    def __init__(
        self,
        endpoint_url: str,
        region: str = "us-west1",
        model_name: str = "byo-multimodal-encoder",
        dim: int = 1408,
    ) -> None:
        self._endpoint_url = endpoint_url.rstrip("/")
        self._region = region
        self._model_name = model_name
        self._dim = dim

    @property
    def profile_id(self) -> str:
        return "profile_c"

    @property
    def model_id(self) -> str:
        return self._model_name

    @property
    def dim(self) -> int:
        return self._dim

    @property
    def endpoint_region(self) -> str:
        return self._region

    def _post_infer(self, payload: dict[str, Any], modality: str) -> EmbeddingResult:
        if not self._endpoint_url:
            raise NotImplementedError(
                "Profile C (BYO endpoint) requires PROFILE_C_ENDPOINT_URL."
            )
        t0 = time.perf_counter()
        resp = httpx.post(f"{self._endpoint_url}/v1/embed", json=payload, timeout=5.0)
        resp.raise_for_status()
        rtt_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        vec = l2_normalize(resp.json()["embedding"], self._dim)
        return EmbeddingResult(
            vector=vec,
            dim=self._dim,
            model_id=self.model_id,
            profile_id=self.profile_id,
            endpoint_region=self._region,
            wan_rtt_ms=rtt_ms,
            modality=modality,
        )

    def embed_text(self, text: str) -> EmbeddingResult:
        return self._post_infer({"text": text}, modality="text")

    def embed_image(self, image_bytes: bytes, mime_type: str = "image/jpeg") -> EmbeddingResult:
        return self._post_infer(
            {"image_b64": base64.b64encode(image_bytes).decode(), "mime_type": mime_type},
            modality="image",
        )

    def embed_cir(
        self, image_bytes: bytes, modifier_text: str, mime_type: str = "image/jpeg"
    ) -> EmbeddingResult:
        return self._post_infer(
            {
                "image_b64": base64.b64encode(image_bytes).decode(),
                "mime_type": mime_type,
                "text": modifier_text,
            },
            modality="cir_interleaved",
        )


def build_embedding_provider(settings: Settings) -> EmbeddingProvider:
    """Instantiate active Model-Agnostic EmbeddingProvider based on EMBEDDING_PROFILE."""
    prof = settings.embedding_profile.lower().strip()
    if prof == "profile_b" and settings.profile_b_endpoint_url:
        return EmbeddingGemma2Provider(
            endpoint_url=settings.profile_b_endpoint_url,
            region=settings.gcp_region,
            dim=settings.embedding_dim,
        )
    if prof == "profile_c" and settings.profile_c_endpoint_url:
        return BYOEndpointProvider(
            endpoint_url=settings.profile_c_endpoint_url,
            region=settings.gcp_region,
            dim=settings.embedding_dim,
        )
    return GeminiUnifiedEmbeddingProvider(settings)


def get_model_agnostic_profiles_metadata(settings: Settings) -> list[dict[str, Any]]:
    """Return structured Model-Agnostic embedding profile metadata for X-Ray diagnostics."""
    return [
        {
            "profile_id": "unified_ge2",
            "name": "Unified Gemini Embedding 2 (LIVE ACTIVE)",
            "status": "LIVE_ACTIVE",
            "model_id": settings.embedding_model_id,
            "serving_region": settings.embedding_location,
            "dimensions": settings.embedding_dim,
            "supported_dims": [768, 1536, 3072],
        },
        {
            "profile_id": "profile_b",
            "name": "Profile B — Open-Weights EmbeddingGemma 2 (SLOT READY)",
            "status": "SLOT_READY",
            "model_id": "embeddinggemma-2-440m-bf16",
            "dimensions": 768,
            "supported_dims": [256, 512, 768],
        },
        {
            "profile_id": "profile_c",
            "name": "Profile C — Bring-Your-Own Multimodal Encoder (SLOT READY)",
            "status": "SLOT_READY",
            "model_id": "byo-multimodal-encoder",
            "dimensions": 1408,
            "supported_dims": [768, 1408, 1536],
        },
    ]
