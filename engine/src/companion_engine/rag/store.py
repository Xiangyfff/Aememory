"""RAG 存储层：单文件 SQLite，FTS5 + sqlite-vec（可降级）。

P0 只负责建表、设置、文档/切片/回合/事件/记忆的读写与 FTS 检索；
真正的高层检索在 P3 的 search.py 里组合。
"""

import hashlib
import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from ..sqlite_vectors import load_sqlite_vec
from .models import (
    EMBEDDING_DIM,
    SCHEMA_VERSION,
    Chunk,
    Document,
    EventRecord,
    MemoryRecord,
    Source,
    Turn,
)

TABLES = (
    "documents",
    "chunks",
    "turns",
    "events",
    "entities",
    "event_entities",
    "memories",
    "sources",
    "index_map",
    "extract_jobs",
    "retrieval_traces",
    "settings",
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
  document_id TEXT PRIMARY KEY,
  game_id     TEXT NOT NULL,
  title       TEXT NOT NULL,
  source      TEXT NOT NULL,
  source_hash TEXT NOT NULL,
  version     TEXT NOT NULL DEFAULT '',
  kind        TEXT NOT NULL DEFAULT 'guide',
  created_at  TEXT NOT NULL,
  updated_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS chunks (
  chunk_id    TEXT PRIMARY KEY,
  document_id TEXT NOT NULL REFERENCES documents(document_id) ON DELETE CASCADE,
  game_id     TEXT NOT NULL,
  ord         INTEGER NOT NULL,
  content     TEXT NOT NULL,
  heading     TEXT NOT NULL DEFAULT '',
  parent_id   TEXT,
  token_count INTEGER NOT NULL DEFAULT 0,
  metadata    TEXT NOT NULL DEFAULT '{}',
  created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chunks_doc ON chunks(document_id, ord);
CREATE INDEX IF NOT EXISTS idx_chunks_game ON chunks(game_id);

CREATE TABLE IF NOT EXISTS turns (
  turn_id    TEXT PRIMARY KEY,
  session_id TEXT NOT NULL,
  ord        INTEGER NOT NULL,
  role       TEXT NOT NULL,
  content    TEXT NOT NULL,
  ts         TEXT NOT NULL,
  scene      TEXT NOT NULL DEFAULT '',
  meta       TEXT NOT NULL DEFAULT '{}',
  UNIQUE(session_id, ord)
);
CREATE INDEX IF NOT EXISTS idx_turns_session ON turns(session_id, ord);

CREATE TABLE IF NOT EXISTS events (
  event_id      TEXT PRIMARY KEY,
  title         TEXT NOT NULL,
  summary       TEXT NOT NULL,
  event_time    TEXT NOT NULL,
  session_id    TEXT NOT NULL,
  status        TEXT NOT NULL DEFAULT 'active',
  confidence    REAL NOT NULL DEFAULT 0.8,
  importance    REAL NOT NULL DEFAULT 0.5,
  superseded_by TEXT,
  last_recalled_at TEXT,
  created_at    TEXT NOT NULL,
  updated_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_time ON events(event_time);
CREATE INDEX IF NOT EXISTS idx_events_status ON events(status, importance DESC);

CREATE TABLE IF NOT EXISTS entities (
  entity_id TEXT PRIMARY KEY,
  name      TEXT NOT NULL UNIQUE,
  kind      TEXT NOT NULL,
  aliases   TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS event_entities (
  event_id  TEXT NOT NULL REFERENCES events(event_id) ON DELETE CASCADE,
  entity_id TEXT NOT NULL REFERENCES entities(entity_id) ON DELETE CASCADE,
  PRIMARY KEY (event_id, entity_id)
);

CREATE TABLE IF NOT EXISTS memories (
  memory_id     TEXT PRIMARY KEY,
  kind          TEXT NOT NULL,
  subject       TEXT NOT NULL DEFAULT '',
  content       TEXT NOT NULL,
  valid_from    TEXT NOT NULL,
  valid_until   TEXT,
  confidence    REAL NOT NULL DEFAULT 0.8,
  importance    REAL NOT NULL DEFAULT 0.5,
  status        TEXT NOT NULL DEFAULT 'active',
  superseded_by TEXT,
  last_recalled_at TEXT,
  created_at    TEXT NOT NULL,
  updated_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_memories_kind ON memories(kind, status);

CREATE TABLE IF NOT EXISTS memory_events (
  memory_id TEXT NOT NULL REFERENCES memories(memory_id) ON DELETE CASCADE,
  event_id  TEXT NOT NULL REFERENCES events(event_id) ON DELETE CASCADE,
  weight    REAL NOT NULL DEFAULT 1.0,
  PRIMARY KEY (memory_id, event_id)
);
CREATE INDEX IF NOT EXISTS idx_memory_events_event ON memory_events(event_id);

CREATE TABLE IF NOT EXISTS sources (
  ref_id      TEXT NOT NULL,
  ref_type    TEXT NOT NULL,
  source_type TEXT NOT NULL,
  source_id   TEXT NOT NULL,
  quote       TEXT NOT NULL DEFAULT '',
  PRIMARY KEY (ref_id, source_type, source_id)
);

CREATE TABLE IF NOT EXISTS index_map (
  object_type TEXT NOT NULL,
  object_id   TEXT NOT NULL,
  model       TEXT NOT NULL,
  updated_at  TEXT NOT NULL,
  PRIMARY KEY (object_type, object_id)
);

CREATE TABLE IF NOT EXISTS extract_jobs (
  job_id     TEXT PRIMARY KEY,
  session_id TEXT NOT NULL,
  upto_turn  TEXT NOT NULL,
  state      TEXT NOT NULL,
  attempts   INTEGER NOT NULL DEFAULT 0,
  last_error TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS retrieval_traces (
  trace_id   TEXT PRIMARY KEY,
  ts         TEXT NOT NULL,
  session_id TEXT NOT NULL,
  turn_id    TEXT NOT NULL,
  query      TEXT NOT NULL,
  query_type TEXT NOT NULL,
  scope      TEXT NOT NULL,
  candidates TEXT NOT NULL DEFAULT '[]',
  selected   TEXT NOT NULL DEFAULT '[]',
  latency_ms INTEGER NOT NULL,
  outcome    TEXT NOT NULL DEFAULT 'ok'
);

CREATE TABLE IF NOT EXISTS memory_candidates (
  candidate_id TEXT PRIMARY KEY,
  session_id   TEXT NOT NULL,
  memory_type  TEXT NOT NULL,
  subject      TEXT NOT NULL,
  content      TEXT NOT NULL,
  quote        TEXT NOT NULL,
  turn_id      TEXT NOT NULL,
  importance   REAL NOT NULL,
  durability   REAL NOT NULL,
  explicitness REAL NOT NULL,
  operation    TEXT NOT NULL,
  status       TEXT NOT NULL,
  score        REAL NOT NULL,
  reason       TEXT NOT NULL,
  created_at   TEXT NOT NULL,
  decided_at   TEXT
);

CREATE TABLE IF NOT EXISTS index_jobs (
  job_id     TEXT PRIMARY KEY,
  kind       TEXT NOT NULL,
  object_id  TEXT NOT NULL,
  state      TEXT NOT NULL,
  attempts   INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);

CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(chunk_id UNINDEXED, text, tokenize='trigram');
CREATE VIRTUAL TABLE IF NOT EXISTS turns_fts USING fts5(turn_id UNINDEXED, text, tokenize='trigram');
CREATE VIRTUAL TABLE IF NOT EXISTS events_fts USING fts5(event_id UNINDEXED, text, tokenize='trigram');
CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(memory_id UNINDEXED, text, tokenize='trigram');
"""


def now_iso() -> str:
    return datetime.now().astimezone().isoformat()


def fingerprint(*parts: str) -> str:
    digest = hashlib.sha256("\x00".join(parts).encode("utf-8")).hexdigest()
    return digest[:16]


def _chunk_metadata(raw) -> dict:
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _fts_expression(text: str, width: int = 3) -> str:
    """把中文查询切成 trigram 片段，供 FTS5 的 OR 查询使用。"""
    cleaned = "".join(ch for ch in text.strip() if ch.isalnum())
    if len(cleaned) < width:
        return ""
    grams = [cleaned[i:i + width] for i in range(len(cleaned) - width + 1)]
    return " OR ".join(f'"{gram}"' for gram in list(dict.fromkeys(grams))[:48])


class RagStore:
    def __init__(self, path: Path, dim: int = EMBEDDING_DIM):
        self.path = Path(path)
        self.dim = dim
        self.vec_mode: str | None = None
        self.memory_lock = threading.Lock()
        self.memory_generation = 0

    # ---- 连接 ----

    @contextmanager
    def connect(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA secure_delete=ON")
        try:
            if self.vec_mode is None:
                self.vec_mode = "vec" if load_sqlite_vec(db) else "fallback"
            elif self.vec_mode == "vec":
                load_sqlite_vec(db)  # vec0 模块按连接注册，每个连接都要重新加载
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def migrate(self):
        with self.connect() as db:
            db.executescript(SCHEMA)
            columns = {row[1] for row in db.execute("PRAGMA table_info(memories)").fetchall()}
            if "access_count" not in columns:
                db.execute("ALTER TABLE memories ADD COLUMN access_count INTEGER NOT NULL DEFAULT 0")
            if self.vec_mode == "vec":
                db.execute(
                    f"CREATE VIRTUAL TABLE IF NOT EXISTS vec_chunks USING vec0(chunk_id TEXT PRIMARY KEY, embedding float[{self.dim}])"
                )
                db.execute(
                    f"CREATE VIRTUAL TABLE IF NOT EXISTS vec_events USING vec0(event_id TEXT PRIMARY KEY, embedding float[{self.dim}])"
                )
                db.execute(
                    f"CREATE VIRTUAL TABLE IF NOT EXISTS vec_memories USING vec0(memory_id TEXT PRIMARY KEY, embedding float[{self.dim}])"
                )
            else:
                for table in ("chunks", "events", "memories"):
                    columns = {row["name"] for row in db.execute(f"PRAGMA table_info({table})")}
                    if "embedding" not in columns:
                        db.execute(f"ALTER TABLE {table} ADD COLUMN embedding BLOB")
            columns = {row["name"] for row in db.execute("PRAGMA table_info(memories)")}
            for name, ddl in (
                ("memory_type", "TEXT NOT NULL DEFAULT ''"),
                ("temporal_scope", "TEXT NOT NULL DEFAULT 'durable'"),
                ("recurrence", "INTEGER NOT NULL DEFAULT 1"),
                ("last_confirmed_at", "TEXT NOT NULL DEFAULT ''"),
                ("last_recalled_at", "TEXT NOT NULL DEFAULT ''"),
            ):
                if name not in columns:
                    db.execute(f"ALTER TABLE memories ADD COLUMN {name} {ddl}")
            db.execute("INSERT OR REPLACE INTO settings VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),))
            db.execute("INSERT OR REPLACE INTO settings VALUES ('vec_mode', ?)", (self.vec_mode,))
        return self.vec_mode

    # ---- 设置 ----

    def setting(self, key: str, default: str | None = None) -> str | None:
        with self.connect() as db:
            row = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
            return row["value"] if row else default

    def set_setting(self, key: str, value: str):
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (key, value))

    # ---- 知识 ----

    def put_document(self, document: Document, chunks: list[Chunk]):
        with self.connect() as db:
            self._put_document(db, document, chunks)

    def _drop_document_rows(self, db, document_id: str) -> None:
        """整篇替换前清掉旧正文、关键词、向量和索引任务，避免段落编号复用时残留。"""
        ids = [row["chunk_id"] for row in db.execute(
            "SELECT chunk_id FROM chunks WHERE document_id=?", (document_id,)
        )]
        for chunk_id in ids:
            db.execute("DELETE FROM chunks_fts WHERE chunk_id=?", (chunk_id,))
            db.execute("DELETE FROM index_map WHERE object_type='chunk' AND object_id=?", (chunk_id,))
            db.execute("DELETE FROM index_jobs WHERE kind='chunk' AND object_id=?", (chunk_id,))
            if self.vec_mode == "vec":
                db.execute("DELETE FROM vec_chunks WHERE chunk_id=?", (chunk_id,))
        db.execute("DELETE FROM chunks WHERE document_id=?", (document_id,))
        db.execute("DELETE FROM documents WHERE document_id=?", (document_id,))

    def _put_document(self, db, document: Document, chunks: list[Chunk]):
        self._drop_document_rows(db, document.document_id)
        db.execute(
            "INSERT INTO documents (document_id,game_id,title,source,source_hash,version,kind,created_at,updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (document.document_id, document.game_id, document.title, document.source, document.source_hash,
             document.version, document.kind, document.created_at or now_iso(), document.updated_at or now_iso()),
        )
        for chunk in chunks:
            db.execute(
                "INSERT INTO chunks (chunk_id,document_id,game_id,ord,content,heading,parent_id,token_count,metadata,created_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?)",
                (chunk.chunk_id, document.document_id, chunk.game_id, chunk.ord, chunk.content, chunk.heading,
                 chunk.parent_id, chunk.token_count, chunk.metadata, now_iso()),
            )
            meta = _chunk_metadata(chunk.metadata)
            search_text = " ".join(filter(None, [
                chunk.heading,
                str(meta.get("entry_name") or ""),
                *[str(alias) for alias in meta.get("aliases") or []],
                chunk.content,
            ]))
            db.execute("INSERT INTO chunks_fts (chunk_id, text) VALUES (?,?)",
                       (chunk.chunk_id, search_text.casefold()))
            db.execute(
                "INSERT INTO index_jobs (job_id,kind,object_id,state,attempts,created_at,updated_at)"
                " VALUES (?,?,?,'pending',0,?,?)"
                " ON CONFLICT(job_id) DO UPDATE SET state='pending', attempts=0, updated_at=excluded.updated_at",
                (f"chunk-{chunk.chunk_id}", "chunk", chunk.chunk_id, now_iso(), now_iso()),
            )

    def delete_document(self, document_id: str):
        with self.connect() as db:
            self._drop_document_rows(db, document_id)

    def documents_for_game(self, game_id: str) -> list[dict]:
        with self.connect() as db:
            return [dict(row) for row in db.execute(
                "SELECT document_id, source, source_hash, title, version FROM documents WHERE game_id=?",
                (game_id,),
            )]

    def chunks_for_document(self, document_id: str) -> list[dict]:
        with self.connect() as db:
            return [dict(row) for row in db.execute(
                "SELECT chunk_id, ord, heading, parent_id, content, metadata FROM chunks"
                " WHERE document_id=? ORDER BY ord",
                (document_id,),
            )]

    def chunk(self, chunk_id: str) -> dict | None:
        with self.connect() as db:
            row = db.execute("SELECT * FROM chunks WHERE chunk_id=?", (chunk_id,)).fetchone()
            return dict(row) if row else None

    @staticmethod
    def _chunk_category_filter(alias: str, categories: tuple[str, ...] | None) -> tuple[str, tuple]:
        if categories is None:
            return "", ()
        if not categories:
            return " AND 0", ()
        field = (f"CASE WHEN json_valid({alias}.metadata) "
                 f"THEN json_extract({alias}.metadata, '$.category') END")
        category = (f"CASE WHEN ({field}) = '角色图鉴' THEN "
                    f"CASE WHEN INSTR({alias}.content, '**武器类型**') > 0 "
                    f"THEN '图鉴属性' ELSE '图鉴简介' END ELSE ({field}) END")
        return f" AND ({category}) IN ({','.join('?' for _ in categories)})", categories

    def search_chunks_fts(self, query: str, game_id: str | None = None, limit: int = 10,
                          *, categories: tuple[str, ...] | None = None):
        text = "".join(ch for ch in query.strip() if ch.isalnum())
        if len(text) < 2:
            return []
        with self.connect() as db:
            rows = []
            if len(text) >= 3:
                # trigram 至少要 3 个字；词条名和昵称常常只有 2 个字，走下面的 LIKE。
                rows = self._fts(db, f'"{text}"', game_id, limit, categories)
                if not rows:
                    # 整句匹配不到时退化为三元片段 OR，覆盖「怎么叠在一起」这类口语问法
                    grams = [text[i:i + 3] for i in range(len(text) - 2)]
                    expression = " OR ".join(f'"{gram}"' for gram in list(dict.fromkeys(grams))[:48])
                    rows = self._fts(db, expression, game_id, limit, categories)
            fallback = self._chunks_like(db, text, game_id, limit, names_only=bool(rows), categories=categories)
            if categories is not None:
                # Preserve named spelling matches while giving FTS candidates a place before the cap.
                combined = {row["chunk_id"]: row for row in (*rows, *fallback)}
                combined.update((row["chunk_id"], row) for row in rows)
                return list(combined.values())[:limit]
            # Trigram can find unrelated terms in a question while skipping its two-character names.
            combined = {row["chunk_id"]: row for row in fallback}
            combined.update((row["chunk_id"], row) for row in rows)
            return list(combined.values())[:limit]

    def chunks_for_named_entries(self, query: str, game_id: str,
                                 *, categories: tuple[str, ...] | None = None,
                                 exact: bool = False) -> list[dict]:
        """Find chunks by their own entry names and aliases within a single knowledge pack."""
        with self.connect() as db:
            scope, params = self._chunk_category_filter("chunk", categories)
            if exact:
                return [dict(row) for row in db.execute(
                    "SELECT chunk.*, 0.0 AS score FROM chunks chunk"
                    " JOIN documents doc ON doc.document_id = chunk.document_id"
                    " WHERE doc.game_id = ? AND CASE WHEN json_valid(chunk.metadata)"
                    " THEN json_extract(chunk.metadata, '$.entry_name') = ? END"
                    f"{scope} ORDER BY chunk.document_id, chunk.ord",
                    (game_id, query, *params),
                )]
            return [dict(row) for row in db.execute(
                "SELECT chunk.*, 0.0 AS score FROM chunks chunk"
                " JOIN documents doc ON doc.document_id = chunk.document_id"
                " WHERE doc.game_id = ? AND CASE WHEN json_valid(chunk.metadata) THEN ("
                " (length(json_extract(chunk.metadata, '$.entry_name')) >= 2"
                " AND instr(?, lower(json_extract(chunk.metadata, '$.entry_name'))) > 0)"
                " OR EXISTS (SELECT 1 FROM json_each(chunk.metadata, '$.aliases') alias"
                " WHERE alias.type = 'text' AND length(alias.value) >= 2"
                " AND instr(?, lower(alias.value)) > 0)) END"
                f"{scope}"
                " ORDER BY chunk.document_id, chunk.ord",
                (game_id, query.casefold(), query.casefold(), *params),
            )]

    def _chunks_like(self, db, text: str, game_id: str | None, limit: int, *, names_only: bool = False,
                     categories: tuple[str, ...] | None = None):
        """三元片段也匹配不到时，用两字片段做 LIKE 兜底（中文口语常被切碎）。"""
        grams = list(dict.fromkeys(text[i:i + 2] for i in range(len(text) - 1)))[:24]
        if not grams:
            return []
        haystack = "chunk.heading || ' ' || chunk.content || ' ' || chunk.metadata"
        where = " OR ".join(f"{haystack} LIKE ?" for _ in grams)
        params: list = [f"%{gram}%" for gram in grams]
        sql = (
            "SELECT chunk.chunk_id AS chunk_id, chunk.document_id AS document_id,"
            " chunk.heading AS heading, chunk.content AS content, chunk.metadata AS metadata,"
            " doc.game_id AS game_id, 0.0 - LENGTH(chunk.content) / 1000.0 AS score"
            " FROM chunks chunk JOIN documents doc ON doc.document_id = chunk.document_id"
            f" WHERE ({where})"
        )
        if game_id:
            sql += " AND doc.game_id = ?"
            params.append(game_id)
        scope, scope_params = self._chunk_category_filter("chunk", categories)
        sql += scope
        params.extend(scope_params)
        sql += " ORDER BY score DESC LIMIT ?"
        params.append(max(limit * 4, 20))
        rows = db.execute(sql, params).fetchall()
        query = text.casefold()
        ranked = []
        for row in rows:
            item = dict(row)
            meta = _chunk_metadata(item.get("metadata"))
            names = [meta.get("entry_name"), meta.get("title"), *(meta.get("aliases") or [])]
            named = any(
                name and (str(name).casefold() in query or query in str(name).casefold())
                for name in names
            )
            matched = {gram for gram in grams if gram in (item["heading"] + " " + item["content"]).casefold()}
            if not named and (names_only or len(matched) < 2):
                # 只有一个短片段重合的查询视为弱相关，宁可返回「没有资料」。
                continue
            ranked.append((not named, -len(matched), item))
        ranked.sort(key=lambda match: (match[0], match[1], len(match[2]["content"])))
        return [item for _, _, item in ranked[:limit]]

    def search_memories_fts(self, query: str, limit: int = 5):
        text = "".join(ch for ch in query.strip() if ch.isalnum())
        if len(text) < 2:
            return []
        if len(text) < 3:
            # trigram 至少要 3 个字，短词退回 LIKE
            with self.connect() as db:
                rows = db.execute(
                    "SELECT memory_id, kind, subject, content, importance, created_at, 0.0 AS score"
                    " FROM memories WHERE status = 'active' AND content LIKE ?"
                    " ORDER BY importance DESC LIMIT ?",
                    (f"%{text}%", limit),
                ).fetchall()
                return [dict(row) for row in rows]
        with self.connect() as db:
            rows = self._fts_memories(db, f'"{text}"', limit)
            if not rows:
                grams = [text[i:i + 3] for i in range(len(text) - 2)]
                if not grams:
                    return []
                expression = " OR ".join(f'"{gram}"' for gram in list(dict.fromkeys(grams))[:48])
                rows = self._fts_memories(db, expression, limit)
            return rows

    @staticmethod
    def _fts_memories(db, expression: str, limit: int):
        rows = db.execute(
            "SELECT m.memory_id, m.kind, m.subject, m.content, m.importance, m.created_at, bm25(memories_fts) AS score"
            " FROM memories_fts JOIN memories m ON m.memory_id = memories_fts.memory_id"
            " WHERE memories_fts MATCH ? AND m.status = 'active'"
            " ORDER BY score LIMIT ?",
            (expression, limit),
        ).fetchall()
        return [dict(row) for row in rows]

    @staticmethod
    def _fts(db, expression: str, game_id: str | None, limit: int, categories: tuple[str, ...] | None = None):
        scope, params = RagStore._chunk_category_filter("c", categories)
        rows = db.execute(
            "SELECT c.chunk_id, c.document_id, c.game_id, c.heading, c.content, c.metadata,"
            " bm25(chunks_fts) AS score"
            " FROM chunks_fts JOIN chunks c ON c.chunk_id = chunks_fts.chunk_id"
            " WHERE chunks_fts MATCH ? AND (? IS NULL OR c.game_id = ?)"
            f"{scope}"
            " ORDER BY score LIMIT ?",
            (expression, game_id, game_id, *params, limit),
        ).fetchall()
        return [dict(row) for row in rows]

    # ---- 向量索引 ----

    EMBED_TABLES = {
        "chunk": ("chunks", "chunk_id", "vec_chunks"),
        "event": ("events", "event_id", "vec_events"),
        "memory": ("memories", "memory_id", "vec_memories"),
    }

    def put_embedding(self, object_type: str, object_id: str, vector, model: str) -> None:
        import numpy as np

        table, key, vec_table = self.EMBED_TABLES[object_type]
        payload = np.asarray(vector, dtype="<f4")
        blob = payload.tobytes()
        with self.connect() as db:
            if object_type in ("memory", "event"):
                db.execute("BEGIN IMMEDIATE")
                if not db.execute(f"SELECT 1 FROM {table} WHERE {key}=?", (object_id,)).fetchone():
                    return
            if self.vec_mode == "vec":
                import sqlite_vec  # type: ignore
                db.execute(
                    f"INSERT OR REPLACE INTO {vec_table} ({key}, embedding) VALUES (?, ?)",
                    (object_id, sqlite_vec.serialize_float32(payload)),
                )
            else:
                db.execute(f"UPDATE {table} SET embedding=? WHERE {key}=?", (blob, object_id))
            db.execute(
                "INSERT INTO index_map (object_type, object_id, model, updated_at) VALUES (?,?,?,?)"
                " ON CONFLICT(object_type, object_id) DO UPDATE SET model=excluded.model, updated_at=excluded.updated_at",
                (object_type, object_id, model, now_iso()),
            )

    def search_chunk_vectors(self, vector, *, game_id: str | None, categories: tuple[str, ...],
                             limit: int) -> list[dict]:
        """Score only in-scope chunks, including when the existing sqlite-vec index is in use."""
        import numpy as np

        query = np.asarray(vector, dtype="<f4")
        scope, params = self._chunk_category_filter("c", categories)
        with self.connect() as db:
            vec_loaded = self.vec_mode == "vec"
            vector_table = " JOIN vec_chunks v ON v.chunk_id = c.chunk_id" if vec_loaded else ""
            embedding = "v.embedding" if vec_loaded else "c.embedding"
            rows = db.execute(
                f"SELECT c.chunk_id, {embedding} AS embedding FROM chunks c{vector_table}"
                f" WHERE (? IS NULL OR c.game_id = ?) AND {embedding} IS NOT NULL{scope}",
                (game_id, game_id, *params),
            ).fetchall()
        if not rows:
            return []
        vectors = np.stack([np.frombuffer(row["embedding"], dtype="<f4") for row in rows])
        if vec_loaded:
            scores = 1.0 / (1.0 + np.linalg.norm(vectors - query, axis=1))
        else:
            norms = np.linalg.norm(vectors, axis=1) * np.linalg.norm(query)
            scores = (vectors @ query) / np.where(norms > 0, norms, 1.0)
        order = np.argsort(-scores, kind="stable")[:limit]
        return [{"object_id": rows[index]["chunk_id"], "score": float(scores[index])} for index in order]

    def search_vector(self, object_type: str, vector, limit: int = 10) -> list[dict]:
        import numpy as np

        table, key, vec_table = self.EMBED_TABLES[object_type]
        query = np.asarray(vector, dtype="<f4")
        with self.connect() as db:
            if self.vec_mode == "vec":
                import sqlite_vec  # type: ignore
                rows = db.execute(
                    f"SELECT {key} AS object_id, distance FROM {vec_table}"
                    f" WHERE embedding MATCH ? AND k = ? ORDER BY distance",
                    (sqlite_vec.serialize_float32(query), limit),
                ).fetchall()
                return [{"object_id": row["object_id"], "score": 1.0 / (1.0 + float(row["distance"]))} for row in rows]
            rows = db.execute(f"SELECT {key} AS object_id, embedding FROM {table} WHERE embedding IS NOT NULL").fetchall()
        scored = []
        norm = float(np.linalg.norm(query)) or 1.0
        for row in rows:
            candidate = np.frombuffer(row["embedding"], dtype="<f4")
            denom = float(np.linalg.norm(candidate)) * norm
            scored.append({"object_id": row["object_id"], "score": float(candidate @ query) / (denom or 1.0)})
        scored.sort(key=lambda item: item["score"], reverse=True)
        return scored[:limit]

    # ---- 对话 / 事件 / 记忆 ----

    def add_turn(self, turn: Turn):
        self.add_turns([turn])

    def add_turns(self, turns: list[Turn]) -> None:
        """同一轮的问答和全文索引一起提交，任意一条失败则全部回滚。"""
        with self.connect() as db:
            for turn in turns:
                db.execute(
                    "INSERT OR IGNORE INTO turns (turn_id,session_id,ord,role,content,ts,scene,meta)"
                    " VALUES (?,?,?,?,?,?,?,?)",
                    (turn.turn_id, turn.session_id, turn.ord, turn.role, turn.content, turn.ts, turn.scene, turn.meta),
                )
                db.execute("DELETE FROM turns_fts WHERE turn_id=?", (turn.turn_id,))
                db.execute("INSERT INTO turns_fts (turn_id, text) VALUES (?,?)", (turn.turn_id, turn.content.casefold()))

    def turn(self, turn_id: str) -> Turn | None:
        with self.connect() as db:
            row = db.execute("SELECT * FROM turns WHERE turn_id=?", (turn_id,)).fetchone()
            return Turn(**dict(row)) if row else None

    def turns_for_session(self, session_id: str, limit: int = 50) -> list[Turn]:
        with self.connect() as db:
            rows = db.execute(
                "SELECT * FROM turns WHERE session_id=? ORDER BY ord DESC LIMIT ?",
                (session_id, limit),
            ).fetchall()
            return [Turn(**dict(row)) for row in reversed(rows)]

    def recent_turns(self, limit: int = 60) -> list[dict]:
        with self.connect() as db:
            rows = db.execute(
                "SELECT session_id, ord, role, content, ts FROM turns ORDER BY ts DESC, rowid DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(row) for row in reversed(rows)]

    def recent_events(self, limit: int = 20) -> list[dict]:
        with self.connect() as db:
            rows = db.execute(
                "SELECT event_id, title, summary, event_time, importance, status, created_at"
                " FROM events ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(row) for row in rows]

    def put_event(self, event: EventRecord, sources: list[Source] = ()):
        with self.connect() as db:
            db.execute(
                "INSERT OR REPLACE INTO events (event_id,title,summary,event_time,session_id,status,confidence,importance,"
                "superseded_by,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (event.event_id, event.title, event.summary, event.event_time, event.session_id, event.status,
                 event.confidence, event.importance, event.superseded_by,
                 event.created_at or now_iso(), event.updated_at or now_iso()),
            )
            db.execute("DELETE FROM events_fts WHERE event_id=?", (event.event_id,))
            db.execute("INSERT INTO events_fts (event_id, text) VALUES (?,?)",
                       (event.event_id, f"{event.title} {event.summary}".casefold()))
            self._put_sources(db, event.event_id, "event", sources)

    def put_memory(self, memory: MemoryRecord, sources: list[Source] = ()):
        with self.connect() as db:
            db.execute(
                "INSERT OR REPLACE INTO memories (memory_id,kind,subject,content,valid_from,valid_until,confidence,"
                "importance,status,superseded_by,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (memory.memory_id, memory.kind, memory.subject, memory.content, memory.valid_from,
                 memory.valid_until, memory.confidence, memory.importance, memory.status, memory.superseded_by,
                 memory.created_at or now_iso(), memory.updated_at or now_iso()),
            )
            db.execute("DELETE FROM memories_fts WHERE memory_id=?", (memory.memory_id,))
            db.execute("INSERT INTO memories_fts (memory_id, text) VALUES (?,?)",
                       (memory.memory_id, f"{memory.subject} {memory.content}".casefold()))
            self._put_sources(db, memory.memory_id, "memory", sources)

    def listed_memories(self, limit: int = 50) -> list[dict]:
        """列表用：生效的在前，归档的在后，都带上状态。"""
        with self.connect() as db:
            rows = db.execute(
                "SELECT memory_id, kind, subject, content, importance, status, updated_at, access_count"
                " FROM memories ORDER BY CASE status WHEN 'active' THEN 0 ELSE 1 END,"
                " last_recalled_at DESC, updated_at DESC LIMIT ?",
                (max(1, limit),),
            ).fetchall()
            return [dict(row) for row in rows]

    def touch_memories(self, memory_ids, at: str | None = None) -> int:
        """召回后记账：刷新最近使用、次数加一、重要度微涨，常用的给保底。"""
        ids = [item for item in memory_ids if item]
        if not ids:
            return 0
        marks = ",".join("?" * len(ids))
        with self.connect() as db:
            cursor = db.execute(
                "UPDATE memories SET last_recalled_at = ?, access_count = access_count + 1,"
                f" importance = MIN(0.95, importance + 0.02) WHERE memory_id IN ({marks})",
                [at or now_iso(), *ids],
            )
            db.execute(
                "UPDATE memories SET importance = MAX(importance, 0.6)"
                f" WHERE access_count >= 3 AND memory_id IN ({marks})",
                ids,
            )
            return cursor.rowcount

    def archive_memories(self, memory_ids, at: str | None = None) -> int:
        ids = [item for item in memory_ids if item]
        if not ids:
            return 0
        marks = ",".join("?" * len(ids))
        with self.connect() as db:
            cursor = db.execute(
                f"UPDATE memories SET status = 'archived', updated_at = ? WHERE memory_id IN ({marks})",
                [at or now_iso(), *ids],
            )
            return cursor.rowcount

    def stale_memories(self, cutoff: str, max_importance: float) -> list[str]:
        with self.connect() as db:
            rows = db.execute(
                "SELECT memory_id FROM memories WHERE status = 'active' AND importance < ?"
                " AND COALESCE(last_recalled_at, updated_at) < ?",
                (max_importance, cutoff),
            ).fetchall()
            return [row["memory_id"] for row in rows]

    def active_memories(self, limit: int = 50) -> list[dict]:
        """按最近更新列出仍在生效的记忆，供「我记住了什么」使用。"""
        with self.connect() as db:
            rows = db.execute(
                "SELECT memory_id, kind, subject, content, importance, updated_at"
                " FROM memories WHERE status = 'active' ORDER BY updated_at DESC LIMIT ?",
                (max(1, limit),),
            ).fetchall()
            return [dict(row) for row in rows]

    def clear_personal_memory(self) -> None:
        """与后台提炼的落库阶段互斥，提交成功后作废旧批次。"""
        with self.memory_lock:
            with self.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                for table in ("memory_events", "event_entities", "memory_candidates", "extract_jobs",
                              "retrieval_traces", "turns_fts", "events_fts", "memories_fts",
                              "memories", "events", "entities", "turns"):
                    db.execute(f"DELETE FROM {table}")
                for table in ("vec_events", "vec_memories"):
                    if db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (table,)).fetchone():
                        db.execute(f"DELETE FROM {table}")
                db.execute("DELETE FROM sources WHERE ref_type IN ('memory','event','turn','candidate')")
                db.execute("DELETE FROM index_map WHERE object_type IN ('memory','event')")
                db.execute("DELETE FROM index_jobs WHERE kind IN ('memory','event')")
                db.execute("DELETE FROM settings WHERE key LIKE 'digest.%'")
            self.memory_generation += 1

    def forget_memory(self, memory_id: str) -> bool:
        """彻底忘记一条记忆：正文、检索索引、来源和经历关联一起删。"""
        with self.connect() as db:
            cursor = db.execute("DELETE FROM memories WHERE memory_id = ?", (memory_id,))
            if not cursor.rowcount:
                return False
            db.execute("DELETE FROM memories_fts WHERE memory_id = ?", (memory_id,))
            db.execute("DELETE FROM memory_events WHERE memory_id = ?", (memory_id,))
            db.execute("DELETE FROM sources WHERE ref_id = ? AND ref_type = 'memory'", (memory_id,))
            return True

    def forget_event(self, event_id: str) -> bool:
        """忘记一条经历；挂在它上面的记忆保留，只是少一条经历的佐证。"""
        with self.connect() as db:
            cursor = db.execute("DELETE FROM events WHERE event_id = ?", (event_id,))
            if not cursor.rowcount:
                return False
            db.execute("DELETE FROM events_fts WHERE event_id = ?", (event_id,))
            db.execute("DELETE FROM memory_events WHERE event_id = ?", (event_id,))
            db.execute("DELETE FROM sources WHERE ref_id = ? AND ref_type = 'event'", (event_id,))
            return True

    def link_memory_events(self, memory_id: str, event_ids, weight: float = 1.0) -> None:
        """把一条记忆挂到它产生的经历上；重复关联只更新权重。"""
        if not event_ids:
            return
        with self.connect() as db:
            for event_id in event_ids:
                db.execute(
                    "INSERT OR REPLACE INTO memory_events (memory_id, event_id, weight) VALUES (?,?,?)",
                    (memory_id, event_id, float(weight)),
                )

    def events_for_memory(self, memory_id: str, limit: int = 2) -> list[dict]:
        with self.connect() as db:
            rows = db.execute(
                "SELECT e.event_id, e.title, e.summary, e.event_time, e.importance, me.weight"
                " FROM memory_events me JOIN events e ON e.event_id = me.event_id"
                " WHERE me.memory_id = ? AND e.status = 'active'"
                " ORDER BY me.weight DESC, e.event_time DESC LIMIT ?",
                (memory_id, max(1, limit)),
            ).fetchall()
            return [dict(row) for row in rows]

    def memories_for_event(self, event_id: str, limit: int = 2) -> list[dict]:
        with self.connect() as db:
            rows = db.execute(
                "SELECT m.memory_id, m.kind, m.subject, m.content, m.importance"
                " FROM memory_events me JOIN memories m ON m.memory_id = me.memory_id"
                " WHERE me.event_id = ? AND m.status = 'active'"
                " ORDER BY me.weight DESC LIMIT ?",
                (event_id, max(1, limit)),
            ).fetchall()
            return [dict(row) for row in rows]

    def search_events_fts(self, query: str, limit: int = 5) -> list[dict]:
        expression = _fts_expression(query)
        if not expression:
            return []
        with self.connect() as db:
            rows = db.execute(
                "SELECT e.event_id, e.title, e.summary, e.event_time, e.importance"
                " FROM events_fts f JOIN events e ON e.event_id = f.event_id"
                " WHERE events_fts MATCH ? AND e.status = 'active'"
                " ORDER BY bm25(events_fts) LIMIT ?",
                (expression, max(1, limit)),
            ).fetchall()
            return [dict(row) for row in rows]

    def _put_sources(self, db, ref_id: str, ref_type: str, sources):
        for source in sources:
            db.execute(
                "INSERT OR IGNORE INTO sources (ref_id,ref_type,source_type,source_id,quote) VALUES (?,?,?,?,?)",
                (ref_id, ref_type, source.source_type, source.source_id, source.quote),
            )

    # ---- 观测 ----

    def counts(self) -> dict[str, int]:
        with self.connect() as db:
            return {table: db.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()["n"] for table in TABLES}

    # ---- 候选与索引任务 ----

    def put_candidate(self, candidate: dict):
        with self.connect() as db:
            db.execute(
                "INSERT OR REPLACE INTO memory_candidates (candidate_id, session_id, memory_type, subject,"
                " content, quote, turn_id, importance, durability, explicitness, operation, status, score,"
                " reason, created_at, decided_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (candidate["candidate_id"], candidate["session_id"], candidate["memory_type"],
                 candidate["subject"], candidate["content"], candidate["quote"], candidate["turn_id"],
                 candidate["importance"], candidate["durability"], candidate["explicitness"],
                 candidate["operation"], candidate["status"], candidate["score"], candidate["reason"],
                 candidate["created_at"], candidate.get("decided_at")),
            )

    def decide_candidate(self, candidate_id: str, status: str, score: float, reason: str):
        with self.connect() as db:
            db.execute(
                "UPDATE memory_candidates SET status=?, score=?, reason=?, decided_at=? WHERE candidate_id=?",
                (status, score, reason, now_iso(), candidate_id),
            )

    def candidates(self, status: str | None = None) -> list[dict]:
        sql = "SELECT * FROM memory_candidates"
        params: tuple = ()
        if status:
            sql += " WHERE status=?"
            params = (status,)
        sql += " ORDER BY created_at"
        with self.connect() as db:
            return [dict(row) for row in db.execute(sql, params)]

    def count_candidates(self) -> dict[str, int]:
        with self.connect() as db:
            rows = db.execute("SELECT status, COUNT(*) AS n FROM memory_candidates GROUP BY status").fetchall()
        return {row["status"]: row["n"] for row in rows}

    def enqueue_job(self, kind: str, object_id: str) -> str:
        job_id = f"{kind}-{object_id}"
        with self.connect() as db:
            db.execute(
                "INSERT INTO index_jobs (job_id, kind, object_id, state, attempts, created_at, updated_at)"
                " VALUES (?,?,?,'pending',0,?,?)"
                " ON CONFLICT(job_id) DO UPDATE SET state='pending', attempts=0, updated_at=excluded.updated_at",
                (job_id, kind, object_id, now_iso(), now_iso()),
            )
        return job_id

    def jobs(self, state: str = "pending", limit: int = 20) -> list[dict]:
        with self.connect() as db:
            rows = db.execute(
                "SELECT * FROM index_jobs WHERE state=? ORDER BY created_at LIMIT ?", (state, limit)
            ).fetchall()
        return [dict(row) for row in rows]

    def finish_job(self, job_id: str, ok: bool):
        with self.connect() as db:
            row = db.execute("SELECT attempts FROM index_jobs WHERE job_id=?", (job_id,)).fetchone()
            attempts = (row["attempts"] if row else 0) + 1
            state = "done" if ok else ("failed" if attempts >= 3 else "pending")
            db.execute(
                "UPDATE index_jobs SET state=?, attempts=?, updated_at=? WHERE job_id=?",
                (state, attempts, now_iso(), job_id),
            )

    def dump_settings(self) -> dict[str, str]:
        with self.connect() as db:
            return {row["key"]: row["value"] for row in db.execute("SELECT * FROM settings")}

    def close(self):
        self.vec_mode = None
