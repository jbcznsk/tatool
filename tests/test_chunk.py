from tatool.ingest.chunk import chunk_document
from tatool.models import ExtractedDoc


def _doc(pages, abstract="resumo " * 20):
    return ExtractedDoc("d", "T", 2020, abstract, [], pages)


def test_abstract_first_and_pages():
    pages = [" ".join(f"a{i}" for i in range(500)), " ".join(f"b{i}" for i in range(500))]
    ch = chunk_document(_doc(pages), 400, 50)
    assert ch[0].type == "abstract" and ch[0].idx == 0
    assert [c.idx for c in ch] == list(range(len(ch)))
    assert ch[1].page == 1 and ch[-1].page == 2
    assert all(len(c.text.split()) <= 400 for c in ch[1:])


def test_references_cut_and_small_dropped():
    body = " ".join(["palavra"] * 100)
    pages = [body] * 4 + ["texto final " * 20 + "\nREFERÊNCIAS\n" + "ref " * 500]
    ch = chunk_document(_doc(pages, None), 400, 50)
    assert all("ref ref" not in c.text for c in ch)
    assert chunk_document(_doc(["pouco texto"], None)) == []


def test_toc_and_pretext_pages_dropped():
    sumario = "SUMÁRIO\n" + "\n".join(f"{i} Capítulo {i} . . . . . . . {i * 3}" for i in range(1, 12))
    texto = " ".join(f"Esta é a frase número {i} do desenvolvimento do trabalho." for i in range(60))
    lista_meio = "\n".join(f"Figura {i} – Diagrama de blocos {i} ........ {i + 20}" for i in range(8))
    pages = ["Capa"] * 1 + [sumario] + [texto] * 6 + [lista_meio]
    ch = chunk_document(_doc(pages, None), 120, 20)
    assert ch and all("Capítulo 3" not in c.text and "Diagrama de blocos" not in c.text for c in ch)


def test_chunks_start_and_end_at_sentence_boundaries():
    texto = " ".join(f"Frase {i} sobre redes neurais e classificação." for i in range(200))
    ch = chunk_document(_doc([texto], None), 100, 20)
    body = [c for c in ch if c.type == "body"]
    assert len(body) > 3
    assert all(c.text.startswith("Frase ") and c.text.endswith(".") for c in body)
    assert all(len(c.text.split()) <= 100 for c in body)
