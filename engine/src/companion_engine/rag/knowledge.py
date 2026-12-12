"""游戏知识库入口：独立 SQLite 文件与本地资料包同步。

个人记忆继续使用 ``rag.sqlite3``；这里只碰 ``knowledge.sqlite3``。
知识包路径默认从仓库位置推导，不依赖启动时的当前目录。
"""

from __future__ import annotations

from pathlib import Path

from .ingest.knowledge import load_pack, purge_game, sync_pack
from .store import RagStore

DB_NAME = "knowledge.sqlite3"
PACK_NAME = "generic"
REPO_ROOT = Path(__file__).resolve().parents[4]
DEFAULT_PACK_DIR = REPO_ROOT / "knowledge" / PACK_NAME


def open_store(directory: Path) -> RagStore:
    store = RagStore(Path(directory) / DB_NAME)
    store.migrate()
    return store


def default_pack_dir() -> Path:
    return DEFAULT_PACK_DIR


def sync(store: RagStore, pack_dir: Path | None = None) -> dict[str, int]:
    return sync_pack(store, Path(pack_dir) if pack_dir is not None else DEFAULT_PACK_DIR)


def purge(store: RagStore, game_id: str = PACK_NAME) -> int:
    return purge_game(store, game_id)


__all__ = ["DB_NAME", "DEFAULT_PACK_DIR", "default_pack_dir", "load_pack", "open_store", "purge", "sync"]
