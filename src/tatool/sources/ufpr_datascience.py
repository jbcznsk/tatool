"""Fonte UFPR Data Science & Big Data (DSpace): metadados via OAI-PMH, PDF via página do item.

Coleção https://www.acervodigital.ufpr.br/xmlui/handle/1884/70843 (set OAI `col_1884_70843`).
O certificado do acervo está expirado/inválido; por isso a verificação TLS é desligada por
padrão nesta fonte (`verify_tls=False`). Só use essa exceção para este host.
"""

import logging
import re
import time
import xml.etree.ElementTree as ET
from collections.abc import Iterable
from html import unescape
from pathlib import Path
from urllib.parse import urljoin

import httpx

from tatool.models import DocRef
from tatool.sources.ufpr_bcc import _is_pdf

log = logging.getLogger(__name__)

OAI_URL = "https://www.acervodigital.ufpr.br/oai/request"
ITEM_URL = "https://acervodigital.ufpr.br/handle/1884/{n}"
_NS = {
    "o": "http://www.openarchives.org/OAI/2.0/",
    "dc": "http://purl.org/dc/elements/1.1/",
}
_PDF_META_RE = re.compile(r'<meta\s+name="citation_pdf_url"\s+content="([^"]+)"', re.IGNORECASE)
_BITSTREAM_RE = re.compile(r'href="(/xmlui/bitstream/handle/[^"]+\.pdf[^"]*)"', re.IGNORECASE)
_ABSTRACT_RE = re.compile(r"^\s*(resumo|abstract)\s*[:\-–]\s*", re.IGNORECASE)


def _texts(rec: ET.Element, tag: str) -> list[str]:
    return [e.text.strip() for e in rec.iterfind(f".//dc:{tag}", _NS) if e.text and e.text.strip()]


class UfprDataScienceSource:
    name = "ufpr_datascience"
    local_dir = "datascience"

    def __init__(
        self,
        set_spec: str = "col_1884_70843",
        client: httpx.Client | None = None,
        verify_tls: bool = False,
        retries: int = 3,
        delay: float = 0.5,
        backoff: float = 1.0,
    ):
        self.set_spec = set_spec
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
        client = self._http()
        try:
            params: dict = {"verb": "ListRecords", "metadataPrefix": "oai_dc", "set": self.set_spec}
            while True:
                root = ET.fromstring(self._get(client, OAI_URL, params=params).content)
                for rec in root.iterfind(".//o:record", _NS):
                    ref = self._parse_record(rec)
                    if ref:
                        yield ref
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
        titles = _texts(rec, "title")
        if not m or not titles:  # registros deletados não têm metadata
            return None
        n = m.group(1)
        abstract = None
        for d in _texts(rec, "description"):
            if _ABSTRACT_RE.match(d) and d.lower().lstrip().startswith("resumo"):
                abstract = _ABSTRACT_RE.sub("", d, count=1).strip()
                break
        year = None
        for d in _texts(rec, "date"):
            if re.fullmatch(r"\d{4}", d):
                year = int(d)
        return DocRef(
            id=f"{self.name}/1884/{n}",
            source=self.name,
            title=titles[0],
            year=year,
            url=ITEM_URL.format(n=n),
            filename=f"{n}.pdf",
            abstract=abstract,
            keywords=tuple(_texts(rec, "subject")),
            authors=tuple(_texts(rec, "creator")),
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
