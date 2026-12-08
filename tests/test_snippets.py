from tatool.search.snippets import excerpt, highlight, is_noise


def test_is_noise():
    assert is_noise("1 Introdução . . . . . . 12 2 Método . . . . . . 15 3 Resultados . . . . . 20")
    assert is_noise("10 11 12 13 14 15 tabela 16 17 18 19")
    assert not is_noise("Este trabalho aplica redes neurais convolucionais à classificação de imagens.")


def test_excerpt_centers_on_query_terms():
    text = (
        "O capítulo começa com contexto histórico. Depois fala de bancos de dados. "
        "Aqui usamos redes neurais convolucionais para classificar radiografias. "
        "Por fim há conclusões gerais."
    )
    out = excerpt(text, "rede neural", max_chars=90)
    assert "redes neurais convolucionais" in out
    assert out.startswith("… ")


def test_excerpt_without_match_starts_at_beginning():
    assert excerpt("Primeira frase. Segunda frase.", "xyzabc").startswith("Primeira frase.")


def test_highlight_escapes_and_marks():
    html = str(highlight("Redes <b>neurais</b> & afins", "rede neural"))
    assert "<mark>Redes</mark>" in html and "<mark>neurais</mark>" in html
    assert "&lt;b&gt;" in html and "&amp;" in html


def test_is_pretext():
    from tatool.search.snippets import is_pretext

    assert is_pretext("Palavras-chave: Detecção de Fraude; Machine Learning")
    assert is_pretext("Universidade Federal do Paraná Setor de Ciências Exatas")
    assert not is_pretext("O modelo detecta fraudes com alta precisão.")
