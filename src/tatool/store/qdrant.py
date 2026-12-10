"""VectorStore sobre Qdrant (embutido via path, ou servidor via url)."""

import uuid

from qdrant_client import QdrantClient, models

from tatool.models import Chunk
from tatool.search.lexical import encode_passage, encode_query

SPARSE = "bm25"  # vetor esparso de termos (parte lexical da busca híbrida)
RRF_K = 60  # constante do Reciprocal Rank Fusion (valor usual da literatura)

_NS = uuid.UUID("6f1d2a52-5b7e-4c1e-9a53-0d7a1b6c9e11")
_META_ID = str(uuid.uuid5(_NS, "__tatool_meta__"))


def point_id(doc_id: str, idx: int) -> str:
    return str(uuid.uuid5(_NS, f"{doc_id}\x00{idx}"))


def sparse_for(text: str, title: str | None = None, idx: int = 1) -> models.SparseVector:
    """Vetor esparso de um trecho. O título entra no primeiro trecho (resumo ou início do texto),
    uma vez por TCC, para quem busca por palavras do título."""
    indices, values = encode_passage(f"{title}\n{text}" if idx == 0 and title else text)
    return models.SparseVector(indices=indices, values=values)


def collection_params(dim: int, on_disk: bool) -> dict:
    return {
        "vectors_config": models.VectorParams(
            size=dim, distance=models.Distance.COSINE, on_disk=on_disk or None
        ),
        "sparse_vectors_config": {
            SPARSE: models.SparseVectorParams(
                modifier=models.Modifier.IDF,
                index=models.SparseIndexParams(on_disk=on_disk or None),
            )
        },
    }


def has_sparse(client: QdrantClient, collection: str) -> bool:
    sparse = client.get_collection(collection).config.params.sparse_vectors or {}
    return SPARSE in sparse


class ModelMismatchError(RuntimeError):
    pass


class QdrantStore:
    def __init__(self, settings, client: QdrantClient | None = None, on_disk: bool | None = None):
        self.collection = settings.qdrant_collection
        # No servidor os vetores ficam em disco (mmap): a RAM não limita o tamanho do acervo.
        self.on_disk = bool(getattr(settings, "qdrant_url", None)) if on_disk is None else on_disk
        if client is not None:
            self.client = client
        elif settings.qdrant_url:
            self.client = QdrantClient(url=settings.qdrant_url)
        elif settings.qdrant_path is not None:
            self.client = QdrantClient(path=str(settings.qdrant_path))
        else:
            self.client = QdrantClient(":memory:")
        self._hybrid: bool | None = None

    @property
    def hybrid(self) -> bool:
        """A coleção tem a parte lexical? (coleções antigas só têm o vetor semântico; veja
        `tatool hybrid-index`)."""
        if self._hybrid is None:
            exists = self.client.collection_exists(self.collection)
            self._hybrid = exists and has_sparse(self.client, self.collection)
        return self._hybrid

    def ensure_collection(self, dim: int, model_name: str) -> None:
        if not self.client.collection_exists(self.collection):
            self.client.create_collection(self.collection, **collection_params(dim, self.on_disk))
            self._hybrid = True
            for field in ("year", "source", "doc_id"):
                schema = (
                    models.PayloadSchemaType.INTEGER
                    if field == "year"
                    else models.PayloadSchemaType.KEYWORD
                )
                self.client.create_payload_index(self.collection, field, schema)
            # ponto de metadados (vetor nulo-ish, marcado como _meta)
            vec = [0.0] * dim
            vec[0] = 1.0
            self.client.upsert(
                self.collection,
                points=[
                    models.PointStruct(
                        id=_META_ID,
                        vector=vec,
                        payload={"_meta": True, "model_name": model_name, "dim": dim},
                    )
                ],
            )
            return
        meta = self._get_meta()
        size = self.client.get_collection(self.collection).config.params.vectors.size
        stored_model = meta.get("model_name")
        stored_dim = meta.get("dim", size)
        if stored_model != model_name or stored_dim != dim or size != dim:
            raise ModelMismatchError(
                f"Coleção '{self.collection}' foi criada com modelo '{stored_model}' "
                f"(dim={stored_dim}), mas o atual é '{model_name}' (dim={dim}). "
                "Reindexe (apague a coleção) para trocar de modelo."
            )

    def _get_meta(self) -> dict:
        recs = self.client.retrieve(self.collection, ids=[_META_ID], with_payload=True)
        return dict(recs[0].payload) if recs else {}

    def upsert_chunks(self, chunks: list[Chunk], vectors: list[list[float]], meta: dict) -> None:
        if len(chunks) != len(vectors):
            raise ValueError("chunks e vectors com tamanhos diferentes")
        points = [
            models.PointStruct(
                id=point_id(c.doc_id, c.idx),
                vector={"": v, SPARSE: sparse_for(c.text, meta.get("title"), c.idx)}
                if self.hybrid
                else v,
                payload={
                    "doc_id": c.doc_id,
                    "title": meta.get("title"),
                    "year": meta.get("year"),
                    "source": meta.get("source"),
                    "page": c.page,
                    "type": c.type,
                    "text": c.text,
                    "idx": c.idx,
                },
            )
            for c, v in zip(chunks, vectors)
        ]
        if points:
            self.client.upsert(self.collection, points=points)

    def search(
        self,
        vector: list[float] | None,
        limit: int,
        year: int | None = None,
        source: str | None = None,
        doc_ids: list[str] | None = None,
        text: str | None = None,
    ) -> list[dict]:
        """Trechos mais relevantes. Com `vector` e `text`: busca híbrida (semântica + termos,
        juntadas por RRF). Só `vector`: semântica. Só `text`: por termos."""
        must = []
        if doc_ids is not None:
            must.append(models.FieldCondition(key="doc_id", match=models.MatchAny(any=doc_ids)))
        if year is not None:
            must.append(models.FieldCondition(key="year", match=models.MatchValue(value=year)))
        if source is not None:
            must.append(models.FieldCondition(key="source", match=models.MatchValue(value=source)))
        must_not = [models.FieldCondition(key="_meta", match=models.MatchValue(value=True))]
        flt = models.Filter(must=must or None, must_not=must_not)

        sparse = None
        if text and self.hybrid:
            indices, values = encode_query(text)
            if indices:
                sparse = models.SparseVector(indices=indices, values=values)
        if vector is None and sparse is None:
            return []
        if vector is None or sparse is None:  # um lado só
            res = self.client.query_points(
                self.collection,
                query=vector if sparse is None else sparse,
                using=None if sparse is None else SPARSE,
                limit=limit, query_filter=flt, with_payload=True,
            )
            return [{**(p.payload or {}), "score": p.score} for p in res.points]

        # Híbrida: cada lado traz seus candidatos e o RRF junta pelas posições (não pelos
        # scores, que têm escalas diferentes).
        depth = limit * 2
        res = self.client.query_points(
            self.collection,
            prefetch=[
                models.Prefetch(query=vector, limit=depth, filter=flt),
                models.Prefetch(query=sparse, using=SPARSE, limit=depth, filter=flt),
            ],
            query=models.RrfQuery(rrf=models.Rrf(k=RRF_K)),
            limit=limit,
            with_payload=True,
        )
        return [{**(p.payload or {}), "score": p.score} for p in res.points]

    def delete_document(self, doc_id: str) -> None:
        self.client.delete(
            self.collection,
            points_selector=models.FilterSelector(
                filter=models.Filter(
                    must=[
                        models.FieldCondition(key="doc_id", match=models.MatchValue(value=doc_id))
                    ]
                )
            ),
        )
