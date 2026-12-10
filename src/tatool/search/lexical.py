"""Parte lexical da busca híbrida: texto -> vetor esparso de termos (estilo BM25).

O Qdrant guarda, para cada trecho, o peso de cada termo (frequência saturada e normalizada pelo
tamanho do trecho, como no BM25) e multiplica pelo IDF na hora da busca (Modifier.IDF), então o
IDF acompanha a coleção sem recalcular nada. A consulta vira os mesmos termos com peso 1.

Normalização: minúsculas, sem acentos, sem stopwords e com o plural reduzido ao singular
(etapa de plural do stemmer RSLP), para "redes neurais" casar com "rede neural".
"""

import re
import unicodedata
import zlib
from collections import Counter

K1 = 1.2
B = 0.75
AVG_LEN = 180  # termos por trecho, depois de tirar stopwords (trechos de ~400 tokens)

_WORD = re.compile(r"[a-z0-9]+")

STOPWORDS = frozenset([
    "a", "ao", "aos", "as", "ate", "com", "como", "da", "das", "de", "dela", "dele", "deles",
    "demais", "depois", "do", "dos", "e", "ela", "elas", "ele", "eles", "em", "entre", "era",
    "eram", "essa", "essas", "esse", "esses", "esta", "estas", "este", "estes", "eu", "foi",
    "foram", "ha", "isso", "isto", "ja", "la", "lhe", "mais", "mas", "me", "mesmo", "meu",
    "minha", "muito", "na", "nas", "nao", "nem", "no", "nos", "nossa", "nosso", "num", "numa",
    "o", "os", "ou", "para", "pela", "pelas", "pelo", "pelos", "por", "pois", "quais", "qual",
    "quando", "que", "quem", "se", "sem", "ser", "seu", "seus", "sua", "suas", "so", "tambem",
    "te", "tem", "ter", "um", "uma", "umas", "uns", "voce", "sao", "sobre", "seja", "sendo",
    "sera", "tal", "tais", "assim", "ainda", "onde", "cada", "outro", "outra", "outros",
    "outras", "apos", "atraves", "dessa", "desse", "desta", "deste", "nesta", "neste", "nessa",
    "nesse", "the", "of", "and", "to", "in", "for", "on", "with", "by", "from", "is", "are",
    "be", "this", "that", "an", "or", "at", "it", "its", "which",
])

# Plural -> singular (RSLP, etapa 1), já sem acentos. A ordem importa: o sufixo mais longo antes.
_PLURAL = (
    ("oes", "ao"), ("aes", "ao"), ("ais", "al"), ("eis", "el"), ("ois", "ol"), ("res", "r"),
    ("ns", "m"), ("is", "il"), ("s", ""),
)
_PLURAL_KEEP = frozenset([
    "lapis", "cais", "mais", "crucis", "biceps", "campus", "tenis", "onibus", "virus", "atlas",
    "pais",
])


def _fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in text if not unicodedata.combining(c))


def _singular(word: str) -> str:
    if len(word) <= 3 or word in _PLURAL_KEEP or word.isdigit():
        return word
    for suffix, repl in _PLURAL:
        if word.endswith(suffix):
            # "is" -> "il" só em palavras longas (fuzis); "ais"/"eis" já cobrem os comuns
            if suffix == "is" and len(word) < 6:
                return word
            if suffix == "s" and word.endswith(("ss", "us")):
                return word
            return word[: -len(suffix)] + repl
    return word


def terms(text: str) -> list[str]:
    """Termos normalizados, na ordem em que aparecem."""
    out = []
    for w in _WORD.findall(_fold(text or "")):
        if len(w) < 2 or w in STOPWORDS:
            continue
        out.append(_singular(w))
    return out


def term_id(term: str) -> int:
    return zlib.crc32(term.encode())  # cabe em u32; colisões raras e inofensivas


def _sparse(weights: dict[int, float]) -> tuple[list[int], list[float]]:
    items = sorted(weights.items())
    return [i for i, _ in items], [w for _, w in items]


def encode_passage(text: str) -> tuple[list[int], list[float]]:
    """Pesos BM25 (sem o IDF, que o Qdrant aplica) dos termos de um trecho."""
    ts = terms(text)
    if not ts:
        return [], []
    norm = K1 * (1 - B + B * len(ts) / AVG_LEN)
    weights: dict[int, float] = {}
    for t, tf in Counter(ts).items():
        i = term_id(t)
        weights[i] = weights.get(i, 0.0) + tf * (K1 + 1) / (tf + norm)
    return _sparse(weights)


def encode_query(text: str) -> tuple[list[int], list[float]]:
    return _sparse({term_id(t): 1.0 for t in terms(text)})
