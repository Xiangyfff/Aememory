"""命令行查看与忘记个人记忆。

``python -m companion_engine.rag.memory_admin --db <rag.sqlite3> list``
``python -m companion_engine.rag.memory_admin --db <rag.sqlite3> forget m-xxxx``
"""

from __future__ import annotations

import argparse
from pathlib import Path

from .store import RagStore


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="memory-admin")
    parser.add_argument("--db", type=Path, required=True, help="rag.sqlite3 路径")
    sub = parser.add_subparsers(dest="command", required=True)
    listing = sub.add_parser("list", help="列出仍在生效的记忆")
    listing.add_argument("--limit", type=int, default=30)
    forget = sub.add_parser("forget", help="忘记一条记忆或经历")
    forget.add_argument("memory_id", help="m- 开头的记忆 id，或 e- 开头的事件 id")
    args = parser.parse_args(argv)

    store = RagStore(args.db)
    store.migrate()
    if args.command == "list":
        rows = store.active_memories(limit=args.limit)
        if not rows:
            print("（没有记住的东西）")
            return 0
        for row in rows:
            print(f"{row['memory_id']}  [{row['kind']}] {row['subject']}：{row['content']}")
        return 0

    target = args.memory_id
    if target.startswith("e-"):
        removed = store.forget_event(target)
        label = "经历"
    else:
        removed = store.forget_memory(target)
        label = "记忆"
    print(f"已忘记{label} {target}" if removed else f"没有找到{label} {target}")
    return 0 if removed else 1


if __name__ == "__main__":
    raise SystemExit(main())
