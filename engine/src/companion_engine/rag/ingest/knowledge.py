"""知识包同步：一个目录就是一个游戏的知识包。

    knowledge/<game_id>/pack.json
    knowledge/<game_id>/**/*.md

同步是幂等的：文件内容没变就跳过，变了整篇替换，文件删了对应文档一起删。
"""

import json
from pathlib import Path

from ..store import RagStore, fingerprint, now_iso
from .documents import PARSE_VERSION, parse_markdown

PACK_FILE = "pack.json"
SUFFIXES = {".md", ".txt"}


def load_pack(pack_dir: Path) -> dict:
    path = Path(pack_dir) / PACK_FILE
    data = json.loads(path.read_text(encoding="utf-8"))
    if not data.get("game_id"):
        raise ValueError(f"{path} 缺少 game_id")
    return data


def pack_files(pack_dir: Path) -> list[Path]:
    root = Path(pack_dir)
    files = [
        path for path in root.rglob("*")
        if path.is_file() and path.suffix.lower() in SUFFIXES
    ]
    return sorted(files)


def pack_fingerprint(text: str, pack: dict) -> str:
    """正文、包元数据和解析版本任一变化都要重新入库。"""
    metadata = json.dumps({
        "version": pack.get("version", ""),
        "aliases": pack.get("aliases", []),
        "entities": pack.get("entities", []),
        "sources": pack.get("sources", []),
        "parse_version": PARSE_VERSION,
    }, ensure_ascii=False, sort_keys=True)
    return fingerprint(text, metadata)


def sync_pack(store: RagStore, pack_dir: Path) -> dict[str, int]:
    pack_dir = Path(pack_dir)
    pack = load_pack(pack_dir)
    game_id = pack["game_id"]
    existing = {row["source"]: row for row in store.documents_for_game(game_id)}
    stats = {"added": 0, "updated": 0, "skipped": 0, "removed": 0, "chunks": 0}
    seen: set[str] = set()

    for path in pack_files(pack_dir):
        rel = path.relative_to(pack_dir).as_posix()
        seen.add(rel)
        text = path.read_text(encoding="utf-8")
        digest = pack_fingerprint(text, pack)
        if rel in existing and existing[rel]["source_hash"] == digest:
            stats["skipped"] += 1
            continue
        is_new = rel not in existing
        document, chunks = parse_markdown(
            text,
            game_id=game_id,
            rel_path=rel,
            title=path.stem,
            source=rel,
            version=str(pack.get("version", "")),
            extra={
                "pack_version": pack.get("version", ""),
                "aliases": pack.get("aliases", []),
                "entities": pack.get("entities", []),
                "license_note": pack.get("license_note", ""),
            },
            source_hash=digest,
        )
        store.put_document(document, chunks)
        stats["added" if is_new else "updated"] += 1
        stats["chunks"] += len(chunks)

    for rel, row in existing.items():
        if rel not in seen:
            store.delete_document(row["document_id"])
            stats["removed"] += 1

    store.set_setting(f"pack_synced:{game_id}", now_iso())
    return stats


def purge_game(store: RagStore, game_id: str) -> int:
    rows = store.documents_for_game(game_id)
    for row in rows:
        store.delete_document(row["document_id"])
    return len(rows)
