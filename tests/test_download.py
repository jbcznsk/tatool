from pathlib import Path

from tatool.config import Settings
from tatool.metadata.repo import DocumentRepo
from tatool.models import DocRef
from tatool.sources.ufpr_dspace import UfprGraduacaoSource


class FakeSource(UfprGraduacaoSource):
    def __init__(self):
        super().__init__(delay=0)
        self.calls = []

    def list_documents(self):
        raise AssertionError("acervo: a lista vem do banco, sem recoletar")

    def download(self, ref: DocRef, dest_dir: Path) -> Path:
        self.calls.append((ref.id, ref.original_pdf_url))
        if ref.id.endswith("/3"):
            raise RuntimeError("404")
        path = self.local_path(ref, dest_dir)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"%PDF")
        return path


def test_download_uses_db_skips_done_and_duplicates(tmp_path, monkeypatch):
    settings = Settings(pdf_dir=tmp_path / "pdf", sqlite_path=tmp_path / "db.sqlite")
    repo = DocumentRepo(settings.sqlite_path)
    for n in (1, 2, 3, 4):
        repo.upsert_document(f"ufpr_graduacao/1884/{n}", source="ufpr_graduacao",
                             title=f"T{n}", year=2020)
    repo.set_original_pdf_urls({"ufpr_graduacao/1884/2": "https://acervo/2.pdf"})
    repo._conn.execute("UPDATE documents SET duplicate_of='ufpr_graduacao/1884/1' "
                       "WHERE doc_id='ufpr_graduacao/1884/4'")
    repo._conn.commit()
    repo.close()
    (tmp_path / "pdf" / "graduacao").mkdir(parents=True)
    (tmp_path / "pdf" / "graduacao" / "1.pdf").write_bytes(b"%PDF")  # já baixado

    src = FakeSource()
    monkeypatch.setattr("tatool.runner.get_source", lambda name: src)
    from tatool.runner import run_download

    started, results = [], []
    ok, failed = run_download(
        "ufpr_graduacao", settings, workers=2,
        on_start=lambda total, have: started.append((total, have)),
        on_result=lambda ref, path, err: results.append((ref.id, err is None)),
    )
    assert started == [(2, 1)] and (ok, failed) == (1, 1)
    assert sorted(src.calls) == [("ufpr_graduacao/1884/2", "https://acervo/2.pdf"),
                                 ("ufpr_graduacao/1884/3", None)]
    assert sorted(results) == [("ufpr_graduacao/1884/2", True), ("ufpr_graduacao/1884/3", False)]
