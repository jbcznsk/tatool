from types import SimpleNamespace

from qdrant_client import QdrantClient

from tatool.embeddings.fake import FakeEmbedder
from tatool.models import Chunk
from tatool.store.push import push_index
from tatool.store.qdrant import QdrantStore

EMB = FakeEmbedder(dim=16)


def store(client):
    s = QdrantStore(SimpleNamespace(qdrant_collection="c"), client=client)
    return s


def add(s, doc_id, texts):
    chunks = [Chunk(doc_id, i, t, i + 1) for i, t in enumerate(texts)]
    s.upsert_chunks(chunks, EMB.embed_passages(texts), {"title": doc_id, "year": 2020})


def doc_ids(client):
    return {h.value for h in client.facet("c", key="doc_id", limit=100, exact=True).hits}


def test_push_is_incremental_and_removes_dropped_docs():
    local, remote = QdrantClient(":memory:"), QdrantClient(":memory:")
    src = store(local)
    src.ensure_collection(EMB.dim, EMB.model_name)
    add(src, "a", ["um", "dois"])
    add(src, "b", ["três"])

    first = push_index(local, remote, "c", {"a": "2026-01-01T00:00:00", "b": "2026-01-01T00:00:00"})
    assert first == {"documents": 2, "chunks": 3, "deleted": 0}
    assert doc_ids(remote) == {"a", "b"}
    assert remote.get_collection("c").config.params.vectors.on_disk is True

    # nada mudou: nada vai
    assert push_index(local, remote, "c", {"a": "2026-01-01T00:00:00", "b": "2026-01-01T00:00:00"}
                      )["documents"] == 0

    # 'a' reindexado com menos trechos, 'b' virou duplicata, 'c' é novo
    src.delete_document("a")
    add(src, "a", ["um só"])
    add(src, "c", ["novo"])
    later = "2999-01-01T00:00:00"
    counts = push_index(local, remote, "c", {"a": later, "c": later})
    assert counts == {"documents": 2, "chunks": 2, "deleted": 1}
    assert doc_ids(remote) == {"a", "c"}
    texts = sorted(p.payload["text"] for p in remote.scroll("c", limit=10)[0] if "text" in p.payload)
    assert texts == ["novo", "um só"]
