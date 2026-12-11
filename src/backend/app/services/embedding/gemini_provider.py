"""Unified Managed Vertex AI Embedding Provider (`gemini-embedding-2` @ `global`, 768-d).

Single unified multimodal embedding space covering all modalities with zero dual-client overhead:
  - Text queries & catalog documents (`embed_text`, `embed_document`) -> `multimodal_embedding`
  - Pure visual search & category centroids (`embed_image`) -> `image_embedding`
  - Interleaved `[Image + Text]` Composed Image Retrieval (`embed_cir`) -> `multimodal_embedding`
"""

from __future__ import annotations

import logging
import time
from typing import Any

import google.auth
import numpy as np
from google import genai
from google.genai import types

from app.config import Settings
from app.services.embedding.base import EmbeddingProvider, EmbeddingResult, l2_normalize

logger = logging.getLogger(__name__)


class GeminiUnifiedEmbeddingProvider(EmbeddingProvider):
    """Single-model Vertex AI provider backed by `gemini-embedding-2` (`global`, 768-d)."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._project = settings.gcp_project_id
        self._dim = settings.embedding_dim
        self._model_id = settings.embedding_model_id
        self._location = settings.embedding_location
        self._client: genai.Client | None = None

    def _get_client(self) -> genai.Client:
        if self._client is None:
            creds, _ = google.auth.default()
            if self._project and hasattr(creds, "with_quota_project"):
                creds = creds.with_quota_project(self._project)
            self._client = genai.Client(
                vertexai=True,
                project=self._project,
                location=self._location,
                credentials=creds,
            )
        return self._client

    @property
    def profile_id(self) -> str:
        return "unified_ge2"

    @property
    def model_id(self) -> str:
        return self._model_id

    @property
    def dim(self) -> int:
        return self._dim

    @property
    def endpoint_region(self) -> str:
        return self._location

    def _call_embed(
        self,
        parts: list[types.Part],
        modality: str,
        *,
        extra_metadata: dict[str, Any] | None = None,
    ) -> EmbeddingResult:
        client = self._get_client()
        t0 = time.perf_counter()
        resp = client.models.embed_content(
            model=self._model_id,
            contents=[types.Content(role="user", parts=parts)],
            config=types.EmbedContentConfig(output_dimensionality=self._dim),
        )
        wan_rtt_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        raw_values = resp.embeddings[0].values
        raw_norm = float(np.linalg.norm(np.asarray(raw_values, dtype=np.float32)))
        vec = l2_normalize(raw_values, self._dim)
        metadata: dict[str, Any] = {
            "wan_hop": f"{self._settings.gcp_region} -> {self._location}",
            "embedding_mode": "unified_ge2" if modality == "text" else "visual_ge2",
            "mrl_client_l2_normalized": True,
            "raw_l2_norm": round(raw_norm, 4),
        }
        if extra_metadata:
            metadata.update(extra_metadata)
        return EmbeddingResult(
            vector=vec,
            dim=self._dim,
            model_id=self._model_id,
            profile_id=self.profile_id,
            endpoint_region=self._location,
            wan_rtt_ms=wan_rtt_ms,
            modality=modality,
            metadata=metadata,
        )

    def embed_text(self, text: str) -> EmbeddingResult:
        return self._call_embed(
            [types.Part.from_text(text=text)],
            modality="text",
        )

    def embed_document(self, text: str) -> EmbeddingResult:
        """Embed an English product catalog document in the unified multimodal space."""
        return self._call_embed(
            [types.Part.from_text(text=text)],
            modality="text",
        )

    def embed_image(self, image_bytes: bytes, mime_type: str = "image/jpeg") -> EmbeddingResult:
        return self._call_embed(
            [types.Part.from_bytes(data=image_bytes, mime_type=mime_type)],
            modality="image",
        )

    def embed_cir(
        self, image_bytes: bytes, modifier_text: str, mime_type: str = "image/jpeg"
    ) -> EmbeddingResult:
        parts = [
            types.Part.from_bytes(data=image_bytes, mime_type=mime_type),
            types.Part.from_text(text=modifier_text),
        ]
        return self._call_embed(parts, modality="cir_interleaved")

    def describe(self) -> dict[str, Any]:
        return {
            "profile_id": self.profile_id,
            "profile_label": "Unified Gemini Embedding 2 (LIVE)",
            "model_id": self._model_id,
            "dim": self._dim,
            "endpoint_region": self._location,
            "status": "LIVE_ACTIVE",
        }
