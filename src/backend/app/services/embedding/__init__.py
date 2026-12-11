"""Model-agnostic EmbeddingProvider package for NovaCart Unified Gemini Embedding 2 & adapters."""

from app.services.embedding.adapters import (
    BYOEndpointProvider,
    EmbeddingGemma2Provider,
    build_embedding_provider,
    get_model_agnostic_profiles_metadata,
)
from app.services.embedding.base import EmbeddingProvider, EmbeddingResult, l2_normalize
from app.services.embedding.gemini_provider import GeminiUnifiedEmbeddingProvider

__all__ = [
    "BYOEndpointProvider",
    "EmbeddingGemma2Provider",
    "EmbeddingProvider",
    "EmbeddingResult",
    "GeminiUnifiedEmbeddingProvider",
    "build_embedding_provider",
    "get_model_agnostic_profiles_metadata",
    "l2_normalize",
]
