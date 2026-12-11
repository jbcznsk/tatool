"""Busca: consulta -> trechos (semântica, por termos ou híbrida) -> agrupamento por documento.

Modos: "hibrida" (padrão) junta a busca semântica (embeddings: acha o assunto mesmo com outras
palavras) com a busca por termos (BM25: acha nomes, siglas e termos exatos); "semantica" e
"palavras" usam um lado só."""

from collections.abc import Callable
from typing import Any

from tatool.models import SearchHit
from tatool.search.snippets import excerpt, is_noise, is_pretext, overlap

MAX_SNIPPETS = 2  # trechos do corpo por documento (o resumo vem à parte)
SNIPPET_CHARS = 320
ABSTRACT_CHARS = 420
CANDIDATE_FACTOR = 5
MAX_FILTER_DOCS = 5000
MODES = ("hibrida", "semantica", "palavras")  # teto de documentos de um orientador para filtrar a busca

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
        self, payloads: list[dict], limit: int, exclude: str | None = None, query: str = ""
    ) -> list[SearchHit]:
        """Agrupa chunks por documento. O score do documento é o do melhor chunk (mesmo que seja
        ruído, como o sumário: ele indica que o tema está no TCC), mas só trechos legíveis viram
        snippet. O resumo é anexado à parte, recortado nos termos da consulta."""
        hits: dict[str, SearchHit] = {}
        full_abstract: dict[str, str] = {}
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
            text = p.get("text") or ""
            if p.get("type") == "abstract":
                full_abstract.setdefault(doc_id, text)
                continue
            # Capa e página do resumo só repetem título/resumo: não viram trecho. Guarda um
            # candidato extra para repor o que for descartado por repetir o resumo.
            if len(hit.snippets) > MAX_SNIPPETS or is_noise(text) or p.get("page") == 1:
                continue
            cut = excerpt(text, query, SNIPPET_CHARS)
            if cut and not is_pretext(cut) and all(s["text"] != cut for s in hit.snippets):
                hit.snippets.append(
                    {"text": cut, "page": p.get("page"), "type": "body", "score": score}
                )
        ranked = sorted(hits.values(), key=lambda h: h.score, reverse=True)[:limit]
        for h in ranked:
            doc = self.repo.get(h.doc_id)
            h.authors = list(field(doc, "authors") or [])
            h.advisors = list(field(doc, "advisors") or [])
            h.course = field(doc, "course")
            abstract = full_abstract.get(h.doc_id) or field(doc, "abstract")
            if abstract:
                h.abstract = excerpt(str(abstract), query, ABSTRACT_CHARS)
                h.snippets = [s for s in h.snippets if overlap(s["text"], str(abstract)) < 0.6]
            h.snippets.sort(key=lambda s: s["score"], reverse=True)
            del h.snippets[MAX_SNIPPETS:]
        return ranked

    def search(
        self,
        query: str,
        limit: int = 10,
        year: int | None = None,
        source: str | None = None,
        advisor: str | None = None,
        mode: str = "hibrida",
        author: str | None = None,
    ) -> list[SearchHit]:
        """Busca por assunto; com `advisor`, só entre os TCCs orientados (ou coorientados)
        por essa pessoa; com `author`, só entre os escritos por ela. Num índice sem a parte por
        termos, todo modo vira "semantica"."""
        if mode not in MODES:
            raise ValueError(f"modo desconhecido: {mode} (use {', '.join(MODES)})")
        query = (query or "").strip()
        if not query:
            return []
        if not getattr(self.store, "hybrid", False):
            mode = "semantica"
        doc_ids = None
        advisor = (advisor or "").strip() or None
        author = (author or "").strip() or None
        if advisor or author:
            docs = self.repo.find(
                advisor=advisor, author=author, year=year, source=source, limit=MAX_FILTER_DOCS
            )
            doc_ids = [field(d, "doc_id") for d in docs]
            if not doc_ids:
                return []
        vec = None if mode == "palavras" else self.embedder.embed_query(query)
        payloads = self.store.search(
            vec, limit=limit * CANDIDATE_FACTOR, year=year, source=source, doc_ids=doc_ids,
            text=None if mode == "semantica" else query,
        )
        hits = self._group(payloads, limit, query=query)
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
