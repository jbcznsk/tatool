"""Fontes do Acervo Digital da UFPR (DSpace): metadados via OAI-PMH, PDF via página do item.

Os metadados vêm no formato `dim`, que separa autor, orientador, coorientador, curso e resumo em
campos próprios (o `oai_dc` mistura tudo em `contributor`/`description`). O link direto de cada
PDF vem do formato `ore` (pdf_links), sem abrir a página de cada item.

O certificado do acervo está expirado/inválido; por isso a verificação TLS é desligada por
padrão nestas fontes (`verify_tls=False`). Só use essa exceção para este host.
"""

import logging
import re
import time
import xml.etree.ElementTree as ET
from collections import defaultdict
from collections.abc import Iterable
from datetime import datetime
from html import unescape
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import httpx

from tatool.metadata.repo import name_key
from tatool.models import DocRef
from tatool.sources.ufpr_bcc import _is_pdf

log = logging.getLogger(__name__)

OAI_URL = "https://www.acervodigital.ufpr.br/oai/request"
ITEM_URL = "https://acervodigital.ufpr.br/handle/1884/{n}"
PDF_URL = "https://acervodigital.ufpr.br/xmlui/bitstream/handle/1884/{n}/{name}?sequence={seq}"
_NS = {
    "o": "http://www.openarchives.org/OAI/2.0/",
    "dim": "http://www.dspace.org/xmlns/dspace/dim",
    "atom": "http://www.w3.org/2005/Atom",
}
_AGGREGATES = "http://www.openarchives.org/ore/terms/aggregates"
# O `ore` aponta /bitstream/1884/N/SEQ/ARQUIVO, que dá 404 neste acervo; o que funciona é
# /xmlui/bitstream/handle/1884/N/ARQUIVO?sequence=SEQ.
_ORE_PDF_RE = re.compile(r"/bitstream/1884/(\d+)/(\d+)/([^/?#]+)$")


def pdf_url_from_ore(href: str) -> str | None:
    m = _ORE_PDF_RE.search(urlsplit(href).path)
    if not m:
        return None
    n, seq, name = m.groups()
    return PDF_URL.format(n=n, name=name, seq=seq)
_PDF_META_RE = re.compile(r'<meta\s+name="citation_pdf_url"\s+content="([^"]+)"', re.IGNORECASE)
_BITSTREAM_RE = re.compile(r'href="(/xmlui/bitstream/handle/[^"]+\.pdf[^"]*)"', re.IGNORECASE)
_ABSTRACT_RE = re.compile(r"^\s*(resumo|abstract)\s*[:\-–]\s*", re.IGNORECASE)
_LIFESPAN_RE = re.compile(r",?\s*\d{4}\s*-\s*(\d{4})?\s*$")
_COURSE_RE = re.compile(
    r"Curso\s+(?:Superior\s+)?(?:de\s+)?(?:(?:Gradua[çc][ãa]o|Especializa[çc][ãa]o|Bacharelado|"
    r"Licenciatura|Tecnologia)\s+(?:em|de)\s+)?([^.;,]+)",
    re.IGNORECASE,
)


def person_name(raw: str) -> str:
    """'Alves, Marco Antonio Zanata, 1984-' -> 'Marco Antonio Zanata Alves'."""
    s = _LIFESPAN_RE.sub("", " ".join(raw.split())).strip(" ,")
    if "," in s:
        last, first = (p.strip() for p in s.split(",", 1))
        s = f"{first} {last}".strip()
    return s


_COURSE_PREFIX_RE = re.compile(
    r"^(?:em\s+|gradua[çc][ãa]o\s+(?:em\s+)?|bacharelado\s+em\s+|tecnologia\s+(?:em|de)\s+)+",
    re.IGNORECASE,
)


def course_name(texts: Iterable[str]) -> str | None:
    for t in texts:
        m = _COURSE_RE.search(t)
        if not m:
            continue
        name = _COURSE_PREFIX_RE.sub("", " ".join(m.group(1).split())).strip(" )-")
        if len(name) >= 3 and not name.startswith("(") and "Universidade" not in name:
            return name[0].upper() + name[1:]
    return None


def _fields(rec: ET.Element) -> dict[str, list[str]]:
    out: dict[str, list[str]] = defaultdict(list)
    for f in rec.iterfind(".//dim:field", _NS):
        if f.text and f.text.strip():
            key = f"{f.get('element')}.{f.get('qualifier') or ''}".rstrip(".")
            out[key].append(f.text.strip())
    return out


def _unique(items: Iterable[str]) -> tuple[str, ...]:
    seen, out = set(), []
    for i in items:
        k = name_key(i)
        if k and k not in seen:
            seen.add(k)
            out.append(i)
    return tuple(out)


class UfprDspaceSource:
    """Uma comunidade ou coleção do acervo (set OAI `com_1884_N` ou `col_1884_N`)."""

    def __init__(
        self,
        name: str,
        set_spec: str,
        local_dir: str,
        client: httpx.Client | None = None,
        verify_tls: bool = False,
        retries: int = 3,
        delay: float = 0.5,
        backoff: float = 1.0,
    ):
        self.name = name
        self.set_spec = set_spec
        self.local_dir = local_dir
        self._client = client
        self.verify_tls = verify_tls
        self.retries = retries
        self.delay = delay
        self.backoff = backoff

    def _http(self) -> httpx.Client:
        return self._client or httpx.Client(
            timeout=60, follow_redirects=True, verify=self.verify_tls
        )

    def _get(self, client: httpx.Client, url: str, **kw) -> httpx.Response:
        last: Exception | None = None
        for attempt in range(self.retries):
            if attempt:
                time.sleep(self.backoff * 2 ** (attempt - 1))
            try:
                r = client.get(url, **kw)
                r.raise_for_status()
                return r
            except httpx.HTTPError as e:
                last = e
                log.warning("falha em %s (tentativa %d): %s", url, attempt + 1, e)
        raise RuntimeError(f"requisição falhou: {url}") from last

    def list_documents(self) -> Iterable[DocRef]:
        for rec in self._records("dim"):
            ref = self._parse_record(rec)
            if ref:
                yield ref

    def pdf_links(self) -> dict[str, str]:
        """doc_id -> link direto do PDF no acervo (o primeiro PDF do item)."""
        links: dict[str, str] = {}
        for rec in self._records("ore"):
            ident = rec.findtext(".//o:header/o:identifier", namespaces=_NS) or ""
            m = re.search(r"1884/(\d+)$", ident)
            if not m:
                continue
            pdfs = []
            for link in rec.iter(f"{{{_NS['atom']}}}link"):
                if link.get("rel") == _AGGREGATES and "pdf" in (link.get("type") or "").lower():
                    url = pdf_url_from_ore(link.get("href") or "")
                    if url:
                        pdfs.append((int(re.search(r"sequence=(\d+)", url).group(1)), url))
            if pdfs:
                links[f"{self.name}/1884/{m.group(1)}"] = min(pdfs)[1]
        return links

    def _records(self, prefix: str) -> Iterable[ET.Element]:
        client = self._http()
        try:
            params: dict = {"verb": "ListRecords", "metadataPrefix": prefix, "set": self.set_spec}
            while True:
                root = ET.fromstring(self._get(client, OAI_URL, params=params).content)
                yield from root.iterfind(".//o:record", _NS)
                tok = root.find(".//o:resumptionToken", _NS)
                if tok is None or not (tok.text or "").strip():
                    return
                params = {"verb": "ListRecords", "resumptionToken": tok.text.strip()}
                time.sleep(self.delay)
        finally:
            if self._client is None:
                client.close()

    def _parse_record(self, rec: ET.Element) -> DocRef | None:
        ident = rec.findtext(".//o:header/o:identifier", namespaces=_NS) or ""
        m = re.search(r"1884/(\d+)$", ident)
        f = _fields(rec)
        if not m or not f.get("title"):  # registros deletados não têm metadata
            return None
        mimes = " ".join(f.get("format.mimetype", []))
        if mimes and "pdf" not in mimes.lower():  # só vídeo/áudio etc.: nada para indexar
            return None
        n = m.group(1)
        abstract = None
        for d in f.get("description.abstract", []):
            if not d.lower().lstrip().startswith("abstract"):
                abstract = _ABSTRACT_RE.sub("", d, count=1).strip()
                break
        year = None
        for d in f.get("date.issued", []):
            # Ano impossível (ex.: 2052, erro de digitação no acervo) fica sem ano.
            if re.match(r"\d{4}", d) and int(d[:4]) <= datetime.now().year + 1:
                year = int(d[:4])
                break
        return DocRef(
            id=f"{self.name}/1884/{n}",
            source=self.name,
            title=" ".join(f["title"][0].split()),
            year=year,
            url=ITEM_URL.format(n=n),
            filename=f"{n}.pdf",
            original_url=ITEM_URL.format(n=n),
            abstract=abstract or None,
            keywords=tuple(f.get("subject", [])),
            authors=_unique(
                person_name(a) for a in f.get("contributor.author", []) + f.get("creator", [])
            ),
            advisors=_unique(person_name(a) for a in f.get("contributor.advisor", [])),
            coadvisors=_unique(
                person_name(a)
                for k in ("contributor.advisor-co", "contributor.advisorco")
                for a in f.get(k, [])
            ),
            course=course_name(f.get("contributor.other", []) + f.get("description", [])),
            kind=(f.get("type") or [None])[0],
        )

    def ref_from_row(self, row: dict) -> DocRef:
        """Monta o DocRef a partir do banco (depois de `tatool metadata`), sem recoletar o OAI."""
        n = row["doc_id"].rsplit("/", 1)[-1]
        return DocRef(
            id=row["doc_id"], source=self.name, title=row["title"] or "", year=row["year"],
            url=ITEM_URL.format(n=n), filename=f"{n}.pdf",
            abstract=row.get("abstract"), keywords=tuple(row.get("keywords") or ()),
            course=row.get("course"), kind=row.get("kind"),
            original_url=row.get("original_url"), original_pdf_url=row.get("original_pdf_url"),
        )

    def local_path(self, ref: DocRef, dest_dir: Path) -> Path:
        return Path(dest_dir) / self.local_dir / ref.filename

    def download(self, ref: DocRef, dest_dir: Path) -> Path:
        target = self.local_path(ref, dest_dir)
        if target.exists() and _is_pdf(target):
            return target
        target.parent.mkdir(parents=True, exist_ok=True)
        client = self._http()
        try:
            if ref.original_pdf_url:  # link já conhecido (pdf_links): baixa direto
                try:
                    resp = self._get(client, ref.original_pdf_url)
                except RuntimeError:  # alguns nomes de arquivo dão 404: tenta pela página
                    resp = None
                if resp is not None and resp.content.startswith(b"%PDF"):
                    tmp = target.with_suffix(".part")
                    tmp.write_bytes(resp.content)
                    tmp.replace(target)
                    time.sleep(self.delay)
                    return target
            page = self._get(client, ref.url).text
            # O link da página funciona; citation_pdf_url costuma dar 404 neste acervo.
            m = _BITSTREAM_RE.search(page)
            if m:
                pdf_url = urljoin(ref.url, unescape(m.group(1)))
            else:
                m = _PDF_META_RE.search(page)
                if not m:
                    raise RuntimeError(f"PDF não encontrado em {ref.url}")
                pdf_url = unescape(m.group(1))
            resp = self._get(client, pdf_url)
            if not resp.content.startswith(b"%PDF"):
                raise RuntimeError(f"conteúdo não é PDF: {ref.url}")
            tmp = target.with_suffix(".part")
            tmp.write_bytes(resp.content)
            tmp.replace(target)
            time.sleep(self.delay)
            return target
        finally:
            if self._client is None:
                client.close()


class UfprDataScienceSource(UfprDspaceSource):
    """Especialização em Data Science & Big Data (coleção col_1884_70843)."""

    name = "ufpr_datascience"

    def __init__(self, set_spec: str = "col_1884_70843", **kw):
        super().__init__("ufpr_datascience", set_spec, "datascience", **kw)


class UfprGraduacaoSource(UfprDspaceSource):
    """Todos os trabalhos de graduação da UFPR (comunidade com_1884_30071, ~18 mil itens)."""

    name = "ufpr_graduacao"

    def __init__(self, set_spec: str = "com_1884_30071", **kw):
        super().__init__("ufpr_graduacao", set_spec, "graduacao", **kw)
