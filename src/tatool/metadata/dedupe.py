"""Detecção de duplicatas: o mesmo TCC em duas fontes (ex.: lista do BCC e acervo da UFPR) ou
cadastrado duas vezes no acervo.

Regra: mesmo título (sem acento, caixa ou pontuação) e
- se os dois têm autores, pelo menos um autor em comum (títulos genéricos como "Relatório de
  estágio supervisionado obrigatório" têm autores diferentes e NÃO são duplicatas);
- se algum não tem autores (a lista do BCC não tem), anos com no máximo 1 de diferença, ou
  título longo (>= 8 palavras), que dificilmente se repete por acaso.

Fica o documento já indexado; depois o que tem mais metadados (orientador, curso, resumo).
"""

import re
import unicodedata
from collections import defaultdict

LONG_TITLE_WORDS = 8


def title_key(title: str | None) -> str:
    folded = unicodedata.normalize("NFKD", title or "")
    folded = "".join(c for c in folded if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", folded.lower()).split())


def same_work(a: dict, b: dict, key: str) -> bool:
    if a["authors"] and b["authors"]:
        return bool(a["authors"] & b["authors"])
    if a["year"] is None or b["year"] is None or abs(a["year"] - b["year"]) <= 1:
        return True
    return len(key.split()) >= LONG_TITLE_WORDS


def _rank(d: dict) -> tuple:
    """Menor é melhor: indexado, com orientador, curso, resumo; desempate estável pelo id."""
    return (
        d["status"] != "ingested",
        not d.get("n_advisors"),
        not d.get("course"),
        not d.get("abstract"),
        len(d["doc_id"]),
        d["doc_id"],
    )


def find_duplicates(rows: list[dict]) -> dict[str, str]:
    """Recebe linhas de DocumentRepo.dedupe_rows(); devolve {duplicata: documento que fica}."""
    groups: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        key = title_key(r["title"])
        if key:
            groups[key].append(r)
    canonical_of: dict[str, str] = {}
    for key, docs in groups.items():
        if len(docs) < 2:
            continue
        parent = list(range(len(docs)))  # union-find dentro do grupo de mesmo título

        def root(i: int, parent: list[int] = parent) -> int:
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i

        for i in range(len(docs)):
            for j in range(i + 1, len(docs)):
                if same_work(docs[i], docs[j], key):
                    parent[root(i)] = root(j)
        clusters: dict[int, list[dict]] = defaultdict(list)
        for i, d in enumerate(docs):
            clusters[root(i)].append(d)
        for cluster in clusters.values():
            if len(cluster) < 2:
                continue
            keep, *dups = sorted(cluster, key=_rank)
            for d in dups:
                canonical_of[d["doc_id"]] = keep["doc_id"]
    return canonical_of


def dedupe(repo) -> dict:
    """Recalcula as duplicatas no banco. Devolve um resumo; 'indexed_duplicates' são as que já
    estavam indexadas e precisam sair do índice."""
    rows = repo.dedupe_rows()
    canonical_of = find_duplicates(rows)
    status = {r["doc_id"]: r["status"] for r in rows}
    repo.apply_duplicates(canonical_of)
    indexed = [d for d in canonical_of if status.get(d) == "ingested"]
    return {
        "duplicates": len(canonical_of),
        "kept": len(set(canonical_of.values())),
        "indexed_duplicates": indexed,
    }
