"""Gemini embeddings over plain HTTP. No SDK: the container has 384 MB for two workers."""

import time

import httpx
from loguru import logger

from app.core.config import settings
from app.models.ai import EMBEDDING_DIMENSIONS

_PAUSE_SECONDS = 600
_paused_until = 0.0


class EmbeddingQuotaError(Exception):
    """The free quota is used up for now."""


class EmbeddingError(Exception):
    """Any other embedding failure."""


def embeddings_enabled() -> bool:
    return bool(settings.AI_ENABLED and settings.GEMINI_API_KEY)


async def embed_documents(texts: list[str]) -> list[list[float]]:
    """One vector per text, in order."""
    return await _embed(texts, timeout=30)


async def embed_query(question: str) -> list[float] | None:
    """The question's vector, or None so the caller falls back to keyword search."""
    global _paused_until
    if not embeddings_enabled() or time.monotonic() < _paused_until:
        return None
    try:
        vectors = await _embed([f"task: question answering | query: {question}"], timeout=4)
        return vectors[0]
    except EmbeddingQuotaError:
        # Keyword search takes over. Asking again for every question would only slow it down.
        _paused_until = time.monotonic() + _PAUSE_SECONDS
        logger.warning("Embedding quota reached. Using keyword search for the next 10 minutes.")
        return None
    except EmbeddingError as exc:
        logger.warning(f"Query embedding skipped: {exc}")
        return None


async def _embed(texts: list[str], timeout: float) -> list[list[float]]:
    model = f"models/{settings.AI_EMBEDDING_MODEL}"
    body = {
        "requests": [
            {
                "model": model,
                "content": {"parts": [{"text": text}]},
                "outputDimensionality": EMBEDDING_DIMENSIONS,
            }
            for text in texts
        ]
    }
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(
                f"{settings.GEMINI_BASE_URL}/{model}:batchEmbedContents",
                headers={"x-goog-api-key": settings.GEMINI_API_KEY},
                json=body,
            )
    except httpx.HTTPError as exc:
        raise EmbeddingError(f"{type(exc).__name__}") from exc
    if response.status_code == 429:
        raise EmbeddingQuotaError("Gemini embedding quota reached")
    if response.status_code != 200:
        raise EmbeddingError(f"HTTP {response.status_code}: {response.text[:200]}")
    vectors = [item["values"] for item in response.json().get("embeddings", [])]
    if len(vectors) != len(texts) or any(len(v) != EMBEDDING_DIMENSIONS for v in vectors):
        raise EmbeddingError("Unexpected embedding shape")
    return vectors
