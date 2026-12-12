"""检索：知识 FTS、向量索引与 RRF 混合。"""

import json
import sqlite3

from .models import Evidence
from .store import RagStore

VECTOR_MIN_SCORE = 0.45


def _metadata(hit: dict) -> dict:
    raw = hit.get("metadata")
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _matched_entry(hit: dict, query: str) -> str | None:
    meta = _metadata(hit)
    names = [meta.get("entry_name"), meta.get("title"), *(meta.get("aliases") or [])]
    text = query.casefold()
    if any(name and str(name).casefold() in text for name in names):
        return meta.get("entry_name") or hit["heading"]
    return None


def _lexical_rank(hits: list[dict], query: str) -> list[dict]:
    """多个实体同时命中时，各保留一个首选片段再补同一实体的细节。"""
    first_by_entry: dict[str, dict] = {}
    extra_named: list[dict] = []
    other: list[dict] = []
    for hit in hits:
        entry = _matched_entry(hit, query)
        if entry is None:
            other.append(hit)
        elif entry in first_by_entry:
            extra_named.append(hit)
        else:
            first_by_entry[entry] = hit
    return [*first_by_entry.values(), *extra_named, *other]


def _keyword_candidates(store: RagStore, query: str, game_id: str | None, limit: int,
                        categories: tuple[str, ...] | None = None) -> list[dict]:
    hits = store.search_chunks_fts(query, game_id=game_id, limit=limit, categories=categories)
    return _lexical_rank(hits, query)[:limit]


def _evidence(hit: dict, score: float) -> Evidence:
    meta = _metadata(hit)
    return Evidence(
        content=hit["content"][:400],
        source_type="knowledge",
        source_id=hit["chunk_id"],
        title=hit["heading"],
        score=round(float(score), 4),
        detail_ref=hit["chunk_id"],
        source_url=str(meta.get("source_url") or "") or None,
        entry_name=str(meta.get("entry_name") or ""),
        revision=str(meta.get("revision") or ""),
        version=str(meta.get("version") or ""),
        checked_at=str(meta.get("checked_at") or ""),
    )


def search_knowledge(store: RagStore, query: str, game_id: str | None = None, limit: int = 5) -> list[Evidence]:
    hits = _keyword_candidates(store, query, game_id, limit * 2)[:limit]
    results = []
    for hit in hits:
        weight = abs(float(hit["score"]))
        results.append(_evidence(hit, weight / (1.0 + weight)))
    return results


def search_hybrid(store: RagStore, embedder, query: str, game_id: str | None = None,
                  limit: int = 5, k: int = 60, trace: dict | None = None,
                  *, categories: tuple[str, ...] | None = None) -> list[Evidence]:
    """BM25 与向量按 RRF 融合；embedder/向量不可用时退化为纯 BM25。

    ``trace`` 由调用方传入时写入实际使用的检索路径，供诊断区分
    keyword / dual / vector / empty。
    """
    trace = trace if trace is not None else {}
    keyword_hits = _keyword_candidates(store, query, game_id, limit * 2, categories)
    fused: dict[str, dict] = {}
    for rank, hit in enumerate(keyword_hits):
        fused.setdefault(hit["chunk_id"], {"hit": hit, "score": 0.0})
        fused[hit["chunk_id"]]["score"] += 1.0 / (k + rank + 1)

    vector = None
    vector_items: list[dict] = []
    error = ""
    if embedder is not None:
        try:
            vector = embedder.vector(query, query=True)
            if vector is not None:
                if categories is None:
                    vector_items = store.search_vector("chunk", vector, limit=limit * 2)
                else:
                    vector_items = store.search_chunk_vectors(
                        vector, game_id=game_id, categories=categories, limit=limit * 2,
                    )
        except (OSError, RuntimeError, ValueError, TypeError, sqlite3.Error) as exc:
            # 向量路径失败不拖垮关键词结果。
            error = type(exc).__name__
            vector = None
            vector_items = []

    vector_used = 0
    for rank, item in enumerate(vector_items):
        chunk_id = item["object_id"]
        if chunk_id not in fused:
            # 只有关键词没命中、且向量相似度过低时不把最近邻硬塞给模型。
            if float(item.get("score") or 0.0) < VECTOR_MIN_SCORE:
                continue
            hit = store.chunk(chunk_id)
            if not hit or (game_id and hit["game_id"] != game_id):
                continue
            fused[chunk_id] = {"hit": hit, "score": 0.0}
        fused[chunk_id]["score"] += 1.0 / (k + rank + 1)
        vector_used += 1

    fused_order = sorted(fused.values(), key=lambda item: item["score"], reverse=True)
    ordered = _lexical_rank([item["hit"] for item in fused_order], query)[:limit]
    results = [_evidence(hit, fused[hit["chunk_id"]]["score"]) for hit in ordered]

    if keyword_hits and vector_used:
        mode = "dual"
    elif keyword_hits:
        mode = "keyword"
    elif vector_used:
        mode = "vector"
    else:
        mode = "empty"
    trace.update({
        "mode": mode,
        "keyword_hits": len(keyword_hits),
        "vector_hits": vector_used,
        "vector_candidates": len(vector_items),
        "vector_available": vector is not None,
        "error": error,
    })
    return results


def search_memories(store: RagStore, query: str, limit: int = 3) -> list[Evidence]:
    """按内容召回个人记忆（约定、偏好、已完成的事）。"""
    hits = store.search_memories_fts(query, limit=limit)
    results = []
    for hit in hits:
        weight = abs(float(hit["score"]))
        results.append(Evidence(
            content=hit["content"][:200],
            source_type="memory",
            source_id=hit["memory_id"],
            title=hit["subject"] or hit["kind"],
            score=round(weight / (1.0 + weight), 3),
            detail_ref=hit["memory_id"],
        ))
    return results
