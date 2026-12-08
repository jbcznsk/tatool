"""Repositório SQLite de documentos (ingestão incremental)."""

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

STATUSES = ("pending", "ingested", "failed")
_FILTER_COLS = ("source", "year", "status")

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
"""

_UPSERT_FIELDS = (
    "source", "title", "year", "pdf_path", "pdf_sha256", "status", "error",
    "abstract", "keywords", "n_pages",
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
        exists = self._conn.execute("SELECT 1 FROM documents WHERE doc_id=?", (doc_id,)).fetchone()
        if exists:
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
        return self._row(
            self._conn.execute("SELECT * FROM documents WHERE doc_id=?", (doc_id,)).fetchone()
        )

    def list(self, filters: dict | None = None, limit: int = 50, offset: int = 0) -> list[dict]:
        where, params = [], []
        for k, v in (filters or {}).items():
            if k not in _FILTER_COLS:
                raise ValueError(f"filtro inválido: {k}")
            if v is not None:
                where.append(f"{k}=?")
                params.append(v)
        sql = "SELECT * FROM documents"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY year DESC, title, doc_id LIMIT ? OFFSET ?"
        rows = self._conn.execute(sql, (*params, limit, offset)).fetchall()
        return [self._row(r) for r in rows]

    def random(self, limit: int = 6) -> "list[dict]":
        """Documentos indexados sorteados, para sugestões na página inicial."""
        rows = self._conn.execute(
            "SELECT * FROM documents WHERE status='ingested' AND title IS NOT NULL "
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
                f"SELECT {col} AS k, COUNT(*) AS n FROM documents GROUP BY {col} ORDER BY {col}"
            ).fetchall()
            return {r["k"]: r["n"] for r in rows}

        total = self._conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
        return {
            "total": total,
            "by_status": group("status"),
            "by_source": group("source"),
            "by_year": group("year"),
        }

    def list_sources_and_years(self) -> dict:
        sources = [
            r[0]
            for r in self._conn.execute("SELECT DISTINCT source FROM documents ORDER BY source")
        ]
        years = [
            r[0]
            for r in self._conn.execute(
                "SELECT DISTINCT year FROM documents WHERE year IS NOT NULL ORDER BY year DESC"
            )
        ]
        return {"sources": sources, "years": years}
