import sqlite3
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path

from ..providers.embeddings import Embedder, INDEX_VERSION
from .ranking import rank_candidates
from .query import FILLER, MEMORY_CUE, QUERY_FILLER, TOKEN

@dataclass(frozen=True)
class Entry:
    id: str
    kind: str
    summary: str
    title: str = ""
    version: str = ""
    source: str = ""
    aliases: str = ""
    updated_at: str = ""
    event_date: str = ""
    created_at: str = ""
    remind: bool = False

    @property
    def text(self):
        return " ".join(part for part in (self.title, self.summary, self.aliases) if part)



class Index:
    def __init__(self, path: Path, embedder: Embedder):
        self.path = path
        self.embedder = embedder

    @contextmanager
    def connect(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=2)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA secure_delete=ON")
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            db.execute("""CREATE TABLE IF NOT EXISTS entries (
                id TEXT PRIMARY KEY, kind TEXT, summary TEXT, title TEXT, version TEXT, source TEXT,
                aliases TEXT, updated_at TEXT, event_date TEXT, created_at TEXT, vector BLOB, model TEXT,
                remind INTEGER NOT NULL DEFAULT 0)""")
            columns = {row[1] for row in db.execute("PRAGMA table_info(entries)")}
            if "created_at" not in columns:
                db.execute("ALTER TABLE entries ADD COLUMN created_at TEXT NOT NULL DEFAULT ''")
            if "remind" not in columns:
                db.execute("ALTER TABLE entries ADD COLUMN remind INTEGER NOT NULL DEFAULT 0")
            db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS words USING fts5(id UNINDEXED, text, tokenize='trigram')")
            yield db

    @staticmethod
    def setting(db, key):
        row = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row[0] if row else None

    @staticmethod
    def set_setting(db, key, value):
        db.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (key, value))

    @staticmethod
    def entry(row):
        return Entry(**{key: bool(row[key]) if key == "remind" else row[key] for key in Entry.__dataclass_fields__})

    @staticmethod
    def put(db, entry):
        db.execute("""INSERT OR REPLACE INTO entries
                   (id,kind,summary,title,version,source,aliases,updated_at,event_date,created_at,remind,vector,model)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,NULL,NULL)""", tuple(vars(entry).values()))
        db.execute("DELETE FROM words WHERE id=?", (entry.id,))
        db.execute("INSERT INTO words VALUES (?,?)", (entry.id, entry.text.casefold()))

    def backfill(self, rows, personal):
        for row in rows[:16]:
            entry = self.entry(row)
            vector = self.embedder.vector(entry.text)
            if vector is None:
                break
            blob = vector.tobytes()
            with self.connect() as db:
                if personal and self.setting(db, "enabled") != "1":
                    return
                db.execute(
                    """UPDATE entries SET vector=?,model=? WHERE id=? AND updated_at=? AND summary=?
                       AND title=? AND aliases=?""",
                    (blob, INDEX_VERSION, entry.id, entry.updated_at, entry.summary, entry.title, entry.aliases),
                )

    def search(self, query, query_vector, personal=False, event_date=None, kind=None):
        with self.connect() as db:
            if personal and self.setting(db, "enabled") != "1":
                return []
            rows = db.execute("SELECT * FROM entries").fetchall()
        if not rows:
            return []
        if query_vector is not None:
            pending = [row for row in rows if row["model"] != INDEX_VERSION]
            if pending:
                self.backfill(pending, personal)
        with self.connect() as db:
            if personal and self.setting(db, "enabled") != "1":
                return []
            rows = {row["id"]: row for row in db.execute("SELECT * FROM entries")
                    if (event_date is None or (row["event_date"] or row["created_at"][:10]) == event_date)
                    and (kind is None or row["kind"] == kind)}
            minimum_score = 0.50 if personal and MEMORY_CUE.search(query) else 0.58 if personal else 0.54
            return self.rank(db, rows, query, query_vector, minimum_score, kind == "follow_up")

    def rank(self, db, rows, query, query_vector, minimum_score, structured):
        words = TOKEN.findall(QUERY_FILLER.sub(" ", query.casefold()))
        phrase = dict.fromkeys(part[i:i + 3] for part in words for i in range(len(part) - 2))
        short = {part[i:i + 2] for part in words for i in range(len(part) - 1)} - FILLER
        terms = list(phrase)[:48]
        fts = '" OR "'.join(terms)
        lexical = {}
        if fts:
            lexical = {row["id"]: -row["score"] for row in db.execute(
                "SELECT id, bm25(words) AS score FROM words WHERE words MATCH ?", (f'"{fts}"',)
            ) if row["id"] in rows}
        keys = rank_candidates(rows, query, query_vector, minimum_score, structured, lexical, short)
        return [self.entry(rows[key]) for key in keys]
