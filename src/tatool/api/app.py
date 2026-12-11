"""App FastAPI do TATool.

Subir:  uvicorn tatool.api.app:create_app --factory
        (ou `uvicorn tatool.api.app:app` para a instância pronta; ela é preguiçosa e só
        carrega o modelo de embeddings na primeira busca).

Admin: as rotas /api/admin/* exigem `Authorization: Bearer <TATOOL_ADMIN_TOKEN>`.
Se `admin_token` não estiver definido, TODAS as rotas admin ficam desabilitadas (403).
"""

import contextlib
import logging
import secrets
import threading
import time
from pathlib import Path
from typing import Any

from fastapi import BackgroundTasks, Depends, FastAPI, Header, HTTPException, Query
from fastapi import Path as PathParam
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from tatool.api.admin import AdminRunner, JobRegistry, StubAdminRunner
from tatool.api.schemas import (
    DocumentList,
    DocumentOut,
    JobAccepted,
    JobOut,
    PersonOut,
    SearchHitOut,
    SearchResponse,
    SourcesResponse,
)
from tatool.config import Settings, get_settings
from tatool.search.service import field

log = logging.getLogger(__name__)
WEB_DIR = Path(__file__).resolve().parent.parent / "web"


class Deps:
    """Contêiner com carga preguiçosa do serviço/repo reais (nada pesado no import)."""

    def __init__(self, settings: Settings, service=None, repo=None, admin_runner=None):
        self.settings = settings
        self._service = service
        self._repo = repo
        self.jobs = JobRegistry(admin_runner or StubAdminRunner())
        self._lock = threading.Lock()  # o aquecimento e a 1ª busca não criam o serviço duas vezes

    @property
    def repo(self):
        if self._repo is None:
            from tatool.metadata.repo import DocumentRepo

            self._repo = DocumentRepo(self.settings.sqlite_path)
        return self._repo

    @property
    def service(self):
        with self._lock:
            if self._service is None:
                from tatool.embeddings import get_embedder
                from tatool.search.service import SearchService
                from tatool.store.qdrant import QdrantStore

                self._service = SearchService(
                    get_embedder(self.settings), QdrantStore(self.settings), self.repo
                )
        return self._service

    def warm_up(self) -> None:
        """Carrega modelo e índice e faz uma consulta de teste, para que a primeira busca de
        verdade não espere ~15 s. Falhas só vão para o log: a busca tenta de novo quando pedida."""
        start = time.monotonic()
        try:
            self.service.embedder.embed_query("aquecimento")
            log.info("busca pronta em %.1f s", time.monotonic() - start)
        except Exception as e:  # noqa: BLE001
            log.warning("aquecimento da busca falhou: %s", e)


def normalize_sources(raw: Any) -> tuple[list[str], list[int], dict[str, int]]:
    """Aceita dict {"sources","years"}, tupla (sources, years) ou lista de linhas."""
    sources: list[Any] = []
    years: list[Any] = []
    if isinstance(raw, dict):
        sources, years = list(raw.get("sources", [])), list(raw.get("years", []))
    elif isinstance(raw, tuple) and len(raw) == 2:
        sources, years = list(raw[0]), list(raw[1])
    counts: dict[str, int] = {}
    names = []
    for s in sources:
        if isinstance(s, dict):
            name = s.get("source") or s.get("name")
            counts[name] = int(s.get("count", s.get("n", 0)))
        else:
            name = s
        names.append(str(name))
    return names, sorted({int(y) for y in years if y is not None}, reverse=True), counts


def to_document(doc: Any) -> DocumentOut:
    doc_id = field(doc, "doc_id")
    kw = field(doc, "keywords") or []
    if isinstance(kw, str):
        kw = [k.strip() for k in kw.replace(";", ",").split(",") if k.strip()]
    return DocumentOut(
        doc_id=doc_id,
        source=field(doc, "source"),
        title=field(doc, "title") or doc_id,
        year=field(doc, "year"),
        abstract=field(doc, "abstract"),
        keywords=list(kw),
        n_pages=field(doc, "n_pages"),
        status=field(doc, "status"),
        pdf_url=f"/api/documents/{doc_id}/pdf" if field(doc, "pdf_path") else None,
        authors=list(field(doc, "authors") or []),
        advisors=list(field(doc, "advisors") or []),
        coadvisors=list(field(doc, "coadvisors") or []),
        course=field(doc, "course"),
        kind=field(doc, "kind"),
        original_url=field(doc, "original_url"),
        original_pdf_url=field(doc, "original_pdf_url"),
    )


def resolve_pdf(settings: Settings, doc: Any) -> Path | None:
    """Resolve o PDF garantindo que fica dentro de pdf_dir (anti path traversal)."""
    pdf_path = field(doc, "pdf_path")
    if not pdf_path:
        return None
    base = settings.pdf_dir.resolve()
    p = Path(str(pdf_path))
    candidates = [p] if p.is_absolute() else [base / p, Path.cwd() / p]
    for c in candidates:
        try:
            r = c.resolve()
        except (OSError, RuntimeError):
            continue
        if r.is_relative_to(base) and r.suffix.lower() == ".pdf" and r.is_file():
            return r
    return None


def create_app(
    settings: Settings | None = None,
    service=None,
    repo=None,
    admin_runner: AdminRunner | None = None,
) -> FastAPI:
    from tatool.mcp_server import build_mcp, mcp_routes

    settings = settings or get_settings()
    deps = Deps(settings, service, repo, admin_runner)
    mcp = build_mcp(deps, settings.public_url)
    routes = mcp_routes(mcp)  # cria o gerenciador de sessões, que o lifespan põe para rodar

    @contextlib.asynccontextmanager
    async def lifespan(_app):
        async with mcp.session_manager.run():
            yield

    app = FastAPI(
        title="TATool",
        description="Busca semântica em TCCs. Documentação: /api (página) e /docs (interativa). "
        "Servidor MCP para assistentes em /mcp.",
        version="0.1",
        lifespan=lifespan,
    )
    app.router.routes.extend(routes)
    app.state.deps = deps

    def require_admin(authorization: str | None = Header(default=None)) -> None:
        token = settings.admin_token
        if not token:
            raise HTTPException(403, "Rotas admin desabilitadas (admin_token não definido)")
        supplied = (
            authorization[7:] if authorization and authorization.startswith("Bearer ") else ""
        )
        if not secrets.compare_digest(supplied.encode(), token.encode()):
            raise HTTPException(401, "Token inválido", headers={"WWW-Authenticate": "Bearer"})

    @app.get("/health", tags=["Serviço"], summary="Verifica se o serviço está no ar",
             openapi_extra={"x-exemplo": "/health"})
    def health():
        return {"status": "ok"}

    @app.get(
        "/api/search", response_model=SearchResponse, tags=["Busca"],
        summary="Busca TCCs pelo assunto",
        description="Busca semântica: a consulta em linguagem natural é comparada com trechos dos "
        "TCCs pelo significado, não só pelas palavras. Cada resultado traz o resumo e até dois "
        "trechos recortados em torno dos termos da consulta.",
        openapi_extra={"x-exemplo": "/api/search?q=detecção de fraude em transações&limit=3"},
    )
    def search(
        q: str = Query(..., min_length=1, description="O que você procura, em linguagem natural"),
        year: int | None = Query(None, description="Só TCCs deste ano"),
        source: str | None = Query(None, description="Só desta fonte (veja /api/sources)"),
        advisor: str | None = Query(
            None, description="Só TCCs orientados ou coorientados por esta pessoa (parte do nome)"
        ),
        author: str | None = Query(
            None, description="Só TCCs escritos por esta pessoa (parte do nome)"
        ),
        mode: str = Query(
            "hibrida", pattern="^(hibrida|semantica|palavras)$",
            description="hibrida (padrão: assunto + termos exatos), semantica (só pelo assunto, "
            "mesmo com outras palavras) ou palavras (só termos exatos, estilo BM25)",
        ),
        limit: int = Query(10, ge=1, le=50, description="Máximo de TCCs no resultado"),
    ):
        try:
            hits = deps.service.search(
                q, limit=limit, year=year, source=source, advisor=advisor, mode=mode,
                author=author,
            )
        except Exception as e:
            raise HTTPException(503, f"Busca indisponível: {e}") from e
        results = [SearchHitOut(**vars(h)) for h in hits]
        return SearchResponse(query=q, total=len(results), results=results)

    @app.get(
        "/api/documents", response_model=DocumentList, tags=["Documentos"],
        summary="Lista TCCs por orientador, autor, ano, fonte ou curso",
        description="Busca estruturada, sem assunto. Ex.: TCCs de 2018 orientados por Fulano. "
        "Nomes casam palavra a palavra, em qualquer ordem e sem acento. Mais recentes primeiro.",
        openapi_extra={"x-exemplo": "/api/documents?advisor=zanata&limit=5"},
    )
    def documents(
        advisor: str | None = Query(None, description="Orientador ou coorientador (parte do nome)"),
        author: str | None = Query(None, description="Autor (parte do nome)"),
        year: int | None = Query(None, description="Ano"),
        source: str | None = Query(None, description="Fonte (veja /api/sources)"),
        course: str | None = Query(None, description="Curso (parte do nome)"),
        limit: int = Query(50, ge=1, le=500, description="Máximo por página"),
        offset: int = Query(0, ge=0, description="Quantos pular (paginação)"),
    ):
        docs = deps.repo.find(
            advisor=advisor, author=author, year=year, source=source, course=course,
            limit=limit, offset=offset,
        )
        results = [to_document(d) for d in docs]
        return DocumentList(total=len(results), results=results)

    @app.get(
        "/api/people", response_model=list[PersonOut], tags=["Pessoas"],
        summary="Lista orientadores, coorientadores ou autores",
        description="Pessoas com o número de TCCs de cada uma, da que tem mais para a que tem "
        "menos. Útil para autocompletar nomes.",
        openapi_extra={"x-exemplo": "/api/people?q=vieira&limit=5"},
    )
    def people(
        role: str = Query(
            "advisor", pattern="^(author|advisor|coadvisor)$",
            description="advisor (orientação), coadvisor (coorientação) ou author (autoria)",
        ),
        q: str | None = Query(None, description="Parte do nome"),
        limit: int = Query(20, ge=1, le=200, description="Máximo de pessoas"),
    ):
        return [PersonOut(**p) for p in deps.repo.list_people(role, q=q, limit=limit)]

    def get_doc(doc_id: str):
        doc = deps.repo.get(doc_id)
        if doc is not None and doc.get("duplicate_of"):  # duplicata: responde pelo que ficou
            doc = deps.repo.get(doc["duplicate_of"])
        if doc is None:
            raise HTTPException(404, "Documento não encontrado")
        return doc

    # Rotas com sufixo antes da genérica {doc_id:path}.
    @app.get(
        "/api/documents/{doc_id:path}/pdf", tags=["Documentos"], summary="PDF do TCC",
        description="Devolve o PDF para abrir no navegador. 404 se o PDF ainda não foi baixado.",
        openapi_extra={"x-exemplo-doc": "/pdf"},
    )
    def document_pdf(
        doc_id: str = PathParam(description="Identificador do TCC, ex.: ufpr_datascience/1884/98932"),
    ):
        path = resolve_pdf(settings, get_doc(doc_id))
        if path is None:
            raise HTTPException(404, "PDF não encontrado")
        return FileResponse(
            path,
            media_type="application/pdf",
            content_disposition_type="inline",
            filename=path.name,
        )

    @app.get(
        "/api/documents/{doc_id:path}/similar", response_model=list[SearchHitOut],
        tags=["Documentos"], summary="TCCs semelhantes a um TCC",
        description="Compara o resumo do TCC com os demais e devolve os mais parecidos.",
        openapi_extra={"x-exemplo-doc": "/similar?limit=3"},
    )
    def document_similar(
        doc_id: str = PathParam(description="Identificador do TCC"),
        limit: int = Query(5, ge=1, le=20, description="Máximo de TCCs"),
    ):
        doc_id = get_doc(doc_id)["doc_id"]
        try:
            hits = deps.service.similar_documents(doc_id, limit=limit)
        except Exception as e:
            raise HTTPException(503, f"Busca indisponível: {e}") from e
        return [SearchHitOut(**vars(h)) for h in hits]

    @app.get(
        "/api/documents/{doc_id:path}", response_model=DocumentOut, tags=["Documentos"],
        summary="Dados de um TCC",
        description="Título, ano, curso, resumo, palavras-chave, autoria, orientação e link do PDF.",
        openapi_extra={"x-exemplo-doc": ""},
    )
    def document(doc_id: str = PathParam(description="Identificador do TCC")):
        return to_document(get_doc(doc_id))

    @app.get(
        "/api/sources", response_model=SourcesResponse, tags=["Acervo"],
        summary="Fontes e anos disponíveis",
        description="Fontes de TCCs (com quantos documentos cada uma tem) e anos presentes.",
        openapi_extra={"x-exemplo": "/api/sources"},
    )
    def sources():
        names, years, counts = normalize_sources(deps.repo.list_sources_and_years())
        if not counts:
            try:
                by_source = deps.repo.stats().get("by_source", {})
                counts = {str(k): int(v) for k, v in by_source.items()}
            except Exception:  # noqa: BLE001, S110 - contagens são opcionais
                pass
        return SourcesResponse(sources=names, years=years, counts=counts)

    @app.get(
        "/api/stats", tags=["Acervo"], summary="Estatísticas do acervo",
        description="Totais por situação (indexado, pendente, com falha), por fonte e por ano.",
        openapi_extra={"x-exemplo": "/api/stats"},
    )
    def stats():
        return deps.repo.stats()

    @app.post(
        "/api/admin/download",
        response_model=JobAccepted,
        status_code=202,
        dependencies=[Depends(require_admin)],
        tags=["Administração"], summary="Baixa PDFs de uma fonte (em segundo plano)",
        description="Exige o cabeçalho Authorization: Bearer <token de administração>.",
    )
    def admin_download(bg: BackgroundTasks, source: str | None = None):
        job = deps.jobs.create("download", source=source)
        bg.add_task(deps.jobs.run, job)
        return JobAccepted(job=JobOut(**job.as_dict()))

    @app.post(
        "/api/admin/ingest",
        response_model=JobAccepted,
        status_code=202,
        dependencies=[Depends(require_admin)],
        tags=["Administração"], summary="Indexa os PDFs baixados (em segundo plano)",
        description="Exige o cabeçalho Authorization: Bearer <token de administração>.",
    )
    def admin_ingest(bg: BackgroundTasks):
        job = deps.jobs.create("ingest")
        bg.add_task(deps.jobs.run, job)
        return JobAccepted(job=JobOut(**job.as_dict()))

    @app.get(
        "/api/admin/jobs", response_model=list[JobOut], dependencies=[Depends(require_admin)],
        tags=["Administração"], summary="Tarefas de administração e seu andamento",
        description="Exige o cabeçalho Authorization: Bearer <token de administração>.",
    )
    def admin_jobs():
        return [JobOut(**j.as_dict()) for j in deps.jobs.list()]

    from tatool.api.pages import build_router

    app.include_router(build_router(deps, require_admin_token=lambda t: _check(settings, t)))
    app.mount("/static", StaticFiles(directory=WEB_DIR / "static"), name="static")
    return app


def _check(settings: Settings, token: str | None) -> bool:
    return bool(settings.admin_token and token) and secrets.compare_digest(
        token.encode(), settings.admin_token.encode()
    )


def __getattr__(name: str):  # `uvicorn tatool.api.app:app` sem criar app no import
    if name == "app":
        return create_app()
    raise AttributeError(name)
