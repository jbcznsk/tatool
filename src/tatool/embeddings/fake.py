"""Embedder determinístico para testes (hash -> vetor pequeno normalizado)."""

import hashlib
import math


class FakeEmbedder:
    def __init__(self, dim: int = 16, model_name: str = "fake-embedder"):
        self.dim = dim
        self.model_name = model_name

    def _vec(self, text: str) -> list[float]:
        vec = [0.0] * self.dim
        # bag-of-words hasheado: textos com palavras em comum ficam próximos
        for tok in text.lower().split() or [""]:
            h = hashlib.sha256(tok.encode()).digest()
            vec[int.from_bytes(h[:4], "big") % self.dim] += 1.0
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]

    def embed_passages(self, texts: list[str]) -> list[list[float]]:
        return [self._vec(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._vec(text)
