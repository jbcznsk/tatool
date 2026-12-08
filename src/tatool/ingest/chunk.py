"""Divisão do texto de um TCC em chunks para vetorização."""
import re

from tatool.models import Chunk, ExtractedDoc
from tatool.search.snippets import is_noise, split_sentences

_REFS_RE = re.compile(r"^\W*(refer[eê]ncias(\s+bibliogr[aá]ficas)?|bibliografia|references)\W*$", re.IGNORECASE)
_MIN_WORDS = 30
# Só corta referências se a seção começa depois de 40% do documento (evita o sumário).
_REFS_MIN_POS = 0.4
# Entrada de sumário/lista: "2.1 Redes neurais ........ 14" ou "Figura 3 – Arquitetura 15".
_TOC_LINE_RE = re.compile(
    r"((\.\s?){3,}|…+)\s*\d+\s*$"
    r"|^\W*(figura|tabela|quadro|gr[aá]fico|algoritmo|c[oó]digo)\s+\d+.*\s\d+\s*$",
    re.IGNORECASE,
)
_PRETEXT_RE = re.compile(
    r"^\W*(sum[aá]rio|lista\s+de\s+\w+|ficha\s+catalogr[aá]fica|termo\s+de\s+aprova[cç][aã]o)\b",
    re.IGNORECASE,
)
_PRETEXT_MAX_POS = 0.25  # páginas pré-textuais só são procuradas no começo do documento


def _strip_pretext(pages: list[str]) -> list[str]:
    """Remove linhas de sumário/listas e as páginas pré-textuais (sumário, listas, ficha)."""
    out = []
    limit = max(1, int(len(pages) * _PRETEXT_MAX_POS))
    for pno, text in enumerate(pages):
        lines = [ln for ln in text.splitlines() if ln.strip()]
        toc = [ln for ln in lines if _TOC_LINE_RE.search(ln.strip())]
        pretext = pno < limit and any(_PRETEXT_RE.match(ln.strip()) for ln in lines[:3])
        mostly_toc = len(toc) >= 5 and len(toc) / len(lines) > 0.3
        out.append("" if pretext or mostly_toc else "\n".join(ln for ln in lines if ln not in toc))
    return out


def _units(pages: list[str], max_tokens: int) -> list[tuple[list[str], int]]:
    """Frases (como listas de palavras) com a página de origem; frases enormes são fatiadas."""
    units = []
    for pno, text in enumerate(pages, start=1):
        for sent in split_sentences(text):
            words = sent.split()
            for i in range(0, len(words), max_tokens):
                units.append((words[i : i + max_tokens], pno))
    return units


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

    Tokens são aproximados por palavras. A janela anda de frase em frase (começa e termina em
    fim de frase) com sobreposição de ~overlap palavras; cada chunk guarda a página (1-based)
    da sua primeira frase. Sumário, listas, páginas pré-textuais e o texto a partir de
    "REFERÊNCIAS" são descartados, assim como chunks curtos (< 30 palavras) ou de ruído.
    """
    chunks: list[Chunk] = []
    if doc.abstract:
        chunks.append(Chunk(doc.doc_id, 0, doc.abstract, None, "abstract"))
    units = _units(_strip_pretext(_strip_references(doc.pages)), max_tokens)
    start = 0
    while start < len(units):
        end, n = start, 0
        while end < len(units) and n + len(units[end][0]) <= max_tokens:
            n += len(units[end][0])
            end += 1
        text = " ".join(w for ws, _ in units[start:end] for w in ws)
        if n >= _MIN_WORDS and not is_noise(text):
            chunks.append(Chunk(doc.doc_id, len(chunks), text, units[start][1], "body"))
        if end >= len(units):
            break
        # Próxima janela recomeça algumas frases antes, somando ~overlap palavras.
        nxt, back = end, 0
        while nxt - 1 > start and back + len(units[nxt - 1][0]) <= overlap:
            nxt -= 1
            back += len(units[nxt][0])
        start = nxt
    return chunks
