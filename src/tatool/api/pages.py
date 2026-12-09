"""Páginas HTML (Jinja2 + HTMX) servidas pelo mesmo app."""

from collections.abc import Callable
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, Form, Query, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from markupsafe import escape

from tatool.search.service import field
from tatool.search.snippets import excerpt, highlight

LIST_LIMIT = 100  # TCCs mostrados quando só o orientador é informado
SUGGESTIONS = 6
TEASER_CHARS = 240
TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "web" / "templates"


def _int_or_none(v: str | None) -> int | None:
    try:
        return int(v) if v not in (None, "") else None
    except ValueError:
        return None


def build_router(deps, require_admin_token: Callable[[str | None], bool]) -> APIRouter:
    from tatool.api.app import normalize_sources, resolve_pdf, to_document

    templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
    templates.env.filters["highlight"] = highlight
    router = APIRouter(include_in_schema=False)

    def filters() -> dict:
        try:
            names, years, _ = normalize_sources(deps.repo.list_sources_and_years())
        except Exception:  # noqa: BLE001 - página deve abrir mesmo sem base
            names, years = [], []
        return {"sources": names, "years": years}

    def suggestions() -> list[dict]:
        try:
            docs = deps.repo.random(SUGGESTIONS)
        except Exception:  # noqa: BLE001 - página deve abrir mesmo sem base
            return []
        return [
            {**d, "teaser": excerpt(d["abstract"], "", TEASER_CHARS) if d.get("abstract") else ""}
            for d in docs
        ]

    @router.get("/", response_class=HTMLResponse)
    def index(request: Request, advisor: str = ""):
        advisor = advisor.strip()
        ctx = {**filters(), "advisor": advisor}
        ctx["suggestions"] = [] if advisor else suggestions()  # com orientador, a lista carrega já
        return templates.TemplateResponse(request, "index.html", ctx)

    @router.get("/ui/sugestoes", response_class=HTMLResponse)
    def more_suggestions(request: Request):
        return templates.TemplateResponse(
            request, "_suggestions.html", {"suggestions": suggestions()}
        )

    @router.get("/ui/results", response_class=HTMLResponse)
    def results(
        request: Request,
        q: str = "",
        year: str = "",
        source: str = "",
        advisor: str = "",
        limit: int = Query(10, ge=1, le=50),
    ):
        advisor = advisor.strip()
        ctx: dict = {"q": q.strip(), "advisor": advisor, "hits": [], "docs": None, "error": None}
        try:
            if ctx["q"]:
                ctx["hits"] = deps.service.search(
                    ctx["q"], limit=limit, year=_int_or_none(year), source=source or None,
                    advisor=advisor or None,
                )
            elif advisor:  # sem assunto: lista os TCCs do orientador
                ctx["docs"] = deps.repo.find(
                    advisor=advisor, year=_int_or_none(year), source=source or None,
                    limit=LIST_LIMIT,
                )
                ctx["list_limit"] = LIST_LIMIT
        except Exception as e:  # noqa: BLE001
            ctx["error"] = str(e)
        return templates.TemplateResponse(request, "_results.html", ctx)

    @router.get("/ui/orientadores", response_class=HTMLResponse)
    def advisor_options(advisor: str = ""):
        """<option>s para o <datalist> do campo orientador (autocompletar)."""
        try:
            people = deps.repo.list_people("advisor", q=advisor, limit=12) if advisor.strip() else []
        except Exception:  # noqa: BLE001
            people = []
        opts = "".join(
            f'<option value="{escape(p["name"])}">{p["documents"]} TCCs</option>' for p in people
        )
        return HTMLResponse(opts)

    @router.get("/documento/{doc_id:path}", response_class=HTMLResponse)
    def document(request: Request, doc_id: str):
        raw = deps.repo.get(doc_id)
        if raw is None:
            return templates.TemplateResponse(
                request,
                "document.html",
                {"doc": None, "similar": [], "has_pdf": False},
                status_code=404,
            )
        try:
            similar = deps.service.similar_documents(doc_id, limit=5)
        except Exception:  # noqa: BLE001
            similar = []
        ctx = {
            "doc": to_document(raw),
            "similar": similar,
            "has_pdf": resolve_pdf(deps.settings, raw) is not None,
        }
        return templates.TemplateResponse(request, "document.html", ctx)

    def jobs_ctx(request: Request, token: str | None, extra: dict | None = None) -> dict:
        ok = require_admin_token(token)
        return {
            "jobs": [j.as_dict() for j in deps.jobs.list()] if ok else [],
            "token": token or "",
            "authorized": ok,
            "disabled": not deps.settings.admin_token,
            **(extra or {}),
        }

    @router.get("/admin", response_class=HTMLResponse)
    def admin(request: Request):
        try:
            stats = deps.repo.stats()
        except Exception:  # noqa: BLE001
            stats = {}
        return templates.TemplateResponse(
            request,
            "admin.html",
            {
                "stats": stats,
                "disabled": not deps.settings.admin_token,
                "sources": filters()["sources"],
            },
        )

    @router.get("/admin/jobs", response_class=HTMLResponse)
    def admin_jobs(request: Request, token: str = ""):
        return templates.TemplateResponse(request, "_jobs.html", jobs_ctx(request, token))

    @router.post("/admin/run/{kind}", response_class=HTMLResponse)
    def admin_run(
        request: Request,
        kind: str,
        bg: BackgroundTasks,
        token: str = Form(""),
        source: str = Form(""),
    ):
        error = None
        if kind not in ("download", "ingest"):
            error = "Ação desconhecida."
        elif not deps.settings.admin_token:
            error = "Administração desabilitada: defina TATOOL_ADMIN_TOKEN."
        elif not require_admin_token(token):
            error = "Token inválido."
        else:
            job = deps.jobs.create(
                kind, **({"source": source or None} if kind == "download" else {})
            )
            bg.add_task(deps.jobs.run, job)
        ctx = jobs_ctx(request, token, {"error": error})
        return templates.TemplateResponse(request, "_jobs.html", ctx)

    _ = field  # reservado para filtros de template
    return router
