"""SQLite gallery for a small, versioned collection of character views."""

import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from ..providers.vision_encoder import DIMENSION, unit_vector
from ..sqlite_vectors import load_sqlite_vec

SAMPLE_TYPES = ("overworld", "detail", "illustration")
MAX_SAMPLES = 1000


@dataclass(frozen=True, slots=True)
class VisualSample:
    appearance: str
    character: str
    kind: str
    view: str
    source: str
    digest: str
    vector: np.ndarray


@dataclass(frozen=True, slots=True)
class CharacterMatch:
    character: str
    score: float


@dataclass(frozen=True, slots=True)
class MatchThresholds:
    score: float
    margin: float
    narrow_score: float | None = None

    def __post_init__(self):
        if not (-1 <= self.score < 1 and 0 < self.margin <= 2):
            raise ValueError("Invalid character match thresholds")
        if self.narrow_score is not None and not self.score <= self.narrow_score < 1:
            raise ValueError("Invalid narrow-view threshold")

    def accept(self, matches: list[CharacterMatch], *, narrow: bool = False) -> CharacterMatch | None:
        threshold = self.narrow_score if narrow else self.score
        if threshold is not None and len(matches) >= 2 and matches[0].score >= threshold:
            if matches[0].score - matches[1].score >= self.margin:
                return matches[0]
        return None

    def accept_views(self, wide: list[CharacterMatch], narrow: list[CharacterMatch]) -> CharacterMatch | None:
        match = self.accept(wide)
        distant_match = self.accept(narrow, narrow=True)
        if match and distant_match and match.character != distant_match.character:
            return None
        return match or distant_match


def write_index(path: Path, samples: list[VisualSample], version: str,
                types: tuple[str, ...], thresholds: MatchThresholds | None) -> None:
    active = [sample for sample in samples if sample.kind in types]
    if (len({sample.character for sample in active}) < 2
            or not 0 < len(samples) <= MAX_SAMPLES):
        raise ValueError("Provide 2 or more searchable characters and at most 1000 samples")
    path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="gallery-", dir=path.parent) as staging:
        draft = Path(staging) / "vision.sqlite3"
        with closing(sqlite3.connect(draft)) as db, db:
            db.executescript("""
                CREATE TABLE gallery (
                    version TEXT, sample_count INTEGER, min_score REAL, min_margin REAL, vec INTEGER,
                    narrow_score REAL
                );
                CREATE TABLE samples (
                    id INTEGER PRIMARY KEY, appearance TEXT, character TEXT, kind TEXT, view TEXT,
                    source TEXT, digest TEXT UNIQUE, active INTEGER, embedding BLOB
                );
            """)
            has_vec = load_sqlite_vec(db)
            if has_vec:
                db.execute(f"CREATE VIRTUAL TABLE sample_vec USING vec0(embedding float[{DIMENSION}] distance_metric=cosine)")
            for sample in samples:
                payload = unit_vector(sample.vector).astype("<f4", copy=False).tobytes()
                enabled = sample.kind in types
                row = db.execute(
                    "INSERT INTO samples(appearance, character, kind, view, source, digest, active, embedding)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (sample.appearance, sample.character, sample.kind, sample.view, sample.source,
                     sample.digest, enabled, payload),
                )
                if enabled and has_vec:
                    db.execute("INSERT INTO sample_vec(rowid, embedding) VALUES (?, ?)", (row.lastrowid, payload))
            db.execute("INSERT INTO gallery VALUES (?, ?, ?, ?, ?, ?)",
                       (version, len(active), thresholds.score if thresholds else None,
                        thresholds.margin if thresholds else None, has_vec,
                        thresholds.narrow_score if thresholds else None))
        draft.replace(path)


class VisualIndex:
    def __init__(self, path: Path):
        self.uri = path.resolve().as_uri() + "?mode=ro"

    def sample_digests(self) -> set[str]:
        with closing(sqlite3.connect(self.uri, uri=True)) as db:
            return {digest for (digest,) in db.execute("SELECT digest FROM samples")}

    def search(self, vector: np.ndarray, version: str) -> tuple[list[CharacterMatch], MatchThresholds | None]:
        (matches,), thresholds = self.search_batch([vector], version)
        return matches, thresholds

    def search_batch(self, vectors: list[np.ndarray], version: str) -> tuple[list[list[CharacterMatch]], MatchThresholds | None]:
        with closing(sqlite3.connect(self.uri, uri=True, timeout=0.1)) as db:
            db.execute("BEGIN")
            metadata = db.execute("SELECT * FROM gallery").fetchone()
            if metadata is None or metadata[0] != version:
                raise ValueError("The character index does not match the encoder")
            _, count, score, margin, has_vec = metadata[:5]
            if not 0 < count <= MAX_SAMPLES:
                raise ValueError("Invalid character index size")
            loaded = has_vec and load_sqlite_vec(db)
            results = [self._search(db, unit_vector(vector), count, loaded) for vector in vectors]
        narrow_score = metadata[5] if len(metadata) > 5 else None
        thresholds = MatchThresholds(score, margin, narrow_score) if score is not None else None
        return results, thresholds

    @staticmethod
    def _search(db: sqlite3.Connection, query: np.ndarray, count: int, loaded: bool) -> list[CharacterMatch]:
        if loaded:
            # Include every active sample so the runner-up is a distinct character,
            # even when one character has many near-duplicate views.
            rows = db.execute(
                "WITH neighbors AS MATERIALIZED ("
                " SELECT rowid, distance FROM sample_vec WHERE embedding MATCH ? AND k = ?"
                ") SELECT s.character, 1.0 - n.distance FROM neighbors AS n"
                " JOIN samples AS s ON s.id = n.rowid",
                (query.astype("<f4", copy=False).tobytes(), count),
            ).fetchall()
        else:
            rows = [
                (name, float(np.frombuffer(blob, dtype="<f4") @ query))
                for name, blob in db.execute("SELECT character, embedding FROM samples WHERE active = 1")
            ]
        best: dict[str, float] = {}
        for name, similarity in rows:
            best[name] = max(best.get(name, -1.0), min(float(similarity), 1.0))
        return [CharacterMatch(name, score) for name, score in sorted(best.items(), key=lambda row: (-row[1], row[0]))]
