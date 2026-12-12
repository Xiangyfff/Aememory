"""RAG 数据对象（V1.0）。

只放不可变数据类，不放逻辑；逻辑在 store/ingest/search 里。
"""

from dataclasses import dataclass

SCHEMA_VERSION = 1
EMBEDDING_DIM = 512  # BAAI/bge-small-zh-v1.5


@dataclass(frozen=True)
class Document:
    document_id: str
    game_id: str
    title: str
    source: str
    source_hash: str
    version: str = ""
    kind: str = "guide"
    created_at: str = ""
    updated_at: str = ""


@dataclass(frozen=True)
class Chunk:
    chunk_id: str
    document_id: str
    game_id: str
    ord: int
    content: str
    heading: str = ""
    parent_id: str | None = None
    token_count: int = 0
    metadata: str = "{}"


@dataclass(frozen=True)
class Turn:
    turn_id: str
    session_id: str
    ord: int
    role: str
    content: str
    ts: str
    scene: str = ""
    meta: str = "{}"


@dataclass(frozen=True)
class EventRecord:
    event_id: str
    title: str
    summary: str
    event_time: str
    session_id: str
    status: str = "active"
    confidence: float = 0.8
    importance: float = 0.5
    superseded_by: str | None = None
    created_at: str = ""
    updated_at: str = ""


@dataclass(frozen=True)
class MemoryRecord:
    memory_id: str
    kind: str
    content: str
    valid_from: str
    subject: str = ""
    valid_until: str | None = None
    confidence: float = 0.8
    importance: float = 0.5
    status: str = "active"
    superseded_by: str | None = None
    created_at: str = ""
    updated_at: str = ""


@dataclass(frozen=True)
class Source:
    ref_id: str
    ref_type: str
    source_type: str
    source_id: str
    quote: str = ""


@dataclass(frozen=True)
class Evidence:
    content: str
    source_type: str
    source_id: str
    title: str
    score: float
    timestamp: str | None = None
    detail_ref: str | None = None
    status: str = "active"
    # 知识条目的可点击来源；只有真正命中的片段才会填写，模型输出不参与拼装。
    source_url: str | None = None
    entry_name: str = ""
    revision: str = ""
    version: str = ""
    checked_at: str = ""


@dataclass(frozen=True)
class SearchRequest:
    query: str
    scope: tuple[str, ...] = ("knowledge", "event", "memory", "conversation")
    limit: int = 8
    now: str | None = None
    filters: dict | None = None
    include_history: bool = False


@dataclass(frozen=True)
class TraceRecord:
    trace_id: str
    ts: str
    session_id: str
    turn_id: str
    query: str
    query_type: str
    scope: str
    candidates: str
    selected: str
    latency_ms: int
    outcome: str = "ok"
