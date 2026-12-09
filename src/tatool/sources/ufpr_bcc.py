"""Fonte UFPR BCC: lista em arquivo texto, PDFs em https://www.inf.ufpr.br/bcc/tcc/."""

import logging
import re
import time
from collections.abc import Iterable
from pathlib import Path
from urllib.parse import quote

import httpx

from tatool.config import get_settings
from tatool.models import DocRef

log = logging.getLogger(__name__)

BASE_URL = "https://www.inf.ufpr.br/bcc/tcc/"
_YEAR_RE = re.compile(r"^(\d{4})\s+(.*)$")


def _is_pdf(path: Path) -> bool:
    try:
        with path.open("rb") as f:
            return f.read(4) == b"%PDF"
    except OSError:
        return False


class UfprBccSource:
    name = "ufpr_bcc"
    local_dir = "bcc"  # pasta dentro de pdf_dir

    def __init__(
        self,
        list_file: Path | None = None,
        client: httpx.Client | None = None,
        retries: int = 3,
        delay: float = 0.5,
        backoff: float = 1.0,
    ):
        self.list_file = Path(list_file) if list_file else get_settings().source_list_file
        self._client = client
        self.retries = retries
        self.delay = delay
        self.backoff = backoff

    def list_documents(self) -> Iterable[DocRef]:
        for raw in self.list_file.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line:
                continue
            filename = line.split("/", 1)[-1]
            stem = filename[:-4] if filename.lower().endswith(".pdf") else filename
            m = _YEAR_RE.match(stem)
            year, title = (int(m.group(1)), m.group(2).strip()) if m else (None, stem)
            yield DocRef(
                id=f"{self.name}/{stem}",
                source=self.name,
                title=title,
                year=year,
                url=BASE_URL + quote(line),
                filename=filename,
                original_url=BASE_URL,  # a lista de TCCs do BCC
                original_pdf_url=BASE_URL + quote(line),
            )

    def local_path(self, ref: DocRef, dest_dir: Path) -> Path:
        return Path(dest_dir) / self.local_dir / ref.filename

    def download(self, ref: DocRef, dest_dir: Path) -> Path:
        target = self.local_path(ref, dest_dir)
        if target.exists() and _is_pdf(target):
            return target
        target.parent.mkdir(parents=True, exist_ok=True)
        client = self._client or httpx.Client(timeout=60, follow_redirects=True)
        last: Exception | None = None
        try:
            for attempt in range(self.retries):
                if attempt:
                    time.sleep(self.backoff * 2 ** (attempt - 1))
                try:
                    resp = client.get(ref.url)
                    resp.raise_for_status()
                    if not resp.content.startswith(b"%PDF"):
                        raise ValueError(f"conteúdo não é PDF: {ref.url}")
                    tmp = target.with_suffix(".part")
                    tmp.write_bytes(resp.content)
                    tmp.replace(target)
                    time.sleep(self.delay)
                    return target
                except (httpx.HTTPError, ValueError) as e:
                    last = e
                    log.warning("falha ao baixar %s (tentativa %d): %s", ref.url, attempt + 1, e)
        finally:
            if self._client is None:
                client.close()
        raise RuntimeError(f"download falhou: {ref.url}") from last
