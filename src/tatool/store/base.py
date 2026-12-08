from typing import Protocol

from tatool.models import Chunk


class VectorStore(Protocol):
    def ensure_collection(self, dim: int, model_name: str) -> None: ...

    def upsert_chunks(self, chunks: list[Chunk], vectors: list[list[float]], meta: dict) -> None:
        """meta: title, year, source (do documento). Ids determinísticos."""

    def search(
        self,
        vector: list[float],
        limit: int,
        year: int | None = None,
        source: str | None = None,
        doc_ids: list[str] | None = None,
    ) -> list[dict]:
        """Retorna payloads + 'score' dos chunks mais próximos (opcionalmente só de doc_ids)."""

    def delete_document(self, doc_id: str) -> None: ...
