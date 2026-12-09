"""Operações de alto nível (download/ingest) usadas pela CLI e pela área admin."""
import threading

from tatool.config import Settings, get_settings
from tatool.embeddings import get_embedder
from tatool.ingest.pipeline import ingest_documents, record_metadata
from tatool.metadata.repo import DocumentRepo
from tatool.sources.registry import get_source, list_sources
from tatool.store import get_store


def run_download(source: str, settings: Settings, limit: int | None = None, echo=None) -> tuple[int, int]:
    src = get_source(source)
    ok = failed = 0
    for i, ref in enumerate(src.list_documents()):
        if limit is not None and i >= limit:
            break
        try:
            path = src.download(ref, settings.pdf_dir)
            ok += 1
            if echo:
                echo(f"[ok] {path}")
        except Exception as e:  # noqa: BLE001
            failed += 1
            if echo:
                echo(f"[erro] {ref.id}: {e}")
    return ok, failed


def run_metadata(source: str, settings: Settings, progress=None) -> int:
    """Grava só os metadados da fonte no SQLite (sem baixar PDFs). Retorna quantos."""
    repo = DocumentRepo(settings.sqlite_path)
    n = 0
    try:
        for ref in get_source(source).list_documents():
            record_metadata(repo, ref)
            n += 1
            if progress and n % 500 == 0:
                progress(n)
    finally:
        repo.close()
    return n


def run_ingest(settings: Settings, source: str | None = None, force: bool = False,
               limit: int | None = None, progress=None, embedder=None) -> dict[str, int]:
    embedder = embedder or get_embedder(settings)
    store = get_store(settings)
    repo = DocumentRepo(settings.sqlite_path)
    total = {"ingested": 0, "skipped": 0, "failed": 0, "missing": 0}
    for name in [source] if source else list_sources():
        src = get_source(name)
        counts = ingest_documents(
            src.list_documents(), src.local_dir, settings, embedder, store, repo,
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
