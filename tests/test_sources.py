import httpx
import pytest

from tatool.sources.registry import get_source, list_sources
from tatool.sources.ufpr_bcc import UfprBccSource


def make_source(tmp_path, handler, lines="2025/2025 Título Um.pdf\n2024/2024 Outro.pdf\n"):
    lst = tmp_path / "lista.txt"
    lst.write_text(lines, encoding="utf-8")
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return UfprBccSource(list_file=lst, client=client, delay=0, backoff=0)


def test_list_documents_parses(tmp_path):
    src = make_source(tmp_path, lambda r: httpx.Response(404))
    refs = list(src.list_documents())
    assert len(refs) == 2
    r = refs[0]
    assert r.id == "ufpr_bcc/2025 Título Um"
    assert (r.year, r.title, r.filename) == (2025, "Título Um", "2025 Título Um.pdf")
    assert r.url == "https://www.inf.ufpr.br/bcc/tcc/2025/2025%20T%C3%ADtulo%20Um.pdf"


def test_real_list_file():
    refs = list(UfprBccSource().list_documents())
    assert 300 <= len(refs) <= 310
    assert len({r.id for r in refs}) == len(refs)


def test_download_idempotent(tmp_path):
    calls = []

    def handler(req):
        calls.append(str(req.url))
        return httpx.Response(200, content=b"%PDF-1.4 x")

    src = make_source(tmp_path, handler)
    ref = next(iter(src.list_documents()))
    p = src.download(ref, tmp_path / "pdfs")
    assert p == tmp_path / "pdfs" / "bcc" / "2025 Título Um.pdf"
    assert p.read_bytes().startswith(b"%PDF")
    src.download(ref, tmp_path / "pdfs")
    assert len(calls) == 1


def test_existing_file_not_redownloaded(tmp_path):
    src = make_source(tmp_path, lambda r: pytest.fail("não deveria baixar"))
    ref = next(iter(src.list_documents()))
    d = tmp_path / "pdfs" / "bcc"
    d.mkdir(parents=True)
    (d / ref.filename).write_bytes(b"%PDF-existing")
    assert src.download(ref, tmp_path / "pdfs") == d / ref.filename


def test_retry_then_success(tmp_path):
    n = {"c": 0}

    def handler(req):
        n["c"] += 1
        return httpx.Response(500) if n["c"] < 3 else httpx.Response(200, content=b"%PDF-ok")

    src = make_source(tmp_path, handler)
    ref = next(iter(src.list_documents()))
    assert src.download(ref, tmp_path).exists()
    assert n["c"] == 3


def test_non_pdf_fails(tmp_path):
    src = make_source(tmp_path, lambda r: httpx.Response(200, content=b"<html>"))
    ref = next(iter(src.list_documents()))
    with pytest.raises(RuntimeError):
        src.download(ref, tmp_path)
    assert not (tmp_path / "bcc" / ref.filename).exists()


def test_registry():
    assert "ufpr_bcc" in list_sources()
    assert get_source("ufpr_bcc").name == "ufpr_bcc"
    with pytest.raises(KeyError):
        get_source("nope")
