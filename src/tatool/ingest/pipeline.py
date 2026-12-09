"""Pipeline de ingestão: PDF -> texto -> chunks -> embeddings -> store + metadados."""
import hashlib
import logging
from collections.abc import Callable, Iterable
from pathlib import Path

from tatool.config import Settings
from tatool.ingest.chunk import chunk_document
from tatool.ingest.extract import ExtractionError, extract_pdf
from tatool.models import DocRef

log = logging.getLogger(__name__)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def record_metadata(repo, ref: DocRef) -> None:
    """Grava os metadados da fonte (sem mexer em status/PDF). Cria o documento como 'pending'."""
    fields = {"source": ref.source, "title": ref.title, "year": ref.year}
    if ref.abstract:
        fields["abstract"] = ref.abstract
    if ref.keywords:
        fields["keywords"] = list(ref.keywords)
    if ref.course:
        fields["course"] = ref.course
    if ref.kind:
        fields["kind"] = ref.kind
    if ref.original_url:
        fields["original_url"] = ref.original_url
    if ref.original_pdf_url:
        fields["original_pdf_url"] = ref.original_pdf_url
    repo.upsert_document(ref.id, **fields)
    if ref.authors or ref.advisors or ref.coadvisors:
        repo.set_people(
            ref.id, authors=ref.authors, advisors=ref.advisors, coadvisors=ref.coadvisors
        )


def ingest_documents(
    refs: Iterable[DocRef],
    local_dir: str,
    settings: Settings,
    embedder,
    store,
    repo,
    force: bool = False,
    limit: int | None = None,
    progress: Callable[[str, str], None] | None = None,
) -> dict[str, int]:
    """Ingere os PDFs em settings.pdf_dir/local_dir. Incremental via sha256."""
    store.ensure_collection(embedder.dim, embedder.model_name)
    counts = {"ingested": 0, "skipped": 0, "failed": 0, "missing": 0, "duplicate": 0}
    duplicates = repo.duplicate_ids()
    done = 0
    for ref in refs:
        if ref.id in duplicates:  # o mesmo TCC já está (ou vai estar) indexado por outro id
            counts["duplicate"] += 1
            continue
        path = settings.pdf_dir / local_dir / ref.filename
        if not path.exists():
            # Ainda não baixado (ex.: acervo grande baixado aos poucos): fica 'pending'.
            counts["missing"] += 1
            if progress:
                progress(ref.id, "missing")
            continue
        sha = sha256_file(path)
        if not force and not repo.needs_ingest(ref.id, sha):
            counts["skipped"] += 1
            if progress:
                progress(ref.id, "skipped")
            continue
        if limit is not None and done >= limit:
            break
        done += 1
        try:
            doc = extract_pdf(path, ref.id, ref.title, ref.year)
            if ref.abstract:
                doc.abstract = ref.abstract
            if ref.keywords and not doc.keywords:
                doc.keywords = list(ref.keywords)
            chunks = chunk_document(doc, settings.chunk_tokens, settings.chunk_overlap)
            if not chunks:
                raise ExtractionError("nenhum chunk gerado")
            vectors = embedder.embed_passages([c.text for c in chunks])
            store.delete_document(ref.id)
            store.upsert_chunks(
                chunks, vectors, {"title": ref.title, "year": ref.year, "source": ref.source}
            )
            record_metadata(repo, ref)
            repo.upsert_document(
                ref.id, source=ref.source, title=ref.title, year=ref.year,
                pdf_path=str(path.relative_to(settings.pdf_dir)), pdf_sha256=sha,
                status="ingested", error=None, abstract=doc.abstract,
                keywords=doc.keywords, n_pages=len(doc.pages),
            )
            counts["ingested"] += 1
            status = "ok"
        except Exception as e:  # noqa: BLE001
            log.warning("falha ao ingerir %s: %s", ref.id, e)
            repo.upsert_document(ref.id, source=ref.source, title=ref.title, year=ref.year,
                                 pdf_path=str(path.relative_to(settings.pdf_dir)),
                                 pdf_sha256=sha, status="failed", error=str(e))
            counts["failed"] += 1
            status = "failed"
        if progress:
            progress(ref.id, status)
    return counts
