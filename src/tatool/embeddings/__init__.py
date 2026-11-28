from tatool.embeddings.base import Embedder


def get_embedder(settings) -> Embedder:
    from tatool.embeddings.st import SentenceTransformerEmbedder

    return SentenceTransformerEmbedder(settings.embed_model)


__all__ = ["Embedder", "get_embedder"]
