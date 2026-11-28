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
