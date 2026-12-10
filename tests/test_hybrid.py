from types import SimpleNamespace

import pytest
from qdrant_client import QdrantClient, models

from tatool.embeddings.fake import FakeEmbedder
from tatool.models import Chunk
from tatool.search.lexical import encode_passage, encode_query, terms
from tatool.search.service import SearchService
from tatool.store.migrate import make_hybrid
from tatool.store.push import push_index
from tatool.store.qdrant import _META_ID, QdrantStore, has_sparse, point_id

EMB = FakeEmbedder(dim=16)
DOCS = {
    "a": ("Redes neurais para imagens", "Classificação de imagens médicas com redes neurais."),
    "b": ("Proteção de dados pessoais", "Adequação de pequenas empresas à LGPD."),
    "c": ("Turismo rural", "O turismo rural no Paraná e suas ações de divulgação."),
}


class Repo:
    def get(self, doc_id):
        return {"doc_id": doc_id}

    def find(self, **_):
        return []


def fill(store):
    store.ensure_collection(EMB.dim, EMB.model_name)
    for d, (title, text) in DOCS.items():
        chunks = [Chunk(d, 0, text, None, "abstract"), Chunk(d, 1, f"{text} Página dois.", 2)]
        store.upsert_chunks(chunks, EMB.embed_passages([c.text for c in chunks]),
                            {"title": title, "year": 2020, "source": "s"})


def new_store(client=None):
    return QdrantStore(SimpleNamespace(qdrant_collection="c"), client=client or QdrantClient(":memory:"))


def test_terms_fold_accents_drop_stopwords_and_plurals():
    assert terms("Redes Neurais para as Análises de Ações") == ["rede", "neural", "analise", "acao"]
    assert terms("jardins, papéis e mulheres") == ["jardim", "papel", "mulher"]
    assert terms("vírus no campus; LGPD 2018") == ["virus", "campus", "lgpd", "2018"]
    # consulta e trecho caem nos mesmos termos
    assert encode_query("rede neural")[0] == sorted(set(encode_passage("redes neurais")[0]))


def test_repeated_terms_saturate():
    _, once = encode_passage("lgpd empresa")
    idx, many = encode_passage("lgpd lgpd lgpd lgpd empresa")
    weight = dict(zip(idx, many, strict=True))
    assert max(weight.values()) < 2.2 and max(weight.values()) > max(once)


def test_word_search_finds_exact_terms_and_the_title():
    store = new_store()
    fill(store)
    assert store.hybrid
    svc = SearchService(EMB, store, Repo())
    assert [h.doc_id for h in svc.search("LGPD", mode="palavras")] == ["b"]
    # palavra só do título (entra no primeiro trecho de cada TCC)
    assert [h.doc_id for h in svc.search("proteção", mode="palavras")] == ["b"]
    hybrid = [h.doc_id for h in svc.search("LGPD empresas", mode="hibrida")]
    assert hybrid[0] == "b" and set(hybrid) <= set(DOCS)
    assert svc.search("zzzz inexistente", mode="palavras") == []
    with pytest.raises(ValueError):
        svc.search("x", mode="outro")


def test_filters_apply_to_both_sides():
    store = new_store()
    fill(store)
    hits = store.search(EMB.embed_query("turismo"), 10, text="turismo", doc_ids=["a"])
    assert {h["doc_id"] for h in hits} == {"a"}


def old_collection(client):
    """Coleção como era antes: só o vetor semântico."""
    client.create_collection("c", vectors_config=models.VectorParams(
        size=EMB.dim, distance=models.Distance.COSINE))
    client.upsert("c", points=[models.PointStruct(
        id=_META_ID, vector=[1.0] + [0.0] * (EMB.dim - 1),
        payload={"_meta": True, "model_name": EMB.model_name, "dim": EMB.dim})])
    for d, (title, text) in DOCS.items():
        client.upsert("c", points=[models.PointStruct(
            id=point_id(d, 0), vector=EMB.embed_passages([text])[0],
            payload={"doc_id": d, "title": title, "year": 2020, "source": "s", "text": text,
                     "idx": 0, "type": "abstract"})])


def test_old_index_falls_back_to_semantic():
    client = QdrantClient(":memory:")
    old_collection(client)
    store = new_store(client)
    assert not store.hybrid
    hits = SearchService(EMB, store, Repo()).search("LGPD", mode="palavras")
    assert hits  # vira semântica em vez de falhar
    # TCC novo num índice antigo continua só com o vetor semântico
    store.upsert_chunks([Chunk("d", 0, "novo", None)], EMB.embed_passages(["novo"]), {})


def test_migration_adds_word_vectors_keeping_embeddings():
    src, dst = QdrantClient(":memory:"), QdrantClient(":memory:")
    old_collection(src)
    batches = []
    assert make_hybrid(src, dst, "c", on_batch=batches.append) == 3 and sum(batches) == 3
    assert has_sparse(dst, "c")
    p = dst.retrieve("c", [point_id("b", 0)], with_vectors=True)[0]
    assert p.vector[""] == pytest.approx(EMB.embed_passages([DOCS["b"][1]])[0])
    svc = SearchService(EMB, new_store(dst), Repo())
    assert [h.doc_id for h in svc.search("LGPD", mode="palavras")] == ["b"]


def test_push_recreates_an_old_server_collection():
    local, remote = QdrantClient(":memory:"), QdrantClient(":memory:")
    fill(new_store(local))
    old_collection(remote)
    said = []
    counts = push_index(local, remote, "c", dict.fromkeys(DOCS, "2026-01-01"), progress=said.append)
    assert has_sparse(remote, "c") and counts["documents"] == 3 and counts["chunks"] == 6
    assert any("recriando" in s for s in said)
    svc = SearchService(EMB, new_store(remote), Repo())
    assert [h.doc_id for h in svc.search("LGPD", mode="palavras")] == ["b"]


def test_push_adds_word_vectors_from_an_old_local_index():
    local, remote = QdrantClient(":memory:"), QdrantClient(":memory:")
    old_collection(local)  # índice local grande que não foi migrado
    counts = push_index(local, remote, "c", dict.fromkeys(DOCS, "2026-01-01"))
    assert has_sparse(remote, "c") and counts["chunks"] == 3
    svc = SearchService(EMB, new_store(remote), Repo())
    assert [h.doc_id for h in svc.search("LGPD", mode="palavras")] == ["b"]
    assert [h.doc_id for h in svc.search("proteção", mode="palavras")] == ["b"]  # título
