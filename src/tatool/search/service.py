"""Busca semântica: embedding da consulta -> chunks -> agrupamento por documento."""

from collections.abc import Callable
from typing import Any

from tatool.models import SearchHit

MAX_SNIPPETS = 3
CANDIDATE_FACTOR = 5

# Ponto de extensão: recebe (query, hits) e devolve hits reordenados (cross-encoder, híbrido...).
Reranker = Callable[[str, list[SearchHit]], list[SearchHit]]


def field(obj: Any, name: str, default: Any = None) -> Any:
    """Lê campo de dict ou objeto (o repo pode devolver qualquer um dos dois)."""
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


class SearchService:
    def __init__(self, embedder, store, repo, reranker: Reranker | None = None):
        self.embedder = embedder
        self.store = store
        self.repo = repo
        self.reranker = reranker

    def _group(
        self, payloads: list[dict], limit: int, exclude: str | None = None
    ) -> list[SearchHit]:
        hits: dict[str, SearchHit] = {}
        for p in payloads:
            doc_id = p.get("doc_id")
            if not doc_id or doc_id == exclude:
                continue
            score = float(p.get("score", 0.0))
            hit = hits.get(doc_id)
            if hit is None:
                hit = hits[doc_id] = SearchHit(
                    doc_id=doc_id,
                    title=p.get("title") or doc_id,
                    year=p.get("year"),
                    source=p.get("source") or "",
                    score=score,
                )
            hit.score = max(hit.score, score)
            if len(hit.snippets) < MAX_SNIPPETS:
                hit.snippets.append(
                    {
                        "text": p.get("text", ""),
                        "page": p.get("page"),
                        "type": p.get("type", "body"),
                        "score": score,
                    }
                )
        for h in hits.values():
            h.snippets.sort(key=lambda s: s["score"], reverse=True)
        return sorted(hits.values(), key=lambda h: h.score, reverse=True)[:limit]

    def search(
        self, query: str, limit: int = 10, year: int | None = None, source: str | None = None
    ) -> list[SearchHit]:
        query = (query or "").strip()
        if not query:
            return []
        vec = self.embedder.embed_query(query)
        payloads = self.store.search(vec, limit=limit * CANDIDATE_FACTOR, year=year, source=source)
        hits = self._group(payloads, limit)
        if self.reranker:
            hits = self.reranker(query, hits)[:limit]
        return hits

    def similar_documents(self, doc_id: str, limit: int = 5) -> list[SearchHit]:
        """Documentos parecidos: re-embeda o resumo (ou título) do documento."""
        doc = self.repo.get(doc_id)
        if doc is None:
            return []
        text = field(doc, "abstract") or field(doc, "title")
        if not text:
            return []
        vec = self.embedder.embed_query(str(text)[:2000])
        payloads = self.store.search(vec, limit=(limit + 1) * CANDIDATE_FACTOR)
        return self._group(payloads, limit, exclude=doc_id)
