import pytest

from tatool.metadata.dedupe import dedupe, find_duplicates, title_key
from tatool.metadata.repo import DocumentRepo


@pytest.fixture
def repo(tmp_path):
    return DocumentRepo(tmp_path / "t.db")


def doc(repo, doc_id, title, year, source="ufpr_graduacao", authors=(), **fields):
    repo.upsert_document(doc_id, source=source, title=title, year=year, **fields)
    if authors:
        repo.set_people(doc_id, authors=list(authors))


def test_title_key_ignores_accents_case_and_punctuation():
    assert title_key("Análise: Deep-Learning, ao Tetris!") == "analise deep learning ao tetris"


def test_same_title_and_author_in_the_acervo(repo):
    doc(repo, "g/2", "Turismo rural", 2005, authors=["Monalisa Couto"], course="Turismo")
    doc(repo, "g/1", "Turismo Rural", 2005, authors=["Monalisa Couto"])
    report = dedupe(repo)
    # fica o que tem curso; a outra vira duplicata e some das listagens
    assert report["duplicates"] == 1 and repo.get("g/1")["duplicate_of"] == "g/2"
    assert [d["doc_id"] for d in repo.find(year=2005)] == ["g/2"]
    assert repo.stats()["total"] == 1 and repo.stats()["duplicates"] == 1


def test_generic_titles_with_different_authors_are_not_duplicates(repo):
    doc(repo, "g/1", "Relatório de estágio supervisionado obrigatório", 2019, authors=["Ana"])
    doc(repo, "g/2", "Relatorio de estagio supervisionado obrigatorio", 2019, authors=["Bia"])
    assert find_duplicates(repo.dedupe_rows()) == {}


def test_bcc_list_matches_acervo_and_gains_its_metadata(repo):
    doc(repo, "ufpr_bcc/2025 Bot", "Bot Educacional Para Metodologias Ativas", 2025,
        source="ufpr_bcc", status="ingested")
    doc(repo, "g/9", "Bot educacional para metodologias ativas", 2025,
        authors=["Fulano de Tal"], course="Ciência da Computação", abstract="Resumo.")
    repo.set_people("g/9", advisors=["Beltrano"])
    report = dedupe(repo)
    # fica o já indexado (BCC) e ele herda autor, orientador, curso e resumo do acervo
    assert repo.get("g/9")["duplicate_of"] == "ufpr_bcc/2025 Bot"
    kept = repo.get("ufpr_bcc/2025 Bot")
    assert kept["authors"] == ["Fulano de Tal"] and kept["advisors"] == ["Beltrano"]
    assert kept["course"] == "Ciência da Computação" and kept["abstract"] == "Resumo."
    assert report["indexed_duplicates"] == []
    assert [p["name"] for p in repo.list_people("advisor")] == ["Beltrano"]


def test_without_authors_years_must_be_close_unless_title_is_long(repo):
    doc(repo, "b/1", "Curto demais", 2010, source="b")
    doc(repo, "g/1", "Curto demais", 2016)
    doc(repo, "b/2", "Um título bem longo com muitas palavras para não repetir", 2023, source="b")
    doc(repo, "g/2", "Um título bem longo com muitas palavras para não repetir", 2018)
    assert find_duplicates(repo.dedupe_rows()) == {"g/2": "b/2"}


def test_dedupe_is_recomputed_and_skips_ingest(repo, tmp_path):
    doc(repo, "g/1", "Mesmo", 2020, authors=["Ana"])
    doc(repo, "g/2", "Mesmo", 2020, authors=["Ana"])
    dedupe(repo)
    assert repo.duplicate_ids() == {"g/2"}
    repo.upsert_document("g/2", title="Outro título")  # corrigido no acervo
    dedupe(repo)
    assert repo.duplicate_ids() == set() and repo.get("g/2")["duplicate_of"] is None


def test_upsert_with_same_values_keeps_updated_at(repo):
    doc(repo, "a", "T", 2020, keywords=["x"])
    before = repo.get("a")["updated_at"]
    repo._conn.execute("UPDATE documents SET updated_at='2000-01-01' WHERE doc_id='a'")
    repo.upsert_document("a", source="ufpr_graduacao", title="T", year=2020, keywords=["x"])
    assert repo.get("a")["updated_at"] == "2000-01-01"
    repo.upsert_document("a", year=2021)
    assert repo.get("a")["updated_at"] >= before


def test_duplicate_links_lead_to_the_kept_document(repo, tmp_path):
    from fastapi.testclient import TestClient

    from tatool.api.app import create_app
    from tatool.config import Settings

    doc(repo, "g/1", "Mesmo", 2020, authors=["Ana"], course="Turismo")
    doc(repo, "g/2", "Mesmo", 2020, authors=["Ana"])
    dedupe(repo)
    c = TestClient(create_app(settings=Settings(pdf_dir=tmp_path), service=object(), repo=repo))
    r = c.get("/documento/g/2", follow_redirects=False)
    assert r.status_code == 301 and r.headers["location"] == "/documento/g/1"
    assert c.get("/api/documents/g/2").json()["doc_id"] == "g/1"
    assert [d["doc_id"] for d in c.get("/api/documents").json()["results"]] == ["g/1"]


def test_document_page_links_to_the_original(repo, tmp_path):
    from fastapi.testclient import TestClient

    from tatool.api.app import create_app
    from tatool.config import Settings

    doc(repo, "g/1", "Com link", 2020, original_url="https://acervo/handle/1884/1",
        original_pdf_url="https://acervo/x.pdf")
    assert repo.set_original_pdf_urls({"g/1": "https://acervo/y.pdf", "nao/existe": "z"}) == 1
    c = TestClient(create_app(settings=Settings(pdf_dir=tmp_path), service=object(), repo=repo))
    html = c.get("/documento/g/1").text
    assert "Link para a página original" in html and 'href="https://acervo/handle/1884/1"' in html
    assert 'href="https://acervo/y.pdf"' in html  # PDF ainda não baixado: abre na fonte
    api = c.get("/api/documents/g/1").json()
    assert api["original_url"] == "https://acervo/handle/1884/1"
    assert api["original_pdf_url"] == "https://acervo/y.pdf"
