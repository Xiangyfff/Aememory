"""个人记忆的可见与忘记接口。

只服务桌面端的「我记住了什么」：读的是 RAG 库里的自动记忆，不是会话记忆。
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

router = APIRouter(prefix="/api/v1/rag/memories")
history_router = APIRouter(prefix="/api/v1/rag/history")


def _store(request: Request):
    store = getattr(request.app.state, "rag_store", None)
    if store is None:
        raise HTTPException(503, "本地知识库未启用。")
    return store


@router.get("")
def listing(request: Request, limit: int = 30):
    store = _store(request)
    items = []
    for row in store.listed_memories(limit=max(1, min(limit, 100))):
        events = store.events_for_memory(row["memory_id"], limit=2)
        items.append({
            "memory_id": row["memory_id"],
            "kind": row["kind"],
            "subject": row["subject"],
            "content": row["content"],
            "status": row["status"],
            "events": [
                {"summary": event["summary"], "event_time": event["event_time"]}
                for event in events
            ],
        })
    return {"items": items}


@router.delete("")
async def clear_personal_memory(request: Request):
    state = request.app.state
    store = _store(request)
    # 在同一事件循环内完成清理与会话失效，避免跨轮次写回。
    store.clear_personal_memory()
    if state.conversation is not None:
        state.conversation.recorder = None
        state.conversation.close()
        state.conversation = None
    return {"ok": True}


@router.delete("/{memory_id}")
def forget(request: Request, memory_id: str):
    if not memory_id.startswith("m-"):
        raise HTTPException(404, "没有这条记忆。")
    if not _store(request).forget_memory(memory_id):
        raise HTTPException(404, "没有这条记忆。")
    return {"ok": True}


@history_router.get("")
def history(request: Request, turns: int = 40, events: int = 10):
    store = _store(request)
    recent = store.recent_turns(limit=max(1, min(turns, 100)))
    return {
        "turns": [
            {"role": row["role"], "content": row["content"], "ts": row["ts"]}
            for row in recent
        ],
        "events": [
            {
                "event_id": row["event_id"],
                "title": row["title"],
                "summary": row["summary"],
                "event_time": row["event_time"],
                "status": row["status"],
            }
            for row in store.recent_events(limit=max(1, min(events, 50)))
        ],
    }
