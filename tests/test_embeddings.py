import math

import pytest

from tatool.embeddings.fake import FakeEmbedder


def test_fake_deterministic_and_normalized():
    e = FakeEmbedder(dim=8)
    a = e.embed_passages(["ola mundo"])[0]
    assert a == e.embed_query("ola mundo")
    assert len(a) == e.dim == 8
    assert math.isclose(sum(x * x for x in a), 1.0, rel_tol=1e-6)


def test_e5_real_model():
    st = pytest.importorskip("sentence_transformers")  # noqa: F841
    from tatool.embeddings.st import SentenceTransformerEmbedder

    try:
        e = SentenceTransformerEmbedder("intfloat/multilingual-e5-small")
    except Exception as exc:  # noqa: BLE001 - sem rede / modelo indisponível
        pytest.skip(f"modelo indisponível: {exc}")
    assert e.dim == 384
    v1 = e.embed_query("redes neurais para classificação")
    v2 = e.embed_query("redes neurais para classificação")
    assert len(v1) == 384
    assert max(abs(a - b) for a, b in zip(v1, v2)) < 1e-5
    assert math.isclose(sum(x * x for x in v1), 1.0, rel_tol=1e-4)
    p = e.embed_passages(["Redes neurais convolucionais classificam imagens.", "Receita de bolo."])
    sims = [sum(a * b for a, b in zip(v1, q)) for q in p]
    assert sims[0] > sims[1]


def test_resolve_device(monkeypatch):
    torch = pytest.importorskip("torch")
    from tatool.embeddings.st import resolve_device

    assert resolve_device("cpu") == "cpu"
    monkeypatch.setattr(torch.cuda, "is_available", lambda: False)
    monkeypatch.setattr(torch.backends.mps, "is_available", lambda: True)
    assert resolve_device("auto") == "mps"
    monkeypatch.setattr(torch.backends.mps, "is_available", lambda: False)
    assert resolve_device("auto") == "cpu"
