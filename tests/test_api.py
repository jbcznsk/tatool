import pytest
from fastapi.testclient import TestClient

from tatool.api.app import create_app
from tatool.config import Settings
from tatool.search.service import SearchService
from tests.test_search import ROWS, FakeEmbedder, MemStore


class Repo:
    def __init__(self, docs):
        self.docs = docs

    def get(self, doc_id):
        return self.docs.get(doc_id)

    def stats(self):
        return {"documents": len(self.docs)}

    def find(self, advisor=None, author=None, year=None, source=None, course=None, limit=50, offset=0):
        out = []
        for d in self.docs.values():
            if advisor and not any(advisor.lower() in a.lower() for a in d.get("advisors", [])):
                continue
            if author and not any(author.lower() in a.lower() for a in d.get("authors", [])):
                continue
            if year and d.get("year") != year:
                continue
            out.append(d)
        return out[offset:offset + limit]

    def list_people(self, role="advisor", q=None, limit=20):
        names = sorted({a for d in self.docs.values() for a in d.get(role + "s", [])})
        return [{"name": n, "documents": 1} for n in names if not q or q.lower() in n.lower()][:limit]

    def random(self, limit=6):
        return [d for d in self.docs.values() if d.get("source")][:limit]

    def list_sources_and_years(self):
        return {"sources": ["s1", "s2"], "years": [2020, 2021]}


class Runner:
    def __init__(self):
        self.calls = []

    def download(self, source=None):
        self.calls.append(("download", source))
        return "baixou"

    def ingest(self):
        self.calls.append(("ingest",))
        return "indexou"


@pytest.fixture
def env(tmp_path):
    pdf_dir = tmp_path / "pdfs"
    (pdf_dir / "s1").mkdir(parents=True)
    (pdf_dir / "s1" / "a.pdf").write_bytes(b"%PDF-1.4 fake")
    (tmp_path / "secret.pdf").write_bytes(b"%PDF secret")
    docs = {
        "s1/a": {
            "doc_id": "s1/a",
            "source": "s1",
            "title": "Doc A",
            "year": 2020,
            "pdf_path": "s1/a.pdf",
            "abstract": "redes",
            "keywords": ["x", "y"],
            "status": "ingested",
            "authors": ["Ana Silva"],
            "advisors": ["Marco Zanata"],
            "course": "Informática",
        },
        "s1/b": {
            "doc_id": "s1/b",
            "source": "s1",
            "title": "Doc B sem PDF",
            "year": 2018,
            "status": "pending",
            "authors": ["Beto"],
            "advisors": ["Outra Pessoa"],
        },
        "s1/evil": {"doc_id": "s1/evil", "title": "Evil", "pdf_path": "../secret.pdf"},
    }
    rows = [{**r, "doc_id": "s1/a" if r["doc_id"] == "a" else r["doc_id"]} for r in ROWS]
    settings = Settings(pdf_dir=pdf_dir, admin_token="tok")
    runner = Runner()
    service = SearchService(FakeEmbedder(), MemStore(rows), Repo(docs))
    app = create_app(settings, service=service, repo=Repo(docs), admin_runner=runner)
    return TestClient(app), runner, settings


def test_health_and_search(env):
    c, _, _ = env
    assert c.get("/health").json() == {"status": "ok"}
    r = c.get("/api/search", params={"q": "redes", "year": 2020}).json()
    assert r["results"][0]["doc_id"] == "s1/a"
    assert c.get("/api/search").status_code == 422


def test_document_with_slash_and_pdf(env):
    c, _, _ = env
    d = c.get("/api/documents/s1/a").json()
    assert d["title"] == "Doc A" and d["pdf_url"] == "/api/documents/s1/a/pdf"
    r = c.get("/api/documents/s1/a/pdf")
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf"
    assert "inline" in r.headers["content-disposition"]
    assert c.get("/api/documents/nope").status_code == 404


def test_pdf_path_traversal_blocked(env):
    c, _, _ = env
    assert c.get("/api/documents/s1/evil/pdf").status_code == 404


def test_similar_sources_stats(env):
    c, _, _ = env
    assert isinstance(c.get("/api/documents/s1/a/similar").json(), list)
    assert c.get("/api/sources").json()["years"] == [2021, 2020]
    assert c.get("/api/stats").json() == {"documents": 3}


def test_admin_auth_and_jobs(env):
    c, runner, _ = env
    assert c.post("/api/admin/ingest").status_code == 401
    h = {"Authorization": "Bearer tok"}
    assert c.post("/api/admin/ingest", headers=h).status_code == 202
    assert c.post("/api/admin/download?source=s1", headers=h).status_code == 202
    assert runner.calls == [("ingest",), ("download", "s1")]
    jobs = c.get("/api/admin/jobs", headers=h).json()
    assert {j["status"] for j in jobs} == {"done"}
    assert c.get("/api/admin/jobs").status_code == 401


def test_admin_disabled_without_token(tmp_path):
    app = create_app(Settings(pdf_dir=tmp_path, admin_token=None), service=object(), repo=Repo({}))
    c = TestClient(app)
    assert c.post("/api/admin/ingest", headers={"Authorization": "Bearer x"}).status_code == 403


def test_stub_runner_not_implemented(tmp_path):
    app = create_app(Settings(pdf_dir=tmp_path, admin_token="t"), service=object(), repo=Repo({}))
    c = TestClient(app)
    h = {"Authorization": "Bearer t"}
    c.post("/api/admin/ingest", headers=h)
    job = c.get("/api/admin/jobs", headers=h).json()[0]
    assert job["status"] == "not_implemented"


def test_pages(env):
    c, runner, _ = env
    assert "Encontre TCCs" in c.get("/").text
    assert "T a" in c.get("/ui/results", params={"q": "redes", "year": ""}).text
    assert "Nenhum resultado" in c.get("/ui/results", params={"q": "zzz", "year": "1999"}).text
    doc = c.get("/documento/s1/a")
    assert doc.status_code == 200 and "Doc A" in doc.text and "<object" in doc.text
    assert c.get("/documento/nope").status_code == 404
    assert "Administração" in c.get("/admin").text
    bad = c.post("/admin/run/ingest", data={"token": "x"})
    assert "Token inválido" in bad.text and not runner.calls
    ok = c.post("/admin/run/ingest", data={"token": "tok"})
    assert "queued" in ok.text and runner.calls == [("ingest",)]
    assert c.get("/static/style.css").status_code == 200


def test_home_suggestions(env):
    c, _, _ = env
    home = c.get("/").text
    assert 'href="/documento/s1/a"' in home and "Evil" not in home
    more = c.get("/ui/sugestoes").text
    assert "Doc A" in more and "redes" in more


def test_people_and_structured_listing(env):
    c, _, _ = env
    d = c.get("/api/documents/s1/a").json()
    assert d["authors"] == ["Ana Silva"] and d["advisors"] == ["Marco Zanata"]
    assert d["course"] == "Informática"
    r = c.get("/api/documents", params={"advisor": "zanata"}).json()
    assert r["total"] == 1 and r["results"][0]["doc_id"] == "s1/a"
    assert c.get("/api/people", params={"q": "outra"}).json() == [{"name": "Outra Pessoa", "documents": 1}]
    assert c.get("/api/people", params={"role": "x"}).status_code == 422
    hits = c.get("/api/search", params={"q": "redes", "advisor": "zanata"}).json()["results"]
    assert hits and hits[0]["advisors"] == ["Marco Zanata"]
    assert c.get("/api/search", params={"q": "redes", "advisor": "ninguém"}).json()["total"] == 0


def test_advisor_pages(env):
    c, _, _ = env
    lst = c.get("/ui/results", params={"advisor": "outra"}).text
    assert "Doc B sem PDF" in lst and "ainda não indexado" in lst and "Doc A" not in lst
    assert "Nenhum TCC orientado" in c.get("/ui/results", params={"advisor": "zzz"}).text
    assert '<option value="Marco Zanata">' in c.get("/ui/orientadores", params={"advisor": "mar"}).text
    assert c.get("/ui/orientadores").text == ""
    doc = c.get("/documento/s1/a").text
    assert "Orientação" in doc and "/?advisor=Marco%20Zanata" in doc
    assert "ainda não foi baixado" in c.get("/documento/s1/b").text
    home = c.get("/", params={"advisor": "Marco Zanata"}).text
    assert 'value="Marco Zanata"' in home and 'hx-trigger="load"' in home


def test_search_service_failure_is_503(tmp_path):
    class Boom:
        def search(self, *a, **k):
            raise RuntimeError("down")

    app = create_app(Settings(pdf_dir=tmp_path), service=Boom(), repo=Repo({}))
    assert TestClient(app).get("/api/search", params={"q": "x"}).status_code == 503
    assert "Não foi possível" in TestClient(app).get("/ui/results", params={"q": "x"}).text


def test_integration_real_modules(tmp_path):
    """Integração opcional com os módulos reais (repo SQLite, Qdrant em memória, FakeEmbedder)."""
    pytest.importorskip("qdrant_client")
    from tatool.embeddings.fake import FakeEmbedder as RealFake
    from tatool.metadata.repo import DocumentRepo
    from tatool.models import Chunk
    from tatool.store.qdrant import QdrantStore

    settings = Settings(pdf_dir=tmp_path, qdrant_path=None, qdrant_url=None)
    emb, store = RealFake(), QdrantStore(settings)
    store.ensure_collection(emb.dim, emb.model_name)
    repo = DocumentRepo(":memory:")
    repo.upsert_document("s/1", source="s", title="Redes neurais", year=2020, abstract="redes")
    chunk = Chunk("s/1", 0, "redes neurais profundas", 3)
    store.upsert_chunks(
        [chunk],
        emb.embed_passages([chunk.text]),
        {"title": "Redes neurais", "year": 2020, "source": "s"},
    )
    c = TestClient(create_app(settings, service=SearchService(emb, store, repo), repo=repo))
    r = c.get("/api/search", params={"q": "redes neurais"}).json()
    assert r["results"][0]["doc_id"] == "s/1"
    assert r["results"][0]["snippets"][0]["page"] == 3
    assert c.get("/api/sources").json()["counts"] == {"s": 1}
    assert "Redes neurais" in c.get("/documento/s/1").text
    assert "total" in c.get("/admin").text


def test_api_docs_page(env):
    c, _, _ = env
    page = c.get("/api")
    assert page.status_code == 200
    html = page.text
    for text in ("Busca TCCs pelo assunto", "/api/search", "Documentos", "Administração",
                 "obrigatório", "Authorization: Bearer", 'href="/docs"', 'href="/api"'):
        assert text in html, text
    # exemplo clicável com a consulta codificada e um documento real nos exemplos por id
    assert "/api/search?q=detec%C3%A7%C3%A3o%20de%20fraude" in html
    assert "/api/documents/s1/" in html
    from html import unescape

    assert '--data-urlencode "q=detecção de fraude em transações"' in unescape(html)
    proxied = c.get("/api", headers={"x-forwarded-proto": "https", "host": "tatool.exemplo"}).text
    assert 'curl -G "https://tatool.exemplo/api/search"' in unescape(proxied)
    assert c.get("/openapi.json").json()["paths"]["/api/search"]["get"]["tags"] == ["Busca"]


def test_warm_up_loads_service_once(tmp_path):
    import threading

    from tatool.api.app import Deps

    calls = []

    class Emb:
        def embed_query(self, text):
            calls.append(text)
            return [0.0]

    class Svc:
        embedder = Emb()

    deps = Deps(Settings(pdf_dir=tmp_path), service=Svc())
    threads = [threading.Thread(target=deps.warm_up) for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert calls == ["aquecimento"] * 3 and isinstance(deps.service, Svc)


def test_warm_up_failure_is_logged_not_raised(tmp_path, caplog):
    from tatool.api.app import Deps

    class Broken:
        @property
        def embedder(self):
            raise RuntimeError("sem modelo")

    Deps(Settings(pdf_dir=tmp_path), service=Broken()).warm_up()
    assert "aquecimento da busca falhou" in caplog.text


def test_search_mode_param(env):
    c, _, _ = env
    assert c.get("/api/search", params={"q": "redes", "mode": "palavras"}).status_code == 200
    assert c.get("/api/search", params={"q": "redes", "mode": "outro"}).status_code == 422
    assert 'name="mode"' in c.get("/").text
    # modo desconhecido na página vira o padrão em vez de erro
    assert "T a" in c.get("/ui/results", params={"q": "redes", "mode": "x"}).text


def test_author_filter(env):
    c, _, _ = env
    lst = c.get("/ui/results", params={"author": "beto"}).text
    assert "Doc B sem PDF" in lst and "Doc A" not in lst and "escrito por “beto”" in lst
    both = c.get("/ui/results", params={"author": "ana", "advisor": "zanata"}).text
    assert "Doc A" in both and "orientado por “zanata” e escrito por “ana”" in both
    assert "Nenhum TCC escrito por “zzz”" in c.get("/ui/results", params={"author": "zzz"}).text
    assert '<option value="Ana Silva">' in c.get("/ui/autores", params={"author": "an"}).text
    hits = c.get("/api/search", params={"q": "redes", "author": "ana"}).json()["results"]
    assert hits and hits[0]["authors"] == ["Ana Silva"]
    assert c.get("/api/search", params={"q": "redes", "author": "beto"}).json()["total"] == 0
    doc = c.get("/documento/s1/a").text
    assert "/?author=Ana%20Silva" in doc
    home = c.get("/", params={"author": "Ana Silva"}).text
    assert 'name="author"' in home and 'value="Ana Silva"' in home and 'hx-trigger="load"' in home
