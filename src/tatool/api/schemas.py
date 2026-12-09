from pydantic import BaseModel, Field


class Snippet(BaseModel):
    text: str
    page: int | None = None
    type: str = "body"
    score: float = 0.0


class SearchHitOut(BaseModel):
    doc_id: str
    title: str
    year: int | None = None
    source: str = ""
    score: float
    snippets: list[Snippet] = Field(default_factory=list)
    abstract: str | None = None
    authors: list[str] = Field(default_factory=list)
    advisors: list[str] = Field(default_factory=list)
    course: str | None = None


class SearchResponse(BaseModel):
    query: str
    total: int
    results: list[SearchHitOut]


class DocumentOut(BaseModel):
    doc_id: str
    source: str | None = None
    title: str
    year: int | None = None
    abstract: str | None = None
    keywords: list[str] = Field(default_factory=list)
    n_pages: int | None = None
    status: str | None = None
    pdf_url: str | None = None
    authors: list[str] = Field(default_factory=list)
    advisors: list[str] = Field(default_factory=list)
    coadvisors: list[str] = Field(default_factory=list)
    course: str | None = None
    kind: str | None = None
    original_url: str | None = None  # página do TCC na fonte
    original_pdf_url: str | None = None  # PDF direto na fonte


class DocumentList(BaseModel):
    total: int  # quantos vieram nesta página
    results: list[DocumentOut]


class PersonOut(BaseModel):
    name: str
    documents: int


class SourcesResponse(BaseModel):
    sources: list[str]
    years: list[int]
    counts: dict[str, int] = Field(default_factory=dict)


class JobOut(BaseModel):
    id: str
    kind: str
    params: dict = Field(default_factory=dict)
    status: str  # queued | running | done | error | not_implemented
    message: str | None = None
    started_at: float
    finished_at: float | None = None


class JobAccepted(BaseModel):
    job: JobOut
