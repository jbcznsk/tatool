from types import SimpleNamespace

import pytest
from qdrant_client import QdrantClient

from tatool.embeddings.fake import FakeEmbedder
from tatool.models import Chunk
from tatool.store.qdrant import ModelMismatchError, QdrantStore, point_id

EMB = FakeEmbedder(dim=16)


def make_store():
    s = QdrantStore(
        SimpleNamespace(qdrant_collection="t", qdrant_url=None, qdrant_path=None),
        client=QdrantClient(":memory:"),
    )
    s.ensure_collection(EMB.dim, EMB.model_name)
    return s


def add(s, doc_id, texts, year=2020, source="ufpr_bcc"):
    chunks = [Chunk(doc_id, i, t, i + 1) for i, t in enumerate(texts)]
    s.upsert_chunks(
        chunks, EMB.embed_passages(texts), {"title": doc_id, "year": year, "source": source}
    )


def test_ids_deterministic():
    assert point_id("a", 1) == point_id("a", 1) != point_id("a", 2)


def test_upsert_idempotent_and_search():
    s = make_store()
    add(s, "d1", ["redes neurais profundas", "banco de dados"])
    add(s, "d1", ["redes neurais profundas", "banco de dados"])
    hits = s.search(EMB.embed_query("redes neurais profundas"), 10)
    assert len(hits) == 2
    assert hits[0]["text"] == "redes neurais profundas"
    assert {"doc_id", "title", "year", "source", "page", "type", "idx", "score"} <= set(hits[0])


def test_filters_and_delete():
    s = make_store()
    add(s, "d1", ["alpha beta"], year=2019, source="a")
    add(s, "d2", ["alpha beta"], year=2021, source="b")
    q = EMB.embed_query("alpha beta")
    assert [h["doc_id"] for h in s.search(q, 10, year=2021)] == ["d2"]
    assert [h["doc_id"] for h in s.search(q, 10, source="a")] == ["d1"]
    s.delete_document("d1")
    assert [h["doc_id"] for h in s.search(q, 10)] == ["d2"]


def test_model_mismatch():
    s = make_store()
    s.ensure_collection(EMB.dim, EMB.model_name)  # idempotente
    with pytest.raises(ModelMismatchError):
        s.ensure_collection(EMB.dim, "outro-modelo")
    with pytest.raises(ModelMismatchError):
        s.ensure_collection(32, EMB.model_name)


def test_persistent_path(tmp_path):
    cfg = SimpleNamespace(qdrant_collection="t", qdrant_url=None, qdrant_path=tmp_path / "q")
    s = QdrantStore(cfg)
    s.ensure_collection(EMB.dim, EMB.model_name)
    add(s, "d1", ["x y"])
    s.client.close()
    s2 = QdrantStore(cfg)
    s2.ensure_collection(EMB.dim, EMB.model_name)
    assert len(s2.search(EMB.embed_query("x y"), 5)) == 1
