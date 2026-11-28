from tatool.store.base import VectorStore


def get_store(settings) -> VectorStore:
    from tatool.store.qdrant import QdrantStore

    return QdrantStore(settings)


__all__ = ["VectorStore", "get_store"]
