"""Extração de texto, resumo e palavras-chave de PDFs de TCCs (pymupdf)."""
import re
import unicodedata
from pathlib import Path

import pymupdf

from tatool.models import ExtractedDoc


class ExtractionError(Exception):
    """PDF ilegível/corrompido."""


class NoTextError(ExtractionError):
    """PDF sem camada de texto (provavelmente escaneado)."""


_MIN_TOTAL_CHARS = 200
_ABSTRACT_SEARCH_PAGES = 25
_HEAD_RE = re.compile(r"^\W*(?:\d+\W*)?resumo\W*$", re.IGNORECASE)
_INLINE_HEAD_RE = re.compile(r"^\W*resumo\s*[:\-–—.]\s*(\S.*)$", re.IGNORECASE)
_EN_HEAD_RE = re.compile(r"^\W*(?:\d+\W*)?abstract\W*$", re.IGNORECASE)
_EN_INLINE_HEAD_RE = re.compile(r"^\W*abstract\s*[:\-–—.]\s*(\S.*)$", re.IGNORECASE)
_EN_KW_RE = re.compile(r"key\s*-?words?\s*[:\-–—.]?", re.IGNORECASE)
_STOP_HEAD_RE = re.compile(
    r"^\W*(abstract|resumen|lista\s+de|sum[aá]rio|agradecimentos|ap[eê]ndice|"
    r"cap[ií]tulo|1\W*introdu[cç][aã]o|introdu[cç][aã]o)\b.*$",
    re.IGNORECASE,
)
_KW_RE = re.compile(r"palavras?[\s\-–—]*chaves?\s*[:\-–—.]?", re.IGNORECASE)
_TOC_LINE_RE = re.compile(r"\.{4,}|\s\d+\s*$")
_TEX_ACCENT_RE = re.compile(r"[ \t]?([\u0300-\u030a\u0327\u0328])[ \t]?([A-Za-zı])")
_HYPHEN_RE = re.compile(r"(?<=[a-zà-ÿ])-\n(?=[a-zà-ÿ])")


def _clean(text: str) -> str:
    """Normaliza ligaduras (ﬁ->fi), remove NULs e junta hifenização de quebra de linha."""
    text = unicodedata.normalize("NFKC", text).replace("\x00", "")
    text = re.sub(r"[\u00ad\u200b\u200c\u200d\ufeff]", "", text)
    # acentos TeX soltos ("gr ́afica", "integra ̧c ̃ao") -> letra acentuada
    text = _TEX_ACCENT_RE.sub(
        lambda m: unicodedata.normalize(
            "NFC", ("i" if m.group(2) == "ı" else m.group(2)) + m.group(1)
        ),
        text,
    )
    text = _HYPHEN_RE.sub("", text)
    return text


def _join(lines: list[str]) -> str:
    return re.sub(r"\s+", " ", " ".join(lines)).strip()


def _find_section(
    pages: list[str], head_re: re.Pattern, inline_re: re.Pattern, kw_re: re.Pattern
) -> tuple[str | None, list[str]]:
    for pno, text in enumerate(pages[:_ABSTRACT_SEARCH_PAGES]):
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        for i, ln in enumerate(lines):
            first: list[str] = []
            if head_re.match(ln):
                pass
            else:
                m = inline_re.match(ln)
                if not m:
                    continue
                first = [m.group(1)]
            rest = lines[i + 1 :]
            # Sumário: linhas de índice logo após o título -> ignora
            if sum(bool(_TOC_LINE_RE.search(r)) for r in rest[:4]) >= 2:
                continue
            body = first + rest
            # continua nas páginas seguintes se não houver parada nesta
            if not any(kw_re.search(b) for b in body):
                for nxt in pages[pno + 1 : pno + 2]:
                    nl = [x.strip() for x in nxt.splitlines() if x.strip()]
                    if nl and not _STOP_HEAD_RE.match(nl[0]):
                        body += nl
            out: list[str] = []
            kws: list[str] = []
            for j, b in enumerate(body):
                if kw_re.search(b):
                    m = kw_re.search(b)
                    before = b[: m.start()].strip()
                    if before:
                        out.append(before)
                    kws = [b[m.end() :]]
                    for extra in body[j + 1 :]:
                        if _STOP_HEAD_RE.match(extra) or len(extra) > 120:
                            break
                        kws.append(extra)
                        if len(kws) > 3:
                            break
                    break
                if j > 0 and (_STOP_HEAD_RE.match(b) or re.search(r"(\. ?){4,}", b)):
                    break
                out.append(b)
            abstract = _join(out)
            abstract = re.sub(r"(\s+(?:[ivxlc]+|\d{1,3}))+$", "", abstract, flags=re.IGNORECASE)
            if len(abstract) < 80:
                continue
            return abstract, kws
    return None, []


def _find_abstract(pages: list[str]) -> tuple[str | None, list[str]]:
    """Procura o RESUMO (pt) e, se ausente, o Abstract (en) como fallback."""
    res = _find_section(pages, _HEAD_RE, _INLINE_HEAD_RE, _KW_RE)
    if res[0]:
        return res
    return _find_section(pages, _EN_HEAD_RE, _EN_INLINE_HEAD_RE, _EN_KW_RE)


def _parse_keywords(parts: list[str]) -> list[str]:
    raw = _join(parts)
    if not raw:
        return []
    raw = raw.rstrip(". ")
    items = re.split(r"\s*[;,.•·]\s+|\s*[;•·]\s*|\s+[-–—]\s+", raw)
    seen: list[str] = []
    for it in items:
        it = it.strip(" .;,:-–—")
        if 1 < len(it) <= 80 and it.lower() not in (s.lower() for s in seen):
            seen.append(it)
    return seen[:15]


def extract_pdf(path: Path, doc_id: str, title: str, year: int | None) -> ExtractedDoc:
    """Extrai páginas, resumo e palavras-chave.

    Levanta ExtractionError para PDF corrompido e NoTextError (subclasse) quando
    não há texto suficiente (PDF escaneado).
    """
    try:
        with pymupdf.open(path) as pdf:
            pages = [_clean(p.get_text()) for p in pdf]
    except Exception as e:  # pymupdf levanta vários tipos (FileDataError, RuntimeError...)
        raise ExtractionError(f"falha ao abrir {path}: {e}") from e
    if not pages:
        raise ExtractionError(f"PDF sem páginas: {path}")
    if sum(len(p.strip()) for p in pages) < _MIN_TOTAL_CHARS:
        raise NoTextError(f"PDF sem texto (escaneado?): {path}")
    abstract, kw_parts = _find_abstract(pages)
    return ExtractedDoc(
        doc_id=doc_id,
        title=title,
        year=year,
        abstract=abstract,
        keywords=_parse_keywords(kw_parts),
        pages=pages,
    )
