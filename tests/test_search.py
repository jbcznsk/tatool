from tatool.search.service import SearchService


class FakeEmbedder:
    model_name = "fake"
    dim = 2

    def embed_passages(self, texts):
        return [self.embed_query(t) for t in texts]

    def embed_query(self, text):
        return [1.0, 0.0] if "redes" in text else [0.0, 1.0]


class MemStore:
    """Store em memória: payloads com vetor, similaridade por produto escalar."""

    def __init__(self, rows):
        self.rows = rows

    def search(self, vector, limit, year=None, source=None, doc_ids=None, text=None):
        out = []
        for r in self.rows:
            if doc_ids is not None and r["doc_id"] not in doc_ids:
                continue
            if year and r["year"] != year:
                continue
            if source and r["source"] != source:
                continue
            score = sum(a * b for a, b in zip(vector, r["vec"], strict=True))
            out.append({**{k: v for k, v in r.items() if k != "vec"}, "score": score})
        return sorted(out, key=lambda p: p["score"], reverse=True)[:limit]


class Repo:
    def __init__(self, docs):
        self.docs = docs

    def get(self, doc_id):
        return self.docs.get(doc_id)


def row(doc_id, text, vec, year=2020, source="s1", page=1, type="body"):
    return {
        "doc_id": doc_id,
        "title": f"T {doc_id}",
        "year": year,
        "source": source,
        "text": text,
        "page": page,
        "type": type,
        "vec": vec,
    }


ROWS = [
    row("a", "redes neurais", [1, 0]),
    row("a", "redes profundas", [0.9, 0.1], page=2),
    row("a", "redes x", [0.8, 0], page=3),
    row("a", "redes y", [0.7, 0], page=4),
    row("b", "bancos", [0.1, 1], year=2021, source="s2"),
    row("c", "redes c", [0.5, 0.5], year=2021),
]


def svc():
    return SearchService(FakeEmbedder(), MemStore(ROWS), Repo({"a": {"abstract": "redes"}}))


def test_groups_and_orders():
    hits = svc().search("redes", limit=10)
    assert [h.doc_id for h in hits] == ["a", "c", "b"]
    assert hits[0].score == 1.0
    assert len(hits[0].snippets) == 2  # MAX_SNIPPETS
    assert hits[0].snippets[0]["page"] == 2  # a p. 1 (capa) não vira trecho
    assert hits[0].abstract == "redes"  # veio do repo, pois nenhum chunk de resumo foi achado


def test_filters_and_limit():
    assert [h.doc_id for h in svc().search("redes", year=2021)] == ["c", "b"]
    assert [h.doc_id for h in svc().search("redes", source="s2")] == ["b"]
    assert len(svc().search("redes", limit=1)) == 1


def test_empty_query():
    assert svc().search("  ") == []


def test_similar_excludes_self_and_missing():
    s = svc()
    assert "a" not in [h.doc_id for h in s.similar_documents("a")]
    assert s.similar_documents("zzz") == []


def test_reranker_hook():
    s = SearchService(
        FakeEmbedder(), MemStore(ROWS), Repo({}), reranker=lambda q, hits: list(reversed(hits))
    )
    assert s.search("redes")[0].doc_id == "b"


def test_noise_skipped_but_doc_kept_and_abstract_from_chunk():
    toc = "Introdução . . . . . 12 Redes neurais . . . . . 14 Resultados . . . . . 30 Conclusão . . . . 41"
    rows = [
        row("t", toc, [1, 0]),
        row("t", "Resumo sobre redes neurais. Outra frase.", [0.9, 0], page=None, type="abstract"),
    ]
    hits = SearchService(FakeEmbedder(), MemStore(rows), Repo({})).search("redes neurais")
    assert hits[0].doc_id == "t" and hits[0].snippets == []
    assert "redes neurais" in hits[0].abstract


def test_cover_and_abstract_page_not_snippets():
    rows = [
        row("d", "Universidade Federal do Paraná. Detecção de fraude. Curitiba 2020.", [1, 0], page=1),
        row("d", "Palavras-chave: redes; fraude. Abstract: fraud detection.", [1, 0], page=3),
        row("d", "As redes detectam fraude em transações com boa precisão.", [0.9, 0], page=12),
    ]
    hits = SearchService(FakeEmbedder(), MemStore(rows), Repo({})).search("redes fraude")
    assert [s["page"] for s in hits[0].snippets] == [12]


def test_snippet_repeating_abstract_is_dropped():
    abstract = "Este trabalho usa redes neurais para prever evasão de alunos na universidade."
    rows = [
        row("e", abstract, [1, 0], page=None, type="abstract"),
        row("e", "Resumo. " + abstract, [1, 0], page=3),
        row("e", "As redes treinadas usam notas do primeiro ano.", [0.9, 0], page=20),
    ]
    hits = SearchService(FakeEmbedder(), MemStore(rows), Repo({})).search("redes evasão")
    assert [s["page"] for s in hits[0].snippets] == [20]
