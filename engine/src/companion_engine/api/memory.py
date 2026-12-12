import sqlite3
from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from pydantic import BaseModel, StrictBool, StringConstraints

router = APIRouter(prefix="/api/v1/memory")


class Draft(BaseModel):
    kind: Literal["preference", "experience", "follow_up"]
    summary: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400)]
    event_date: date | None = None
    remind: StrictBool = False


class Setting(BaseModel):
    enabled: StrictBool


def perform(operation, *args):
    try:
        return operation(*args)
    except PermissionError as exc:
        raise HTTPException(409, "长期记忆已关闭或文件不可写。") from exc
    except (sqlite3.Error, OSError) as exc:
        raise HTTPException(503, "本机记忆数据库暂时不可用。") from exc
    except KeyError as exc:
        raise HTTPException(404, "这条记忆已不存在。") from exc


@router.get("")
def memory_state(request: Request):
    return perform(request.app.state.rag.memory_state)


@router.put("/enabled")
def set_enabled(request: Request, setting: Setting):
    return perform(request.app.state.rag.memory_state, setting.enabled)


@router.post("", status_code=201)
def add(request: Request, draft: Draft, background: BackgroundTasks):
    return save(request, None, draft, background)


@router.put("/{entry_id}")
def edit(request: Request, entry_id: UUID, draft: Draft, background: BackgroundTasks):
    return save(request, str(entry_id), draft, background)


def save(request, entry_id, draft, background):
    rag = request.app.state.rag
    entry = perform(rag.save, entry_id, draft.kind, draft.summary,
                    draft.event_date.isoformat() if draft.event_date else None, draft.remind)
    background.add_task(rag.index_memory, entry.id)
    return perform(rag.memory_state)


@router.delete("/{entry_id}")
def delete(request: Request, entry_id: UUID):
    rag = request.app.state.rag
    perform(rag.delete, str(entry_id))
    return perform(rag.memory_state)
