"""Páginas HTML (Jinja2 + HTMX) servidas pelo mesmo app."""

from collections.abc import Callable
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from markupsafe import escape

from tatool.search.service import MODES, field
from tatool.search.snippets import excerpt, highlight

LIST_LIMIT = 100  # TCCs mostrados quando só o orientador é informado
SUGGESTIONS = 6
TEASER_CHARS = 240
API_TAGS = ["Busca", "Documentos", "Pessoas", "Acervo", "Serviço", "Administração"]
TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "web" / "templates"


def _int_or_none(v: str | None) -> int | None:
    try:
        return int(v) if v not in (None, "") else None
    except ValueError:
        return None


def _schema_type(sch: dict, schemas: dict) -> str:
    """Descreve o tipo de um schema OpenAPI em poucas palavras (ex.: 'lista de texto')."""
    if "$ref" in sch:
        return sch["$ref"].rsplit("/", 1)[-1]
    if "anyOf" in sch:
        kinds = [_schema_type(x, schemas) for x in sch["anyOf"] if x.get("type") != "null"]
        return " ou ".join(kinds) or "nulo"
    names = {"string": "texto", "integer": "inteiro", "number": "número", "boolean": "sim/não",
             "object": "objeto"}
    if sch.get("type") == "array":
        return "lista de " + _schema_type(sch.get("items", {}), schemas)
    return names.get(sch.get("type", ""), sch.get("type", "qualquer"))


def _fields(name: str, schemas: dict, depth: int = 0) -> list[dict]:
    """Campos de um schema (e dos objetos dentro dele, um nível abaixo)."""
    out = []
    for field_name, sch in schemas.get(name, {}).get("properties", {}).items():
        out.append({"name": field_name, "type": _schema_type(sch, schemas), "depth": depth})
        ref = sch.get("$ref") or sch.get("items", {}).get("$ref")
        if ref and depth == 0:
            out += _fields(ref.rsplit("/", 1)[-1], schemas, depth + 1)
    return out


def curl_example(base: str, example: str) -> str:
    """curl legível: parâmetros com --data-urlencode em vez de %C3%A7 no endereço."""
    path, _, query = example.partition("?")
    parts = [f'curl -G "{base}{path}"']
    for pair in filter(None, query.split("&")):
        parts.append(f'--data-urlencode "{pair}"')
    return " \\\n  ".join(parts) if len(parts) > 1 else f'curl "{base}{path}"'


def api_reference(spec: dict, sample_doc_id: str | None) -> list[dict]:
    """Agrupa as rotas da especificação OpenAPI por tag, já prontas para o template."""
    schemas = spec.get("components", {}).get("schemas", {})
    groups: dict[str, list[dict]] = {t: [] for t in API_TAGS}
    for path, ops in spec.get("paths", {}).items():
        for method, op in ops.items():
            params = [
                {
                    "name": prm["name"],
                    "where": {"query": "consulta", "path": "caminho", "header": "cabeçalho"}.get(
                        prm["in"], prm["in"]
                    ),
                    "required": prm.get("required", False),
                    "type": _schema_type(prm.get("schema", {}), schemas),
                    "default": prm.get("schema", {}).get("default"),
                    "description": prm.get("description") or prm.get("schema", {}).get(
                        "description", ""
                    ),
                }
                for prm in op.get("parameters", [])
                if prm["name"] != "authorization"
            ]
            example = op.get("x-exemplo")
            if example is None and "x-exemplo-doc" in op and sample_doc_id:
                example = f"/api/documents/{sample_doc_id}{op['x-exemplo-doc']}"
            resp = op.get("responses", {})
            ok = resp.get("200") or resp.get("202") or {}
            sch = ok.get("content", {}).get("application/json", {}).get("schema", {})
            ref = sch.get("$ref") or sch.get("items", {}).get("$ref")
            groups.setdefault((op.get("tags") or ["Outros"])[0], []).append(
                {
                    "method": method.upper(),
                    "path": path,
                    "summary": op.get("summary", ""),
                    "description": op.get("description", ""),
                    "params": params,
                    "example": example,
                    "example_href": quote(example, safe="/?=&:") if example else None,
                    "admin": "Administração" in (op.get("tags") or []),
                    "response": _schema_type(sch, schemas) if sch else None,
                    "fields": _fields(ref.rsplit("/", 1)[-1], schemas) if ref else [],
                }
            )
    return [{"tag": t, "routes": r} for t, r in groups.items() if r]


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
    def index(request: Request, advisor: str = "", author: str = ""):
        advisor, author = advisor.strip(), author.strip()
        ctx = {**filters(), "advisor": advisor, "author": author}
        # Com orientador ou autor na URL, a lista deles carrega já (sem sugestões).
        ctx["suggestions"] = [] if advisor or author else suggestions()
        return templates.TemplateResponse(request, "index.html", ctx)

    @router.get("/ui/sugestoes", response_class=HTMLResponse)
    def more_suggestions(request: Request):
        return templates.TemplateResponse(
            request, "_suggestions.html", {"suggestions": suggestions()}
        )

    @router.get("/api", response_class=HTMLResponse)
    def api_docs(request: Request):
        try:
            sample = deps.repo.random(1)
        except Exception:  # noqa: BLE001
            sample = []
        groups = api_reference(request.app.openapi(), sample[0]["doc_id"] if sample else None)
        # Atrás do Caddy o app recebe http; o esquema real vem em X-Forwarded-Proto.
        scheme = request.headers.get("x-forwarded-proto", request.url.scheme)
        base = f"{scheme}://{request.headers.get('host', request.url.netloc)}"
        for g in groups:
            for r in g["routes"]:
                r["curl"] = curl_example(base, r["example"]) if r["example"] else None
        return templates.TemplateResponse(request, "api.html", {"groups": groups, "base": base})

    @router.get("/ui/results", response_class=HTMLResponse)
    def results(
        request: Request,
        q: str = "",
        year: str = "",
        source: str = "",
        advisor: str = "",
        author: str = "",
        mode: str = "semantica",  # a página usa só a semântica (seletor escondido)
        limit: int = Query(10, ge=1, le=50),
    ):
        advisor, author = advisor.strip(), author.strip()
        mode = mode if mode in MODES else "semantica"
        ctx: dict = {
            "q": q.strip(), "advisor": advisor, "author": author,
            "hits": [], "docs": None, "error": None,
        }
        try:
            if ctx["q"]:
                ctx["hits"] = deps.service.search(
                    ctx["q"], limit=limit, year=_int_or_none(year), source=source or None,
                    advisor=advisor or None, author=author or None, mode=mode,
                )
            elif advisor or author:  # sem assunto: lista os TCCs da pessoa
                ctx["docs"] = deps.repo.find(
                    advisor=advisor or None, author=author or None,
                    year=_int_or_none(year), source=source or None,
                    limit=LIST_LIMIT,
                )
                ctx["list_limit"] = LIST_LIMIT
        except Exception as e:  # noqa: BLE001
            ctx["error"] = str(e)
        return templates.TemplateResponse(request, "_results.html", ctx)

    def people_options(role: str, q: str) -> HTMLResponse:
        """<option>s para o <datalist> de um campo de pessoa (autocompletar)."""
        try:
            people = deps.repo.list_people(role, q=q, limit=12) if q.strip() else []
        except Exception:  # noqa: BLE001
            people = []
        opts = "".join(
            f'<option value="{escape(p["name"])}">{p["documents"]} TCCs</option>' for p in people
        )
        return HTMLResponse(opts)

    @router.get("/ui/orientadores", response_class=HTMLResponse)
    def advisor_options(advisor: str = ""):
        return people_options("advisor", advisor)

    @router.get("/ui/autores", response_class=HTMLResponse)
    def author_options(author: str = ""):
        return people_options("author", author)

    @router.get("/documento/{doc_id:path}", response_class=HTMLResponse)
    def document(request: Request, doc_id: str):
        raw = deps.repo.get(doc_id)
        if raw is not None and raw.get("duplicate_of"):  # links antigos levam ao que ficou
            return RedirectResponse(f"/documento/{quote(raw['duplicate_of'])}", status_code=301)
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
