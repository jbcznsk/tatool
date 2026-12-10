"""Envia o índice local (Qdrant embutido, onde a ingestão roda) para o Qdrant servidor da VPS.

O servidor é sempre híbrido (vetor semântico + vetor de termos); quando o índice local não tem
o vetor de termos, ele é calculado aqui, do texto de cada trecho.

Incremental: só reenvia os TCCs indexados ou alterados desde o último envio (pelo updated_at
do SQLite) e apaga do servidor os que saíram (duplicatas, removidos). O site continua no ar:
cada TCC é trocado por inteiro (apaga os trechos antigos e grava os novos).
"""

import time
from collections.abc import Callable
from datetime import UTC, datetime
from types import SimpleNamespace

from qdrant_client import QdrantClient, models

from tatool.store.qdrant import _META_ID, SPARSE, QdrantStore, has_sparse, sparse_for

BATCH = 256
RETRIES = 5


def _upsert(remote: QdrantClient, collection: str, batch: list, say: Callable[[str], None]) -> None:
    """Um lote; se a conexão cair (túnel SSH, rede), tenta de novo com espera crescente."""
    for attempt in range(RETRIES):
        try:
            remote.upsert(collection, points=batch, wait=True)
            return
        except Exception as e:  # erros de rede vêm com vários tipos
            if attempt == RETRIES - 1:
                raise
            say(f"falha ao enviar lote ({e}); tentando de novo em {2 ** attempt}s")
            time.sleep(2 ** attempt)


def _remote_doc_ids(client: QdrantClient, collection: str, expected: int) -> set[str]:
    res = client.facet(collection, key="doc_id", limit=max(expected, 1) * 2 + 1000, exact=True)
    return {str(h.value) for h in res.hits}


def _vectors(p) -> dict:
    """Vetores do ponto para o servidor (sempre híbrido). Se o índice local não tem o vetor de
    termos (índice antigo, sem `tatool hybrid-index`), calcula aqui, do texto do trecho."""
    if isinstance(p.vector, dict) and SPARSE in p.vector:
        return p.vector
    dense = p.vector.get("") if isinstance(p.vector, dict) else p.vector
    payload = p.payload or {}
    return {"": dense, SPARSE: sparse_for(payload.get("text") or "", payload.get("title"),
                                           payload.get("idx", 1))}


def push_index(
    local: QdrantClient,
    remote: QdrantClient,
    collection: str,
    versions: dict[str, str],
    progress: Callable[[str], None] | None = None,
    full: bool = False,
) -> dict[str, int]:
    """`versions`: doc_id -> updated_at de tudo o que deve estar no servidor
    (DocumentRepo.ingested_versions()). `full=True` reenvia tudo."""
    say = progress or (lambda _msg: None)
    started = datetime.now(UTC).isoformat(timespec="seconds")

    meta = local.retrieve(collection, ids=[_META_ID], with_payload=True)
    if not meta:
        raise RuntimeError(f"Índice local sem a coleção '{collection}'. Rode `tatool ingest`.")
    model_name, dim = meta[0].payload["model_name"], meta[0].payload["dim"]
    if remote.collection_exists(collection) and not has_sparse(remote, collection):
        # O Qdrant não acrescenta vetores a uma coleção existente: recria e envia tudo.
        say("O servidor tem a coleção antiga (sem a busca por termos): recriando e enviando tudo")
        remote.delete_collection(collection)
    QdrantStore(SimpleNamespace(qdrant_collection=collection), client=remote, on_disk=True
                ).ensure_collection(dim, model_name)

    remote_meta = remote.retrieve(collection, ids=[_META_ID], with_payload=True)
    last = None if full else (remote_meta[0].payload or {}).get("pushed_at")
    on_server = _remote_doc_ids(remote, collection, len(versions))
    to_send = {
        d for d, ts in versions.items() if d not in on_server or last is None or ts >= last
    }
    to_drop = on_server - set(versions)
    say(f"{len(versions)} TCCs no índice local, {len(on_server)} no servidor: "
        f"{len(to_send)} para enviar, {len(to_drop)} para apagar")

    stale = sorted((to_send & on_server) | to_drop)
    for i in range(0, len(stale), 500):
        remote.delete(
            collection,
            points_selector=models.FilterSelector(filter=models.Filter(must=[
                models.FieldCondition(
                    key="doc_id", match=models.MatchAny(any=stale[i:i + 500])
                )
            ])),
            wait=True,
        )

    sent = 0
    if to_send:
        offset, batch = None, []
        while True:
            points, offset = local.scroll(
                collection, limit=1024, offset=offset, with_payload=True, with_vectors=True
            )
            for p in points:
                payload = p.payload or {}
                if payload.get("doc_id") in to_send:
                    batch.append(models.PointStruct(id=p.id, vector=_vectors(p), payload=payload))
                if len(batch) >= BATCH:
                    _upsert(remote, collection, batch, say)
                    sent += len(batch)
                    batch = []
                    if sent % (BATCH * 40) == 0:
                        say(f"{sent} trechos enviados...")
            if offset is None:
                break
        if batch:
            _upsert(remote, collection, batch, say)
            sent += len(batch)

    remote.set_payload(collection, payload={"pushed_at": started}, points=[_META_ID], wait=True)
    return {"documents": len(to_send), "chunks": sent, "deleted": len(to_drop)}
