import pytest

from tatool.metadata.repo import DocumentRepo


@pytest.fixture
def repo(tmp_path):
    return DocumentRepo(tmp_path / "sub" / "t.db")


def test_upsert_get_update(repo):
    repo.upsert_document("a", source="s1", title="T", year=2020, keywords=["x", "y"])
    d = repo.get("a")
    assert d["status"] == "pending" and d["keywords"] == ["x", "y"] and d["created_at"]
    repo.upsert_document("a", n_pages=5)
    d = repo.get("a")
    assert d["n_pages"] == 5 and d["title"] == "T"
    assert repo.get("zz") is None
    with pytest.raises(ValueError):
        repo.upsert_document("new", title="sem source")


def test_needs_ingest(repo):
    assert repo.needs_ingest("a", "h1")
    repo.upsert_document("a", source="s", pdf_sha256="h1")
    assert repo.needs_ingest("a", "h1")  # pending
    repo.set_status("a", "ingested")
    assert not repo.needs_ingest("a", "h1")
    assert repo.needs_ingest("a", "h2")
    repo.set_status("a", "failed", "boom")
    assert repo.get("a")["error"] == "boom" and repo.needs_ingest("a", "h1")
    with pytest.raises(ValueError):
        repo.set_status("a", "bogus")


def test_list_stats(repo):
    for i, (s, y, st) in enumerate(
        [("s1", 2019, "ingested"), ("s1", 2020, "pending"), ("s2", 2020, "ingested")]
    ):
        repo.upsert_document(f"d{i}", source=s, year=y, status=st)
    assert len(repo.list()) == 3
    assert len(repo.list({"source": "s1"})) == 2
    assert len(repo.list({"year": 2020, "status": "ingested"})) == 1
    assert len(repo.list(limit=1, offset=1)) == 1
    st = repo.stats()
    assert st["total"] == 3 and st["by_status"] == {"ingested": 2, "pending": 1}
    assert st["by_source"] == {"s1": 2, "s2": 1} and st["by_year"] == {2019: 1, 2020: 2}
    assert repo.list_sources_and_years() == {"sources": ["s1", "s2"], "years": [2020, 2019]}


def test_random_only_ingested(repo):
    for i in range(5):
        repo.upsert_document(f"s/{i}", source="s", title=f"T{i}", status="ingested")
    repo.upsert_document("s/x", source="s", title="Falhou", status="failed")
    got = repo.random(3)
    assert len(got) == 3 and all(d["status"] == "ingested" for d in got)
    assert {d["doc_id"] for d in repo.random(10)} == {f"s/{i}" for i in range(5)}
