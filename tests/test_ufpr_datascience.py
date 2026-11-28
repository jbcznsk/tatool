import httpx

from tatool.sources.registry import get_source, list_sources
from tatool.sources.ufpr_datascience import UfprDataScienceSource


def _rec(n, extra=""):
    return f"""<record><header><identifier>oai:acervodigital.ufpr.br:1884/{n}</identifier></header>
<metadata><oai_dc:dc xmlns:oai_dc="http://www.openarchives.org/OAI/2.0/oai_dc/"
 xmlns:dc="http://purl.org/dc/elements/1.1/">
<dc:title>Título {n}</dc:title><dc:creator>Silva, A.</dc:creator>
<dc:subject>Dados</dc:subject><dc:description>Orientador: X</dc:description>
<dc:description>Resumo: Texto do resumo {n}.</dc:description><dc:date>2025-10-21T19:41:42Z</dc:date>
<dc:date>2025</dc:date></oai_dc:dc></metadata></record>"""

def _page(n):
    return ("<?xml version='1.0'?><OAI-PMH xmlns='http://www.openarchives.org/OAI/2.0/'><ListRecords>"
            + _rec(n) + ("<resumptionToken>tok</resumptionToken>" if n == 1 else "")
            + "</ListRecords></OAI-PMH>")

def handler(req):
    u = str(req.url)
    if "oai/request" in u:
        return httpx.Response(200, content=_page(2 if "resumptionToken" in u else 1).encode())
    if "/handle/1884/" in u and "bitstream" not in u:
        return httpx.Response(200, text='<a href="/xmlui/bitstream/handle/1884/1/a%20b.pdf?sequence=1&amp;isAllowed=y">pdf</a>')
    return httpx.Response(200, content=b"%PDF-1.4 ok")

def make():
    return UfprDataScienceSource(client=httpx.Client(transport=httpx.MockTransport(handler)), delay=0, backoff=0)

def test_list_paginates_and_parses():
    refs = list(make().list_documents())
    assert [r.id for r in refs] == ["ufpr_datascience/1884/1", "ufpr_datascience/1884/2"]
    r = refs[0]
    assert (r.year, r.abstract, r.keywords, r.authors) == (2025, "Texto do resumo 1.", ("Dados",), ("Silva, A.",))

def test_download_resolves_pdf_and_is_idempotent(tmp_path):
    src = make(); ref = next(iter(src.list_documents()))
    p = src.download(ref, tmp_path)
    assert p == tmp_path / "datascience" / "1.pdf" and p.read_bytes().startswith(b"%PDF")
    assert src.download(ref, tmp_path) == p

def test_registered():
    assert "ufpr_datascience" in list_sources()
    assert get_source("ufpr_datascience").local_dir == "datascience"
