import hashlib
import re
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path
from uuid import uuid4

from ..providers.embeddings import Embedder
from .index import Entry, Index
from .query import FOLLOW_UP, GAME_CUE, MEMORY_CUE, NOTE

def parse_knowledge(markdown: str) -> list[Entry]:
    entries = []
    for block in re.split(r"^## ", markdown, flags=re.MULTILINE)[1:]:
        heading, version, source, aliases, summary = block.strip().split("\n", 4)
        key, title = (part.strip() for part in heading.split("|", 1))
        if not re.fullmatch(r"[a-z0-9-]+", key) or not title or not summary.strip():
            raise ValueError("Invalid knowledge section")
        if not re.fullmatch(r"来源： (https://[^\s]+)", source):
            raise ValueError("Invalid knowledge source")
        if not version.startswith("版本： ") or not aliases.startswith("别名： "):
            raise ValueError("Missing knowledge metadata")
        entries.append(Entry(key, "guide", summary.strip(), title, version[4:], source[4:], aliases[4:]))
    if not entries or len({entry.id for entry in entries}) != len(entries):
        raise ValueError("Empty or duplicate knowledge entries")
    return entries



class Rag:
    def __init__(self, directory: Path, knowledge: Path, embedder=None):
        self.embedder = embedder if embedder is not None else Embedder(directory / "models")
        self.memory = Index(directory / "memory.sqlite3", self.embedder)
        self.game = Index(directory / "knowledge" / "generic.sqlite3", self.embedder)
        self.knowledge = knowledge

    def sync_knowledge(self):
        markdown = self.knowledge.read_text(encoding="utf-8")
        fingerprint = hashlib.sha256(markdown.encode()).hexdigest()
        with self.game.connect() as db:
            if self.game.setting(db, "source_hash") == fingerprint:
                return
            entries = parse_knowledge(markdown)
            db.execute("DELETE FROM words")
            db.execute("DELETE FROM entries")
            for entry in entries:
                self.game.put(db, entry)
            self.game.set_setting(db, "source_hash", fingerprint)

    def memory_state(self, enabled=None):
        with self.memory.connect() as db:
            if enabled is not None:
                self.memory.set_setting(db, "enabled", "1" if enabled else "0")
            active = self.memory.setting(db, "enabled") == "1"
            rows = db.execute("SELECT * FROM entries ORDER BY updated_at DESC").fetchall() if active else []
            return {"enabled": active, "entries": [vars(self.memory.entry(row)) for row in rows]}

    def save(self, key, kind, summary, event_date=None, remind=False):
        now = datetime.now().astimezone()
        with self.memory.connect() as db:
            self.require_memory(db)
            existing = db.execute("SELECT created_at FROM entries WHERE id=?", (key,)).fetchone() if key else None
            if key and not existing:
                raise KeyError(key)
            entry = Entry(key or str(uuid4()), kind, summary, updated_at=now.isoformat(),
                          event_date=event_date or "", created_at=existing[0] if existing else now.isoformat(),
                          remind=bool(remind and kind == "follow_up"))
            self.memory.put(db, entry)
        return entry

    def reminder(self, key):
        with self.memory.connect() as db:
            if self.setting_is_off(db):
                return None
            row = db.execute("SELECT summary FROM entries WHERE id=? AND kind='follow_up' AND remind=1", (key,)).fetchone()
            return row["summary"] if row else None

    def index_memory(self, key):
        try:
            with self.memory.connect() as db:
                if self.memory.setting(db, "enabled") != "1":
                    return
                rows = db.execute("SELECT * FROM entries WHERE id=? AND model IS NULL", (key,)).fetchall()
            self.memory.backfill(rows, personal=True)
        except (OSError, sqlite3.Error):
            pass

    def delete(self, key):
        with self.memory.connect() as db:
            self.require_memory(db)
            db.execute("DELETE FROM words WHERE id=?", (key,))
            db.execute("DELETE FROM entries WHERE id=?", (key,))

    def current_memories(self, memories):
        if not memories:
            return []
        with self.memory.connect() as db:
            if self.setting_is_off(db):
                return []
            return [entry for entry in memories if db.execute(
                "SELECT 1 FROM entries WHERE id=? AND updated_at=?", (entry.id, entry.updated_at)
            ).fetchone()]

    def setting_is_off(self, db):
        return self.memory.setting(db, "enabled") != "1"

    def require_memory(self, db):
        if self.setting_is_off(db):
            raise PermissionError("Memory is off")

    def retrieve(self, question, history, game_context, include_knowledge=True):
        previous = history[-1][0] if history else ""
        follow_up = bool(FOLLOW_UP.search(question))
        game_query = game_context or GAME_CUE.search(question) or (follow_up and GAME_CUE.search(previous))
        with self.memory.connect() as db:
            use_memory = self.memory.setting(db, "enabled") == "1"
        if not (game_query or use_memory) or NOTE.match(question):
            return [], [], bool(MEMORY_CUE.search(question))
        query = f"{question} {previous[:100]}" if follow_up and previous else question
        vector = self.embedder.vector(query, query=True)
        event_date = None
        if use_memory and ("昨天" in question or "前天" in question):
            days = 1 if "昨天" in question else 2
            event_date = (date.today() - timedelta(days=days)).isoformat()
        memory_kind = "follow_up" if use_memory and "下次" in question and MEMORY_CUE.search(question) else None
        memories = self.memory.search(query, vector, personal=True, event_date=event_date, kind=memory_kind) if use_memory else []
        guides = []
        if game_query and include_knowledge:
            try:
                self.sync_knowledge()
            except (OSError, ValueError):
                # The transaction preserves the previous valid catalog if the source cannot be parsed.
                pass
            guides = self.game.search(query, vector)
        return self.current_memories(memories), guides, bool(MEMORY_CUE.search(question))
