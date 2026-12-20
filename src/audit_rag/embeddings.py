"""Локальный отпечаток смысла. Индекс и вопрос считают его одной функцией."""

from __future__ import annotations

import hashlib
import math
import os
from typing import Protocol

import httpx

from audit_rag.settings import EMBEDDING_DIM


class Embedder(Protocol):
    name: str

    def embed(self, texts: list[str]) -> list[list[float]]:
        ...


class HashEmbedder:
    """Запасной локальный отпечаток, если модель эмбеддингов недоступна."""

    name = "hash-local"

    def __init__(self, dim: int = EMBEDDING_DIM) -> None:
        self.dim = dim

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [self._one(text) for text in texts]

    def _one(self, text: str) -> list[float]:
        vec = [0.0] * self.dim
        lowered = text.lower()
        if not lowered:
            return vec
        for i in range(max(1, len(lowered) - 2)):
            gram = lowered[i : i + 3]
            digest = hashlib.blake2b(gram.encode("utf-8"), digest_size=8).digest()
            idx = int.from_bytes(digest[:4], "little") % self.dim
            sign = 1.0 if digest[4] % 2 == 0 else -1.0
            vec[idx] += sign
        norm = math.sqrt(sum(value * value for value in vec)) or 1.0
        return [value / norm for value in vec]


class HttpEmbedder:
    def __init__(self, base_url: str, model: str, dim: int = EMBEDDING_DIM) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.dim = dim
        self.name = f"http:{model}"

    def embed(self, texts: list[str]) -> list[list[float]]:
        response = httpx.post(
            f"{self.base_url}/embeddings",
            json={"model": self.model, "input": texts},
            timeout=30.0,
        )
        response.raise_for_status()
        payload = response.json()
        rows = sorted(payload["data"], key=lambda item: item["index"])
        vectors = [row["embedding"] for row in rows]
        if vectors and len(vectors[0]) != self.dim:
            raise ValueError("размер эмбеддинга не совпал с EMBEDDING_DIM")
        return vectors


def build_embedder() -> Embedder:
    base_url = os.environ.get("LLM_BASE_URL", "").strip()
    model = os.environ.get("EMBEDDING_MODEL", "local").strip() or "local"
    dim = int(os.environ.get("EMBEDDING_DIM", str(EMBEDDING_DIM)))
    if base_url:
        embedder = HttpEmbedder(base_url, model, dim)
        try:
            embedder.embed(["проверка связи"])
            return embedder
        except Exception:
            pass
    return HashEmbedder(dim)


def cosine(left: list[float], right: list[float]) -> float:
    return sum(a * b for a, b in zip(left, right))
