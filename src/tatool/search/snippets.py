"""Trechos para exibição: descarta ruído (sumário, listas) e recorta as frases da consulta."""
import re
import unicodedata

from markupsafe import Markup, escape

# Linha pontilhada de sumário/lista ("Introdução . . . . . 12") e corrida de números de página.
_LEADER_RE = re.compile(r"(?:\.\s?){4,}\s*\d+")
_NUMERIC_RE = re.compile(r"^[\d.,;:%()\-–—/]+$")
_SENT_RE = re.compile(r"(?<=[.!?…])\s+(?=[A-ZÀ-Ý0-9“\"(])")
_WORD_RE = re.compile(r"\w+", re.UNICODE)

_STOP = {
    "a", "ao", "aos", "as", "com", "como", "da", "das", "de", "do", "dos", "e", "em", "entre",
    "era", "na", "nas", "no", "nos", "o", "os", "ou", "para", "pela", "pelas", "pelo", "pelos",
    "por", "que", "se", "sem", "sob", "sobre", "um", "uma", "umas", "uns",
    "the", "of", "and", "for", "in", "on", "to", "with", "is", "are",
}


def _fold(s: str) -> str:
    s = unicodedata.normalize("NFKD", s.lower())
    return "".join(c for c in s if not unicodedata.combining(c))


def _stem(word: str) -> str:
    """Radical grosseiro (sem acento, sem "s" final, 5 letras): redes ~ rede, neurais ~ neural."""
    return _fold(word).rstrip("s")[:5]


def query_stems(query: str) -> set[str]:
    words = [w for w in _WORD_RE.findall(query) if len(w) >= 3 and _fold(w) not in _STOP]
    return {_stem(w) for w in words}


def is_noise(text: str) -> bool:
    """Trecho dominado por sumário, lista de figuras ou números soltos."""
    words = text.split()
    if not words:
        return True
    if len(_LEADER_RE.findall(text)) >= 3:
        return True
    numeric = sum(bool(_NUMERIC_RE.match(w)) for w in words)
    alpha = sum(any(ch.isalpha() for ch in w) for w in words)
    return numeric / len(words) > 0.25 or alpha / len(words) < 0.6


_PRETEXT_RE = re.compile(
    r"\b(palavras?-chaves?|key-?words|abstract|resumo|universidade federal|"
    r"orientador[a]?|banca examinadora|programa de (p[oó]s-gradua[cç][aã]o|especializa[cç][aã]o))\b",
    re.IGNORECASE,
)


def is_pretext(text: str) -> bool:
    """Recorte vindo da capa, da folha de aprovação ou da página do resumo."""
    return bool(_PRETEXT_RE.search(text))


def overlap(part: str, whole: str) -> float:
    """Fração das palavras de `part` que também estão em `whole` (para achar repetições)."""
    words = {_fold(w) for w in _WORD_RE.findall(part) if len(w) >= 3}
    if len(words) < 8:  # trecho curto demais para afirmar que é repetição
        return 0.0
    return len(words & {_fold(w) for w in _WORD_RE.findall(whole)}) / len(words)


def split_sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENT_RE.split(" ".join(text.split())) if s.strip()]


def _hits(sentence: str, stems: set[str]) -> int:
    return len({_stem(w) for w in _WORD_RE.findall(sentence)} & stems)


def excerpt(text: str, query: str, max_chars: int = 320) -> str:
    """Recorta as frases que mais contêm termos da consulta (ou o começo, se nenhuma contém)."""
    sents = split_sentences(text)
    if not sents:
        return ""
    stems = query_stems(query)
    scores = [_hits(s, stems) for s in sents]
    best = max(range(len(sents)), key=lambda i: (scores[i], -i)) if stems else 0
    if stems and scores[best] == 0:
        best = 0
    lo = hi = best
    out = sents[best]
    # Estende para a frente (e depois para trás) enquanto couber.
    while hi + 1 < len(sents) and len(out) + len(sents[hi + 1]) + 1 <= max_chars:
        hi += 1
        out = f"{out} {sents[hi]}"
    while lo > 0 and len(out) + len(sents[lo - 1]) + 1 <= max_chars:
        lo -= 1
        out = f"{sents[lo]} {out}"
    if len(out) > max_chars:
        out = out[:max_chars].rsplit(" ", 1)[0] + "…"
    elif hi < len(sents) - 1:
        out += " …"
    if lo > 0:
        out = "… " + out
    return out


def highlight(text: str, query: str) -> Markup:
    """Escapa o texto e envolve em <mark> as palavras que casam com a consulta."""
    stems = query_stems(query)
    if not stems:
        return Markup(escape(text))
    parts: list[str] = []
    last = 0
    for m in _WORD_RE.finditer(text):
        if len(m.group()) >= 3 and _stem(m.group()) in stems:
            parts.append(str(escape(text[last : m.start()])))
            parts.append(f"<mark>{escape(m.group())}</mark>")
            last = m.end()
    parts.append(str(escape(text[last:])))
    return Markup("".join(parts))
