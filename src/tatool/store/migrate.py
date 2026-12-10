"""Migração para a busca híbrida: copia uma coleção antiga (só vetor semântico) para uma nova
com o vetor esparso de termos, calculado do texto já guardado em cada trecho. Não recalcula
embeddings nem relê PDFs."""

from collections.abc import Callable
from types import SimpleNamespace

from qdrant_client import QdrantClient, models

from tatool.store.qdrant import _META_ID, SPARSE, QdrantStore, sparse_for

BATCH = 512


def make_hybrid(
    src: QdrantClient,
    dst: QdrantClient,
    collection: str,
    on_batch: Callable[[int], None] | None = None,
) -> int:
    """Copia `collection` de `src` para `dst` (que não deve tê-la) com o vetor esparso.
    Devolve quantos trechos foram copiados; `on_batch(n)` a cada lote."""
    meta = src.retrieve(collection, ids=[_META_ID], with_payload=True)
    if not meta:
        raise RuntimeError(f"Coleção '{collection}' sem o ponto de metadados.")
    QdrantStore(SimpleNamespace(qdrant_collection=collection), client=dst, on_disk=False
                ).ensure_collection(meta[0].payload["dim"], meta[0].payload["model_name"])
    copied, offset = 0, None
    while True:
        points, offset = src.scroll(
            collection, limit=BATCH, offset=offset, with_payload=True, with_vectors=True
        )
        batch = []
        for p in points:
            if str(p.id) == _META_ID:
                continue
            payload = p.payload or {}
            dense = p.vector.get("") if isinstance(p.vector, dict) else p.vector
            sparse = sparse_for(payload.get("text") or "", payload.get("title"),
                                payload.get("idx", 1))
            batch.append(models.PointStruct(
                id=p.id, vector={"": dense, SPARSE: sparse}, payload=payload
            ))
        if batch:
            dst.upsert(collection, points=batch, wait=True)
            copied += len(batch)
            if on_batch:
                on_batch(len(batch))
        if offset is None:
            return copied
