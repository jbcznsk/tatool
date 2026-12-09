import pymupdf

from tatool.config import Settings
from tatool.embeddings.fake import FakeEmbedder
from tatool.ingest.extract import ExtractionError, NoTextError, extract_pdf
from tatool.ingest.pipeline import ingest_documents
from tatool.metadata.repo import DocumentRepo
from tatool.models import DocRef
from tatool.store.qdrant import QdrantStore


def _pdf(path, text):
    d = pymupdf.open()
    p = d.new_page()
    p.insert_textbox(pymupdf.Rect(40, 40, 550, 800), text, fontsize=9)
    d.save(path)


def test_extract_errors(tmp_path):
    bad = tmp_path / "x.pdf"
    bad.write_bytes(b"nao e pdf")
    try:
        extract_pdf(bad, "i", "t", None)
        assert False
    except ExtractionError:
        pass
    empty = tmp_path / "e.pdf"
    d = pymupdf.open(); d.new_page(); d.save(empty)
    try:
        extract_pdf(empty, "i", "t", None)
        assert False
    except NoTextError:
        pass


def test_pipeline_incremental(tmp_path):
    s = Settings(pdf_dir=tmp_path, sqlite_path=tmp_path / "db.sqlite", qdrant_path=None)
    (tmp_path / "src").mkdir()
    _pdf(tmp_path / "src" / "2020 A.pdf", "RESUMO\n" + "Este trabalho estuda redes neurais. " * 20
         + "\nPalavras-chave: redes, neurais\n" + "corpo do texto " * 200)
    ref = DocRef("s/2020 A", "s", "A", 2020, "u", "2020 A.pdf")
    emb, store, repo = FakeEmbedder(), QdrantStore(s), DocumentRepo(s.sqlite_path)
    c1 = ingest_documents([ref], "src", s, emb, store, repo)
    assert c1["ingested"] == 1
    c2 = ingest_documents([ref], "src", s, emb, store, repo)
    assert c2 == {"ingested": 0, "skipped": 1, "failed": 0, "missing": 0, "duplicate": 0}
    assert repo.get("s/2020 A")["status"] == "ingested"
    hits = store.search(emb.embed_query("redes neurais"), 3)
    assert hits and hits[0]["doc_id"] == "s/2020 A"


def test_run_ingest_from_db_with_progress(tmp_path, monkeypatch):
    from tatool.runner import run_ingest
    from tatool.sources.ufpr_dspace import UfprGraduacaoSource

    s = Settings(pdf_dir=tmp_path, sqlite_path=tmp_path / "db.sqlite", qdrant_path=None)
    repo = DocumentRepo(s.sqlite_path)
    for n in (1, 2):
        repo.upsert_document(f"ufpr_graduacao/1884/{n}", source="ufpr_graduacao", title=f"T{n}",
                             year=2020, abstract=f"Resumo do acervo {n}.", course="Turismo")
    repo.close()
    (tmp_path / "graduacao").mkdir()
    _pdf(tmp_path / "graduacao" / "1.pdf", "RESUMO\nOutro resumo do PDF.\n" + "texto " * 300)

    class Src(UfprGraduacaoSource):
        def list_documents(self):
            raise AssertionError("a lista vem do banco")

    monkeypatch.setattr("tatool.runner.get_source", lambda name: Src())
    monkeypatch.setattr("tatool.runner.get_store", lambda st: QdrantStore(st))
    starts, events = [], []
    counts = run_ingest(s, "ufpr_graduacao", embedder=FakeEmbedder(dim=16),
                        on_start=starts.append, progress=lambda d, st: events.append(st))
    assert starts == [1] and counts["ingested"] == 1 and counts["missing"] == 1
    assert events == ["missing", "ok"] or events == ["ok", "missing"]
    doc = DocumentRepo(s.sqlite_path).get("ufpr_graduacao/1884/1")
    assert doc["status"] == "ingested" and doc["abstract"] == "Resumo do acervo 1."
    assert doc["course"] == "Turismo"
