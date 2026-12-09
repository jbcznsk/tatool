"""Contratos de dados compartilhados entre os módulos. Não quebrar sem avisar."""
from dataclasses import dataclass, field


@dataclass(frozen=True)
class DocRef:
    id: str  # estável, ex: "ufpr_bcc/2016 Titulo"
    source: str  # ex: "ufpr_bcc"
    title: str
    year: int | None
    url: str
    filename: str  # caminho relativo dentro de pdf_dir/<source>/
    abstract: str | None = None  # metadados da fonte, quando disponíveis (preferidos ao do PDF)
    keywords: tuple[str, ...] = ()
    authors: tuple[str, ...] = ()
    advisors: tuple[str, ...] = ()
    coadvisors: tuple[str, ...] = ()
    course: str | None = None  # ex.: "Direito", "Data Science e Big Data"
    kind: str | None = None  # tipo na fonte, ex.: "TCC Graduação Digital"
    original_url: str | None = None  # página do TCC na fonte ("Link para a página original")
    original_pdf_url: str | None = None  # PDF direto na fonte (para servir de lá no futuro)


@dataclass
class ExtractedDoc:
    doc_id: str
    title: str
    year: int | None
    abstract: str | None
    keywords: list[str]
    pages: list[str]  # texto por página (índice 0 = página 1)


@dataclass
class Chunk:
    doc_id: str
    idx: int
    text: str
    page: int | None
    type: str = "body"  # "body" | "abstract"


@dataclass
class SearchHit:
    doc_id: str
    title: str
    year: int | None
    source: str
    score: float
    snippets: list[dict] = field(default_factory=list)  # {"text","page","type","score"}
    abstract: str | None = None  # recorte do resumo, centrado nos termos da consulta
    authors: list[str] = field(default_factory=list)
    advisors: list[str] = field(default_factory=list)
    course: str | None = None
