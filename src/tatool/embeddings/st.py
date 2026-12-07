"""Embedder baseado em sentence-transformers (GPU CUDA, MPS do Mac ou CPU)."""


def resolve_device(device: str = "auto") -> str:
    """'auto' escolhe cuda > mps (Apple Silicon) > cpu; outro valor é usado como veio."""
    if device != "auto":
        return device
    import torch

    if torch.cuda.is_available():
        return "cuda"
    if torch.backends.mps.is_available():
        return "mps"
    return "cpu"


class SentenceTransformerEmbedder:
    def __init__(self, model_name: str, batch_size: int = 32, device: str = "auto"):
        from sentence_transformers import SentenceTransformer

        self.model_name = model_name
        self.batch_size = batch_size
        self.device = resolve_device(device)
        self._model = SentenceTransformer(model_name, device=self.device)
        self.dim = int(self._model.get_embedding_dimension())
        self._is_e5 = "e5" in model_name.lower()

    def _encode(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        out = self._model.encode(
            texts,
            batch_size=self.batch_size,
            normalize_embeddings=True,
            show_progress_bar=False,
            convert_to_numpy=True,
        )
        return out.tolist()

    def embed_passages(self, texts: list[str]) -> list[list[float]]:
        if self._is_e5:
            texts = [f"passage: {t}" for t in texts]
        return self._encode(texts)

    def embed_query(self, text: str) -> list[float]:
        if self._is_e5:
            text = f"query: {text}"
        return self._encode([text])[0]
