import httpx

from tatool.sources.registry import get_source, list_sources
from tatool.sources.ufpr_dspace import (
    UfprDataScienceSource,
    UfprGraduacaoSource,
    course_name,
    person_name,
)


def _f(el, text, q=None):
    qual = f' qualifier="{q}"' if q else ""
    return f'<dim:field mdschema="dc" element="{el}"{qual}>{text}</dim:field>'


def _rec(n, mime="application/pdf"):
    fields = [
        _f("title", f"Título {n}"),
        _f("creator", "Silva, Ana"),
        _f("contributor", "Alves, Marco Antonio Zanata, 1984-", "advisor"),
        _f("contributor", "Souza, Bia", "advisor-co"),
        _f("contributor", "Universidade Federal do Paraná. Setor de Ciências Exatas. "
           "Curso de Especialização em Data Science e Big Data", "other"),
        _f("subject", "Dados"),
        _f("description", "Orientador: X"),
        _f("description", f"Resumo: Texto do resumo {n}.", "abstract"),
        _f("description", "Abstract: English text.", "abstract"),
        _f("date", "2025-10-21T19:41:42Z", "accessioned"),
        _f("date", "2025", "issued"),
        _f("format", mime, "mimetype"),
        _f("type", "TCC Especialização Digital"),
    ]
    return (f"<record><header><identifier>oai:acervodigital.ufpr.br:1884/{n}</identifier></header>"
            '<metadata><dim:dim xmlns:dim="http://www.dspace.org/xmlns/dspace/dim">'
            + "".join(fields) + "</dim:dim></metadata></record>")


def _page(n):
    recs = _rec(n) + (_rec(99, mime="video/mp4") if n == 1 else "")
    return ("<?xml version='1.0'?><OAI-PMH xmlns='http://www.openarchives.org/OAI/2.0/'><ListRecords>"
            + recs + ("<resumptionToken>tok</resumptionToken>" if n == 1 else "")
            + "</ListRecords></OAI-PMH>")


def handler(req):
    u = str(req.url)
    if "oai/request" in u:
        assert "metadataPrefix=dim" in u or "resumptionToken" in u
        return httpx.Response(200, content=_page(2 if "resumptionToken" in u else 1).encode())
    if "/handle/1884/" in u and "bitstream" not in u:
        return httpx.Response(
            200, text='<a href="/xmlui/bitstream/handle/1884/1/a%20b.pdf?sequence=1&amp;isAllowed=y">pdf</a>'
        )
    return httpx.Response(200, content=b"%PDF-1.4 ok")


def make():
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return UfprDataScienceSource(client=client, delay=0, backoff=0)


def test_list_paginates_and_parses():
    refs = list(make().list_documents())
    # o item 99 só tem vídeo e é ignorado
    assert [r.id for r in refs] == ["ufpr_datascience/1884/1", "ufpr_datascience/1884/2"]
    r = refs[0]
    assert (r.year, r.abstract, r.keywords) == (2025, "Texto do resumo 1.", ("Dados",))
    assert r.authors == ("Ana Silva",)
    assert r.advisors == ("Marco Antonio Zanata Alves",) and r.coadvisors == ("Bia Souza",)
    assert r.course == "Data Science e Big Data" and r.kind == "TCC Especialização Digital"


def test_download_resolves_pdf_and_is_idempotent(tmp_path):
    src = make()
    ref = next(iter(src.list_documents()))
    p = src.download(ref, tmp_path)
    assert p == tmp_path / "datascience" / "1.pdf" and p.read_bytes().startswith(b"%PDF")
    assert src.download(ref, tmp_path) == p


def test_person_and_course_names():
    assert person_name("Alves, Marco Antonio Zanata, 1984-") == "Marco Antonio Zanata Alves"
    assert person_name("Costa, Júlia Bettuz Barboza da, 1996-2020") == "Júlia Bettuz Barboza da Costa"
    assert person_name("Fulano") == "Fulano"
    other = "Universidade Federal do Paraná. Setor de Ciências Jurídicas. Curso de Graduação em Direito"
    assert course_name(["sem curso", other]) == "Direito"
    assert course_name(["Curso de Tecnologia em Comunicação Institucional."]) == "Comunicação Institucional"
    assert course_name(["nada"]) is None


def test_impossible_year_is_dropped():
    import xml.etree.ElementTree as ET

    page = ("<OAI-PMH xmlns='http://www.openarchives.org/OAI/2.0/'>"
            + _rec(5).replace(">2025<", ">2052<") + "</OAI-PMH>")
    ref = make()._parse_record(ET.fromstring(page)[0])
    assert ref is not None and ref.year is None


def test_registered():
    assert {"ufpr_datascience", "ufpr_graduacao"} <= set(list_sources())
    assert get_source("ufpr_datascience").local_dir == "datascience"
    g = get_source("ufpr_graduacao")
    assert isinstance(g, UfprGraduacaoSource) and g.set_spec == "com_1884_30071"


def test_course_name_cleanup():
    assert course_name(["Curso de Graduação em Tecnologia em Análise e Desenvolvimento de Sistemas"]) == (
        "Análise e Desenvolvimento de Sistemas"
    )
    assert course_name(["Curso de Ciências Biológicas)"]) == "Ciências Biológicas"
    assert course_name(["Curso de Graduação em", "Curso de Direito"]) == "Direito"
    assert course_name(["Monografia (graduação) - Universidade Federal do Paraná, Curso (graduação)"]) is None


ORE = (
    "<?xml version='1.0'?><OAI-PMH xmlns='http://www.openarchives.org/OAI/2.0/'><ListRecords>"
    "<record><header><identifier>oai:acervodigital.ufpr.br:1884/7</identifier></header><metadata>"
    "<atom:entry xmlns:atom='http://www.w3.org/2005/Atom'>"
    "<atom:link rel='http://www.openarchives.org/ore/terms/aggregates' type='application/pdf'"
    " href='https://acervodigital.ufpr.br/bitstream/1884/7/2/anexo.pdf'/>"
    "<atom:link rel='http://www.openarchives.org/ore/terms/aggregates' type='application/pdf'"
    " href='https://acervodigital.ufpr.br/bitstream/1884/7/1/R_G_FULANO%20DE%20TAL.pdf'/>"
    "<atom:link rel='http://www.openarchives.org/ore/terms/aggregates' type='image/png'"
    " href='https://acervodigital.ufpr.br/bitstream/1884/7/3/capa.png'/>"
    "</atom:entry></metadata></record>"
    "<record><header><identifier>oai:acervodigital.ufpr.br:1884/8</identifier></header>"
    "<metadata/></record></ListRecords></OAI-PMH>"
)


def test_pdf_links_from_ore_use_the_working_url_form():
    def ore(req):
        assert "metadataPrefix=ore" in str(req.url)
        return httpx.Response(200, content=ORE.encode())

    src = UfprGraduacaoSource(client=httpx.Client(transport=httpx.MockTransport(ore)), delay=0)
    assert src.pdf_links() == {
        "ufpr_graduacao/1884/7": "https://acervodigital.ufpr.br/xmlui/bitstream/handle/1884/7/"
        "R_G_FULANO%20DE%20TAL.pdf?sequence=1"
    }


def test_original_page_and_known_pdf_link(tmp_path):
    from dataclasses import replace

    src = make()
    ref = next(iter(src.list_documents()))
    assert ref.original_url == "https://acervodigital.ufpr.br/handle/1884/1"
    seen = []

    def direct(req):
        seen.append(str(req.url))
        return httpx.Response(200, content=b"%PDF-1.4 direto")

    src = UfprDataScienceSource(client=httpx.Client(transport=httpx.MockTransport(direct)), delay=0)
    path = src.download(replace(ref, original_pdf_url="https://x/direto.pdf"), tmp_path)
    assert path.read_bytes() == b"%PDF-1.4 direto" and seen == ["https://x/direto.pdf"]


def test_broken_direct_link_falls_back_to_item_page(tmp_path):
    from dataclasses import replace

    def h(req):
        if "quebrado" in str(req.url):
            return httpx.Response(404, text="não achou")
        return handler(req)

    src = UfprDataScienceSource(client=httpx.Client(transport=httpx.MockTransport(h)),
                                delay=0, backoff=0, retries=1)
    ref = replace(next(iter(make().list_documents())), original_pdf_url="https://x/quebrado.pdf")
    assert src.download(ref, tmp_path).read_bytes() == b"%PDF-1.4 ok"
