"""Operações de alto nível (download/ingest) usadas pela CLI e pela área admin."""
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

from tatool.config import Settings, get_settings
from tatool.embeddings import get_embedder
from tatool.ingest.pipeline import ingest_documents, record_metadata
from tatool.metadata.dedupe import dedupe
from tatool.metadata.repo import DocumentRepo
from tatool.sources.registry import get_source, list_sources
from tatool.store import get_store


def plan_download(source: str, settings: Settings, limit: int | None = None):
    """O que falta baixar de uma fonte: (fonte, refs a baixar, quantos já estão no disco).
    Fontes do acervo leem a lista do banco (rode `tatool metadata` antes); as demais, da fonte.
    Pula duplicatas e usa o link direto do PDF quando já conhecido."""
    src = get_source(source)
    repo = DocumentRepo(settings.sqlite_path)
    try:
        duplicates = repo.duplicate_ids()  # não baixa o mesmo TCC duas vezes
        pdf_links = repo.original_pdf_urls()  # link direto já conhecido: pula a página do item
        rows = repo.source_rows(source) if hasattr(src, "ref_from_row") else []
    finally:
        repo.close()
    refs = [src.ref_from_row(r) for r in rows] if rows else list(src.list_documents())
    refs = [
        replace(r, original_pdf_url=r.original_pdf_url or pdf_links.get(r.id))
        for r in refs
        if r.id not in duplicates
    ]
    todo = [r for r in refs if not src.local_path(r, settings.pdf_dir).exists()]
    have = len(refs) - len(todo)
    return src, todo[:limit] if limit is not None else todo, have


def run_download(
    source: str,
    settings: Settings,
    limit: int | None = None,
    echo=None,
    workers: int = 1,
    on_start=None,
    on_result=None,
) -> tuple[int, int]:
    """Baixa o que falta. `on_start(total, ja_baixados)` e `on_result(ref, path, erro)` servem
    para barra de progresso; `workers` conexões em paralelo (seja gentil com a fonte)."""
    src, todo, have = plan_download(source, settings, limit)
    if on_start:
        on_start(len(todo), have)
    ok = failed = 0

    def one(ref):
        try:
            return ref, src.download(ref, settings.pdf_dir), None
        except Exception as e:  # noqa: BLE001
            return ref, None, e

    pool = ThreadPoolExecutor(max_workers=max(1, workers))
    try:
        for ref, path, err in pool.map(one, todo):
            if err is None:
                ok += 1
                if echo:
                    echo(f"[ok] {path}")
            else:
                failed += 1
                if echo:
                    echo(f"[erro] {ref.id}: {err}")
            if on_result:
                on_result(ref, path, err)
    finally:  # Ctrl+C: não começa novos downloads (o arquivo só aparece quando completo)
        pool.shutdown(wait=True, cancel_futures=True)
    return ok, failed


def run_metadata(source: str, settings: Settings, progress=None) -> tuple[int, dict]:
    """Grava só os metadados da fonte no SQLite (sem baixar PDFs), os links diretos dos PDFs
    (se a fonte sabe listá-los) e recalcula as duplicatas.
    Retorna (quantos registros, resumo das duplicatas)."""
    repo = DocumentRepo(settings.sqlite_path)
    src = get_source(source)
    n = 0
    try:
        for ref in src.list_documents():
            record_metadata(repo, ref)
            n += 1
            if progress and n % 500 == 0:
                progress(n)
        if hasattr(src, "pdf_links"):
            if progress:
                progress("links dos PDFs...")
            repo.set_original_pdf_urls(src.pdf_links())
        return n, run_dedupe(settings, repo)
    finally:
        repo.close()


def run_dedupe(settings: Settings, repo: DocumentRepo | None = None) -> dict:
    """Marca as duplicatas e tira do índice local as que já estavam indexadas."""
    own = repo is None
    repo = repo or DocumentRepo(settings.sqlite_path)
    try:
        report = dedupe(repo)
        if report["indexed_duplicates"]:
            store = get_store(settings)
            for doc_id in report["indexed_duplicates"]:
                store.delete_document(doc_id)
        return report
    finally:
        if own:
            repo.close()


def source_refs(src, repo: DocumentRepo) -> list:
    """Fontes do acervo: a lista vem do banco (já coletada por `tatool metadata`, sem refazer o
    OAI); se o banco ainda não tem nada dela, ou nas demais fontes, vem da própria fonte."""
    rows = repo.source_rows(src.name) if hasattr(src, "ref_from_row") else []
    return [src.ref_from_row(r) for r in rows] if rows else list(src.list_documents())


def run_ingest(settings: Settings, source: str | None = None, force: bool = False,
               limit: int | None = None, progress=None, embedder=None,
               on_start=None) -> dict[str, int]:
    """`on_start(total)`: quantos PDFs baixados serão verificados (para barra de progresso;
    `progress(doc_id, status)` é chamado para cada um, com status ok/failed/skipped)."""
    embedder = embedder or get_embedder(settings)
    store = get_store(settings)
    repo = DocumentRepo(settings.sqlite_path)
    total = {"ingested": 0, "skipped": 0, "failed": 0, "missing": 0, "duplicate": 0}
    duplicates = repo.duplicate_ids()
    plan = [(src, source_refs(src, repo))
            for src in map(get_source, [source] if source else list_sources())]
    if on_start:
        on_start(sum(
            1 for src, refs in plan for r in refs
            if r.id not in duplicates and (settings.pdf_dir / src.local_dir / r.filename).exists()
        ))
    for src, refs in plan:
        counts = ingest_documents(
            refs, src.local_dir, settings, embedder, store, repo,
            force=force, limit=limit, progress=progress,
        )
        for k, v in counts.items():
            total[k] += v
    return total


class RealAdminRunner:
    def __init__(self, settings: Settings | None = None):
        self.settings = settings or get_settings()

    def download(self, source: str | None = None) -> str | None:
        ok = failed = 0
        for name in [source] if source else list_sources():
            o, f = run_download(name, self.settings)
            ok, failed = ok + o, failed + f
        return f"{ok} ok, {failed} falhas"

    def ingest(self) -> str | None:
        return str(run_ingest(self.settings))


def create_default_app():
    from tatool.api.app import create_app

    settings = get_settings()
    app = create_app(settings=settings, admin_runner=RealAdminRunner(settings))
    # Carrega o modelo em segundo plano assim que o servidor sobe (a página abre na hora).
    threading.Thread(target=app.state.deps.warm_up, name="aquecimento", daemon=True).start()
    return app
