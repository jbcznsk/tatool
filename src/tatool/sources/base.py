from collections.abc import Iterable
from pathlib import Path
from typing import Protocol

from tatool.models import DocRef


class Source(Protocol):
    name: str

    def list_documents(self) -> Iterable[DocRef]: ...

    def download(self, ref: DocRef, dest_dir: Path) -> Path:
        """Baixa o PDF (idempotente) e retorna o caminho local."""
