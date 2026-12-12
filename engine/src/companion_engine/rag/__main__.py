"""RAG 维护命令行：同步知识包、体检、去重、过期清理。

用法：
    python -m companion_engine.rag sync --pack knowledge/generic --db data/knowledge.sqlite3
    python -m companion_engine.rag health --db data/rag.sqlite3
    python -m companion_engine.rag merge --db data/rag.sqlite3
    python -m companion_engine.rag expire --db data/rag.sqlite3
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .maintenance import expire_memories, health, merge_duplicates
from .store import RagStore


def build(args) -> RagStore:
    store = RagStore(Path(args.db))
    store.migrate()
    return store


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="companion_engine.rag")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("sync", "health", "merge", "expire"):
        item = sub.add_parser(name)
        item.add_argument("--db", default="data/knowledge.sqlite3" if name == "sync" else "data/rag.sqlite3")
        if name == "sync":
            item.add_argument("--pack", required=True)
    args = parser.parse_args(argv)
    store = build(args)
    if args.command == "sync":
        from .ingest.knowledge import sync_pack

        result = sync_pack(store, Path(args.pack))
    elif args.command == "health":
        result = health(store)
    elif args.command == "merge":
        result = merge_duplicates(store)
    else:
        result = {"expired": expire_memories(store)}
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
