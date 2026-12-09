"""Repositório SQLite de documentos (ingestão incremental)."""

import json
import re
import sqlite3
import unicodedata
from datetime import UTC, datetime
from pathlib import Path

STATUSES = ("pending", "ingested", "failed")
_FILTER_COLS = ("source", "year", "status", "course")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
  doc_id TEXT PRIMARY KEY,
  source TEXT NOT NULL,
  title TEXT,
  year INTEGER,
  pdf_path TEXT,
  pdf_sha256 TEXT,
  status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','ingested','failed')),
  error TEXT,
  abstract TEXT,
  keywords TEXT NOT NULL DEFAULT '[]',
  n_pages INTEGER,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_documents_source ON documents(source);
CREATE INDEX IF NOT EXISTS idx_documents_year ON documents(year);
CREATE INDEX IF NOT EXISTS idx_documents_status ON documents(status);
CREATE TABLE IF NOT EXISTS document_people (
  doc_id TEXT NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
  role TEXT NOT NULL CHECK (role IN ('author','advisor','coadvisor')),
  name TEXT NOT NULL,
  name_key TEXT NOT NULL,
  pos INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (doc_id, role, name_key)
);
CREATE INDEX IF NOT EXISTS idx_people_key ON document_people(role, name_key);
"""
# Colunas adicionadas depois da primeira versão (bases antigas ganham via ALTER TABLE).
_LATE_COLUMNS = {
    "course": "TEXT", "kind": "TEXT", "duplicate_of": "TEXT",
    # Onde o TCC está na fonte: página do item e PDF direto (o PDF também fica na VPS; com o
    # link guardado dá para passar a abrir direto da fonte no futuro).
    "original_url": "TEXT", "original_pdf_url": "TEXT",
}  # fmt: skip
# Duplicatas (mesmo TCC em duas fontes ou duas vezes no acervo) ficam no banco, marcadas com
# duplicate_of, mas somem de listagens, sugestões, filtros e do índice.
_LIVE = "duplicate_of IS NULL"
ROLES = ("author", "advisor", "coadvisor")
_PEOPLE_KEYS = {"author": "authors", "advisor": "advisors", "coadvisor": "coadvisors"}


def name_key(name: str) -> str:
    """Chave para comparar nomes: sem acento, minúsculas, espaços simples."""
    folded = unicodedata.normalize("NFKD", name)
    folded = "".join(c for c in folded if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^a-z ]", " ", folded.lower()).split())

_UPSERT_FIELDS = (
    "source", "title", "year", "pdf_path", "pdf_sha256", "status", "error",
    "abstract", "keywords", "n_pages", "course", "kind", "original_url", "original_pdf_url",
)  # fmt: skip


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class DocumentRepo:
    def __init__(self, path):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(_SCHEMA)
        have = {r[1] for r in self._conn.execute("PRAGMA table_info(documents)")}
        for col, typ in _LATE_COLUMNS.items():
            if col not in have:
                self._conn.execute(f"ALTER TABLE documents ADD COLUMN {col} {typ}")
        self._conn.execute("CREATE INDEX IF NOT EXISTS idx_documents_course ON documents(course)")
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_documents_dup ON documents(duplicate_of)"
        )
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    @staticmethod
    def _row(row: sqlite3.Row | None) -> dict | None:
        if row is None:
            return None
        d = dict(row)
        d["keywords"] = json.loads(d["keywords"] or "[]")
        return d

    def upsert_document(self, doc_id: str, **fields) -> None:
        """Cria ou atualiza; só os campos passados são alterados. 'source' é obrigatório
        na criação."""
        unknown = set(fields) - set(_UPSERT_FIELDS)
        if unknown:
            raise ValueError(f"campos desconhecidos: {sorted(unknown)}")
        if fields.get("status", "pending") not in STATUSES:
            raise ValueError(f"status inválido: {fields['status']}")
        if "keywords" in fields:
            fields["keywords"] = json.dumps(fields["keywords"] or [], ensure_ascii=False)
        now = _now()
        exists = self._conn.execute(
            "SELECT * FROM documents WHERE doc_id=?", (doc_id,)
        ).fetchone()
        if exists:
            # Só o que mudou: re-coletar metadados iguais não mexe em updated_at (que decide o
            # que o push-index reenvia ao servidor).
            fields = {k: v for k, v in fields.items() if exists[k] != v}
            if fields:
                sets = ", ".join(f"{k}=?" for k in fields)
                self._conn.execute(
                    f"UPDATE documents SET {sets}, updated_at=? WHERE doc_id=?",
                    (*fields.values(), now, doc_id),
                )
        else:
            if "source" not in fields:
                raise ValueError("'source' é obrigatório ao criar documento")
            cols = ["doc_id", *fields, "created_at", "updated_at"]
            vals = [doc_id, *fields.values(), now, now]
            self._conn.execute(
                f"INSERT INTO documents ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                vals,
            )
        self._conn.commit()

    def get(self, doc_id: str) -> dict | None:
        doc = self._row(
            self._conn.execute("SELECT * FROM documents WHERE doc_id=?", (doc_id,)).fetchone()
        )
        if doc is not None:
            doc.update(self.people(doc_id))
        return doc

    def set_people(self, doc_id: str, **by_role) -> None:
        """Substitui as pessoas de um documento. Ex.: set_people(id, authors=[...], advisors=[...])."""
        roles = {r: by_role.get(k) for r, k in _PEOPLE_KEYS.items() if by_role.get(k) is not None}
        for role, names in roles.items():
            self._conn.execute(
                "DELETE FROM document_people WHERE doc_id=? AND role=?", (doc_id, role)
            )
            for pos, name in enumerate(names):
                key = name_key(name)
                if key:
                    self._conn.execute(
                        "INSERT OR IGNORE INTO document_people VALUES (?,?,?,?,?)",
                        (doc_id, role, name, key, pos),
                    )
        self._conn.commit()

    def people(self, doc_id: str) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {k: [] for k in _PEOPLE_KEYS.values()}
        rows = self._conn.execute(
            "SELECT role, name FROM document_people WHERE doc_id=? ORDER BY role, pos", (doc_id,)
        )
        for role, name in rows:
            out[_PEOPLE_KEYS[role]].append(name)
        return out

    def find(
        self,
        advisor: str | None = None,
        author: str | None = None,
        year: int | None = None,
        source: str | None = None,
        course: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> "list[dict]":
        """Busca estruturada: 'TCCs de 2018 orientados por Fulano'. Nomes casam palavra a
        palavra, em qualquer ordem e sem acento ('jose vieira' acha 'José Guilherme Silva
        Vieira'); orientador inclui coorientador."""
        where, params = [], []
        for roles, value in ((("advisor", "coadvisor"), advisor), (("author",), author)):
            words = name_key(value or "").split()
            if words:
                marks = ",".join("?" * len(roles))
                likes = " AND ".join("name_key LIKE ?" for _ in words)
                where.append(
                    "doc_id IN (SELECT doc_id FROM document_people "
                    f"WHERE role IN ({marks}) AND {likes})"
                )
                params += [*roles, *(f"%{w}%" for w in words)]
        for col, value in (("year", year), ("source", source)):
            if value is not None:
                where.append(f"{col}=?")
                params.append(value)
        if course:
            where.append("course LIKE ?")
            params.append(f"%{course}%")
        where.append(_LIVE)
        sql = "SELECT * FROM documents WHERE " + " AND ".join(where)
        sql += " ORDER BY year DESC, title LIMIT ? OFFSET ?"
        docs = [self._row(r) for r in self._conn.execute(sql, (*params, limit, offset))]
        for d in docs:
            d.update(self.people(d["doc_id"]))
        return docs

    def list_people(self, role: str = "advisor", q: str | None = None, limit: int = 50) -> "list[dict]":
        """Pessoas com contagem de documentos, para listar/autocompletar orientadores."""
        if role not in ROLES:
            raise ValueError(f"papel inválido: {role}")
        sql = (
            "SELECT name_key, MIN(name) AS name, COUNT(DISTINCT doc_id) AS n "
            "FROM document_people WHERE role=? "
            f"AND doc_id IN (SELECT doc_id FROM documents WHERE {_LIVE})"
        )
        params: list = [role]
        for w in name_key(q or "").split():  # cada palavra em qualquer posição
            sql += " AND name_key LIKE ?"
            params.append(f"%{w}%")
        sql += " GROUP BY name_key ORDER BY n DESC, name LIMIT ?"
        rows = self._conn.execute(sql, (*params, limit)).fetchall()
        return [{"name": r["name"], "documents": r["n"]} for r in rows]

    def list(self, filters: dict | None = None, limit: int = 50, offset: int = 0) -> list[dict]:
        where, params = [], []
        for k, v in (filters or {}).items():
            if k not in _FILTER_COLS:
                raise ValueError(f"filtro inválido: {k}")
            if v is not None:
                where.append(f"{k}=?")
                params.append(v)
        where.append(_LIVE)
        sql = "SELECT * FROM documents WHERE " + " AND ".join(where)
        sql += " ORDER BY year DESC, title, doc_id LIMIT ? OFFSET ?"
        rows = self._conn.execute(sql, (*params, limit, offset)).fetchall()
        return [self._row(r) for r in rows]

    def random(self, limit: int = 6) -> "list[dict]":
        """Documentos indexados sorteados, para sugestões na página inicial."""
        rows = self._conn.execute(
            f"SELECT * FROM documents WHERE status='ingested' AND title IS NOT NULL AND {_LIVE} "
            "ORDER BY RANDOM() LIMIT ?",
            (limit,),
        ).fetchall()
        return [self._row(r) for r in rows]

    def set_status(self, doc_id: str, status: str, error: str | None = None) -> None:
        if status not in STATUSES:
            raise ValueError(f"status inválido: {status}")
        cur = self._conn.execute(
            "UPDATE documents SET status=?, error=?, updated_at=? WHERE doc_id=?",
            (status, error, _now(), doc_id),
        )
        if cur.rowcount == 0:
            raise KeyError(doc_id)
        self._conn.commit()

    def needs_ingest(self, doc_id: str, sha256: str) -> bool:
        row = self.get(doc_id)
        return not (row and row["status"] == "ingested" and row["pdf_sha256"] == sha256)

    def stats(self) -> dict:
        def group(col: str) -> dict:
            rows = self._conn.execute(
                f"SELECT {col} AS k, COUNT(*) AS n FROM documents WHERE {_LIVE} "
                f"GROUP BY {col} ORDER BY {col}"
            ).fetchall()
            return {r["k"]: r["n"] for r in rows}

        total = self._conn.execute(f"SELECT COUNT(*) FROM documents WHERE {_LIVE}").fetchone()[0]
        dups = self._conn.execute(
            f"SELECT COUNT(*) FROM documents WHERE NOT ({_LIVE})"
        ).fetchone()[0]
        return {
            "total": total,
            "duplicates": dups,
            "by_status": group("status"),
            "by_source": group("source"),
            "by_year": group("year"),
        }

    def list_sources_and_years(self) -> dict:
        sources = [
            r[0]
            for r in self._conn.execute(
                f"SELECT DISTINCT source FROM documents WHERE {_LIVE} ORDER BY source"
            )
        ]
        years = [
            r[0]
            for r in self._conn.execute(
                f"SELECT DISTINCT year FROM documents WHERE year IS NOT NULL AND {_LIVE} "
                "ORDER BY year DESC"
            )
        ]
        return {"sources": sources, "years": years}

    # --- duplicatas e envio do índice ---

    def dedupe_rows(self) -> "list[dict]":
        """Tudo o que a detecção de duplicatas precisa: documento + chaves dos autores."""
        rows = [dict(r) for r in self._conn.execute(
            "SELECT doc_id, source, title, year, status, course, abstract, kind, "
            "(SELECT COUNT(*) FROM document_people p WHERE p.doc_id=d.doc_id "
            " AND p.role='advisor') AS n_advisors FROM documents d"
        )]
        authors: dict[str, set[str]] = {}
        for doc_id, key in self._conn.execute(
            "SELECT doc_id, name_key FROM document_people WHERE role='author'"
        ):
            authors.setdefault(doc_id, set()).add(key)
        for r in rows:
            r["authors"] = authors.get(r["doc_id"], set())
        return rows

    def apply_duplicates(self, canonical_of: dict[str, str]) -> None:
        """Marca cada duplicata com o documento que fica (recalcula tudo: o que deixou de ser
        duplicata volta a aparecer) e completa no que fica o que só a duplicata tinha (curso,
        resumo, ano, autores, orientadores)."""
        old = dict(self._conn.execute(
            "SELECT doc_id, duplicate_of FROM documents WHERE duplicate_of IS NOT NULL"
        ).fetchall())
        now = _now()
        for doc_id in set(old) - set(canonical_of):
            self._conn.execute(
                "UPDATE documents SET duplicate_of=NULL, updated_at=? WHERE doc_id=?",
                (now, doc_id),
            )
        for dup, canon in canonical_of.items():
            if old.get(dup) != canon:
                self._conn.execute(
                    "UPDATE documents SET duplicate_of=?, updated_at=? WHERE doc_id=?",
                    (canon, now, dup),
                )
            for col in ("course", "abstract", "kind", "year"):
                self._conn.execute(
                    f"UPDATE documents SET {col}=(SELECT {col} FROM documents WHERE doc_id=?), "
                    f"updated_at=? WHERE doc_id=? AND {col} IS NULL "
                    f"AND (SELECT {col} FROM documents WHERE doc_id=?) IS NOT NULL",
                    (dup, now, canon, dup),
                )
            for role in ROLES:
                self._conn.execute(
                    "INSERT OR IGNORE INTO document_people "
                    "SELECT ?, role, name, name_key, pos FROM document_people "
                    "WHERE doc_id=? AND role=? AND NOT EXISTS "
                    "(SELECT 1 FROM document_people WHERE doc_id=? AND role=?)",
                    (canon, dup, role, canon, role),
                )
        self._conn.commit()

    def set_original_pdf_urls(self, links: dict[str, str]) -> int:
        """Grava os links diretos dos PDFs na fonte (só de documentos que já existem)."""
        n = 0
        for doc_id, url in links.items():
            cur = self._conn.execute(
                "UPDATE documents SET original_pdf_url=?, updated_at=? WHERE doc_id=? "
                "AND original_pdf_url IS NOT ?",
                (url, _now(), doc_id, url),
            )
            n += cur.rowcount
        self._conn.commit()
        return n

    def original_pdf_urls(self) -> dict[str, str]:
        rows = self._conn.execute(
            "SELECT doc_id, original_pdf_url FROM documents WHERE original_pdf_url IS NOT NULL"
        )
        return dict(rows.fetchall())

    def source_rows(self, source: str) -> "list[dict]":
        """Documentos de uma fonte (sem duplicatas), mais recentes primeiro."""
        rows = self._conn.execute(
            f"SELECT * FROM documents WHERE source=? AND {_LIVE} ORDER BY year DESC, doc_id",
            (source,),
        )
        return [self._row(r) for r in rows]

    def duplicate_ids(self) -> set[str]:
        rows = self._conn.execute(f"SELECT doc_id FROM documents WHERE NOT ({_LIVE})")
        return {r[0] for r in rows}

    def ingested_versions(self) -> dict[str, str]:
        """doc_id -> updated_at dos documentos que devem estar no índice."""
        rows = self._conn.execute(
            f"SELECT doc_id, updated_at FROM documents WHERE status='ingested' AND {_LIVE}"
        )
        return dict(rows.fetchall())
