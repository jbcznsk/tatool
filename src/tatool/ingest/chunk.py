"""Divisão do texto de um TCC em chunks para vetorização."""
import re

from tatool.models import Chunk, ExtractedDoc

_REFS_RE = re.compile(r"^\W*(refer[eê]ncias(\s+bibliogr[aá]ficas)?|bibliografia|references)\W*$", re.IGNORECASE)
_MIN_WORDS = 30
# Só corta referências se a seção começa depois de 40% do documento (evita o sumário).
_REFS_MIN_POS = 0.4


def _strip_references(pages: list[str]) -> list[str]:
    """Descarta o texto a partir do cabeçalho REFERÊNCIAS (última ocorrência após 40% do doc)."""
    n = len(pages)
    for pno in range(n - 1, int(n * _REFS_MIN_POS) - 1, -1):
        lines = pages[pno].splitlines()
        for i, ln in enumerate(lines):
            if _REFS_RE.match(ln.strip()):
                kept = pages[:pno] + ["\n".join(lines[:i])]
                return kept
    return pages


def chunk_document(doc: ExtractedDoc, max_tokens: int = 400, overlap: int = 50) -> list[Chunk]:
    """Gera chunks: idx 0 = resumo (type="abstract", se houver), depois "body".

    Tokens são aproximados por palavras. Janela deslizante com sobreposição; cada chunk
    guarda a página (1-based) da sua primeira palavra. O texto a partir de
    "REFERÊNCIAS" é descartado. Chunks com menos de 30 palavras são ignorados.
    """
    chunks: list[Chunk] = []
    if doc.abstract:
        chunks.append(Chunk(doc.doc_id, 0, doc.abstract, None, "abstract"))
    words: list[tuple[str, int]] = []
    for pno, text in enumerate(_strip_references(doc.pages), start=1):
        words.extend((w, pno) for w in text.split())
    step = max(1, max_tokens - overlap)
    for start in range(0, len(words), step):
        window = words[start : start + max_tokens]
        if len(window) < _MIN_WORDS:
            break
        chunks.append(
            Chunk(doc.doc_id, len(chunks), " ".join(w for w, _ in window), window[0][1], "body")
        )
        if start + max_tokens >= len(words):
            break
    return chunks
