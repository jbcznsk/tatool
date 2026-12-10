from typing import Protocol

from tatool.models import Chunk


class VectorStore(Protocol):
    def ensure_collection(self, dim: int, model_name: str) -> None: ...

    def upsert_chunks(self, chunks: list[Chunk], vectors: list[list[float]], meta: dict) -> None:
        """meta: title, year, source (do documento). Ids determinísticos."""

    hybrid: bool  # tem a parte por termos (vetor esparso)?

    def search(
        self,
        vector: list[float] | None,
        limit: int,
        year: int | None = None,
        source: str | None = None,
        doc_ids: list[str] | None = None,
        text: str | None = None,
    ) -> list[dict]:
        """Payloads + 'score' dos chunks mais relevantes (opcionalmente só de doc_ids).
        `vector` e `text`: híbrida; só um deles: semântica ou por termos."""

    def delete_document(self, doc_id: str) -> None: ...
