"""Load sqlite-vec on a single connection, with an optional fallback."""

import sqlite3


def load_sqlite_vec(db: sqlite3.Connection) -> bool:
    try:
        import sqlite_vec

        db.enable_load_extension(True)
        try:
            sqlite_vec.load(db)
        finally:
            db.enable_load_extension(False)
        return True
    except (ImportError, AttributeError, OSError, sqlite3.Error):
        return False
