import asyncio
import os
import sqlite3
from collections.abc import Awaitable, Callable
from contextlib import nullcontext
from dataclasses import replace
from time import monotonic, time_ns
from typing import Literal
from uuid import UUID

import httpx
from fastapi import HTTPException, Request, WebSocket
from pydantic import BaseModel

from ..context.builder import (ContextRequest, ContextTooLarge, ContextUnavailable, Evidence,
                               build_context, purpose_for)
from ..context import state_channel
from ..context.reply_style import ReplyStyle
from ..context.session_evidence import select_session_evidence
from .conversation import PERSONA, VISUAL_CONTEXT, Conversation, conversation_for
from .media import ImageInput, read_media
from ..diagnostics import measure, report
from ..providers import rag_tools, vision_tools
from ..rag import maintenance
from ..providers.chat import generate_reply
from ..providers.summary import summarize_session
from .vision_cache import Frame
from .vision_region import crop_region, requested_region
from ..memory.retrieval import Rag
from ..perception.world_state import CURRENT_MAX_AGE_MS, SCENE_LABELS, VisualEvidence, WorldSnapshot, answer_from_world

TURN_TIMEOUT_SECONDS = 52
CONTEXT_TURNS = 24
ReplyUpdate = Callable[[str, str], Awaitable[None]]

class TurnResult(BaseModel):
    transcript: str
    answer: str | None = None
    warning: str | None = None
    reply_mode: Literal["text", "image"] | None = None
    visual_evidence: VisualEvidence | None = None
    sources: list[dict[str, str]] | None = None
    memory_matches: int = 0


def _merge_sources(items: list[dict]) -> list[dict[str, str]]:
    """同一 URL 的多个片段只留一条，保持工具命中顺序。"""
    merged: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in items:
        url = str(item.get("url") or "")
        if not url or url in seen:
            continue
        seen.add(url)
        merged.append({
            "title": str(item.get("title") or ""),
            "url": url,
            "version": str(item.get("version") or "未知"),
            "revision": str(item.get("revision") or "未知"),
        })
        if len(merged) >= 5:
            break
    return merged



async def submit_turn(
    request: Request | WebSocket, image: ImageInput, session_id: UUID | None, turn_id: UUID | None,
    final_transcript: str,
    on_reply: ReplyUpdate | None = None,
    *, world: WorldSnapshot | None = None,
) -> TurnResult:
    conversation = conversation_for(request.app.state, session_id) if session_id is not None else Conversation()
    if conversation is None:
        raise HTTPException(409, "本轮对话已结束，请重新连接游戏画面。")
    runtime = conversation.runtime
    if turn_id is not None and runtime.cancelled(turn_id):
        raise HTTPException(409, "本轮已中断。")
    active = runtime.current()
    if active is not None and active.turn_id != turn_id:
        raise HTTPException(409, "上一轮仍在处理中。")
    if turn_id is not None:
        runtime.ensure(turn_id)
    work = run_turn(
        image, conversation, final_transcript, on_reply, world=world, turn_id=turn_id,
        rag=getattr(request.app.state, "rag", None), client=getattr(request.app.state, "http_client", None),
        character_vision=getattr(request.app.state, "character_vision", None),
    )
    task = asyncio.create_task(work)
    try:
        async with asyncio.timeout(TURN_TIMEOUT_SECONDS):
            result = await task
    except TimeoutError as exc:
        raise HTTPException(504, "本轮处理超时，可以重新录音。") from exc
    except asyncio.CancelledError:
        caller = asyncio.current_task()
        if caller and caller.cancelling():
            raise
        if turn_id is not None and runtime.cancelled(turn_id):
            raise HTTPException(409, "本轮已中断。") from None
        raise HTTPException(409, "本轮对话已结束，请重新连接游戏画面。") from None
    if session_id is not None and conversation_for(request.app.state, session_id) is not conversation:
        raise HTTPException(409, "本轮对话已结束，请重新连接游戏画面。")
    if turn_id is not None and runtime.cancelled(turn_id):
        raise HTTPException(409, "本轮已中断。")
    if result.answer and not conversation.closed.is_set():
        conversation.history.append((result.transcript, result.answer))
        conversation.memory.append(result.transcript, result.answer)
        client = getattr(request.app.state, "http_client", None)
        if session_id is not None and client is not None and os.getenv("COMPANION_SESSION_SUMMARY") == "1":
            conversation.compaction.start(lambda chunk, state: summarize_session(client, chunk, state))
    return result



async def run_turn(
    image: ImageInput, conversation: Conversation, transcript: str,
    on_reply: ReplyUpdate | None = None, *, world: WorldSnapshot | None = None,
    rag: Rag | None = None, client: httpx.AsyncClient | None = None, turn_id: UUID | None = None,
    character_vision = None,
) -> TurnResult:
    history = tuple(conversation.history)
    knowledge_store = getattr(conversation, "knowledge_store", None)
    recent = conversation.memory.recent(CONTEXT_TURNS)
    state = state_channel.state_lines(conversation.memory)
    state_keys = state_channel.state_keys(conversation.memory)
    snapshot_version = (conversation.memory.number, conversation.memory.version)
    summary_snapshot = conversation.memory.snapshot() if os.getenv("COMPANION_SESSION_SUMMARY") == "1" else ()
    with measure("validate_media"):
        image_bytes = await read_media(image, "image/jpeg", b"\xff\xd8\xff") if image is not None and not callable(image) else None
    async with (nullcontext(client) if client is not None else httpx.AsyncClient(timeout=25)) as client:
        if world is not None and (local := answer_from_world(transcript, world)) is not None:
            answer, evidence = local
            conversation.proactive_context = None
            if on_reply:
                await on_reply(transcript, answer)
            return TurnResult(transcript=transcript, answer=answer, reply_mode="text", visual_evidence=evidence)

        if callable(image):
            source = await image()
            if source is not None:
                with measure("validate_image"):
                    image_bytes = await read_media(source, "image/jpeg", b"\xff\xd8\xff")
        reply_mode = "text" if image_bytes is None else "image"
        scene = world.current_scene() if world is not None and image_bytes is not None else None
        evidence: list[Evidence] = []
        evidence.extend(select_session_evidence(transcript, summary_snapshot, state_keys))
        if scene is not None and world is not None:
            age = (time_ns() // 1_000_000 - world.current.verified_at) / 1000
            if 0 <= age <= CURRENT_MAX_AGE_MS / 1000:
                observed_at = monotonic() - age
                evidence.append(Evidence(
                    "world", f"本轮本机确认的游戏界面：{SCENE_LABELS[scene]}",
                    reference=f"{world.capture_id}:{world.current.verified_at}",
                    observed_at=observed_at, expires_at=observed_at + CURRENT_MAX_AGE_MS / 1000,
                    session_id=conversation.id, turn_id=turn_id,
                ))
        opener = conversation.proactive_context
        conversation.proactive_context = None
        if opener and opener[0] >= monotonic():
            if opener[1]:
                evidence.append(Evidence("opener", f"刚主动对玩家说过：{opener[1]}", expires_at=opener[0],
                                         reference="confirmed_playback", session_id=conversation.id))
            elif opener[2] and rag:
                try:
                    selected = await asyncio.to_thread(rag.reminder, str(opener[2]))
                    if selected:
                        evidence.append(Evidence("opener", f"刚主动提起的已确认话题：{selected}", expires_at=opener[0],
                                                 reference=str(opener[2]), session_id=conversation.id))
                except (OSError, sqlite3.Error):
                    pass
        if rag is not None:
            try:
                with measure("local_retrieval"):
                    async with asyncio.timeout(3):
                        memories, guides, recall = await asyncio.to_thread(
                            rag.retrieve, transcript, history, image_bytes is not None,
                            include_knowledge=knowledge_store is None,
                        )
                evidence.extend(Evidence("memory", f"玩家确认的以往记忆：{entry.summary}", reference=entry.id)
                                for entry in memories)
                if knowledge_store is None:
                    # 有独立知识库时，游戏资料只通过游戏知识工具回流，
                    # 避免旧资料和工具结果各说一套。
                    evidence.extend(
                        Evidence("guide", f"游戏资料（{entry.version} 版本记录）：{entry.title}。{entry.summary}",
                                 source=(entry.title, entry.source, entry.version), reference=entry.id)
                        for entry in guides
                    )
                if recall and not memories:
                    evidence.append(Evidence("status", "本轮没有找到相关的长期记忆。若当前对话也没有依据，请说明并请玩家补充。"))
            except (TimeoutError, RuntimeError, ValueError, OSError, sqlite3.Error):
                evidence.append(Evidence("status", "本轮未取得本机资料。回答时不要假定存在相关的历史记录。"))
        knowledge_sources: list[dict] = []
        gameplay_cache: dict[tuple[str, int], str] = {}
        region = (requested_region(transcript)
                  if image_bytes is not None and vision_tools.enabled() else None)
        if region:
            def check_active():
                if conversation.closed.is_set() or (turn_id is not None and conversation.runtime.cancelled(turn_id)):
                    raise HTTPException(409, "本轮已中断。")

            check_active()
            called = False
            try:
                crop = await asyncio.to_thread(crop_region, image_bytes, region)
                check_active()
                called = True
                description = await vision_tools.describe_screen(client, crop, f"region:{region}")
            except (httpx.HTTPError, HTTPException, OSError, ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
                check_active()
                report(stage="vision_tool_failed", error=type(exc).__name__)
                description = "本轮无法确认细节，请说明看不清，不沿用历史画面。"
            check_active()
            report(stage="vision_tool", reason=f"region:{region}", model_called=called, chars=len(description))
            evidence.append(Evidence("tool", f"本轮画面{region}观察：{description}",
                                     reference=f"region:{region}", turn_id=turn_id,
                                     session_id=conversation.id, required=True))
        style = ReplyStyle(transcript, visual=image_bytes is not None, multiple=False)
        try:
            with measure("context_build"):
                context = build_context(ContextRequest(
                    session_id=conversation.id, turn_id=turn_id, utterance=transcript,
                    persona=PERSONA + style.instructions(), recent_turns=recent or history, now=monotonic(), evidence=tuple(evidence),
                    state=state,
                    image=image_bytes, visual_rules=VISUAL_CONTEXT,
                    purpose=purpose_for(transcript, has_image=image_bytes is not None),
                    snapshot_version=snapshot_version,
                ))
        except ContextTooLarge:
            return TurnResult(transcript=transcript, warning="本轮输入过长，请缩短或分段发送。")
        except ContextUnavailable:
            return TurnResult(transcript=transcript, warning="角色设定缺失，请检查角色配置。")
        budget = context.budget_report
        report(stage="context_budget", purpose=context.purpose, unit=budget.unit,
               limit=budget.limit, used=budget.used,
               history_turns=len(context.history), dropped_history=budget.dropped_history,
               evidence=len(context.evidence), dropped_evidence=budget.dropped_evidence,
               state=len(context.state), dropped_state=budget.dropped_state)
        report(stage="session_memory", watermark=conversation.memory.watermark,
               gaps=conversation.memory.gaps, facts=len(conversation.memory.facts),
               segments=len(conversation.memory.segments), version=conversation.memory.version)
        if conversation.closed.is_set() or (turn_id is not None and conversation.runtime.cancelled(turn_id)):
            raise HTTPException(409, "本轮已中断。")
        legacy_sources = [{"title": title, "url": source, "version": version}
                          for title, source, version in (item.source for item in context.evidence if item.source is not None)]
        memory_matches = sum(item.kind == "memory" for item in context.evidence)
        frame = None
        if region:
            context = replace(context, image=None)
        elif image_bytes is not None and vision_tools.enabled():
            scene = world.current_scene() if world is not None else None
            try:
                frame = Frame.of(image_bytes, str(scene) if scene else "unknown")
            except (OSError, ValueError) as exc:
                # A broken screenshot must not kill the turn; fall back to the old path.
                report(stage="vision_frame_unreadable", error=type(exc).__name__)
                frame = None
            else:
                report(stage="vision_frame", scene=frame.scene, cached=len(conversation.vision_cache))
                # The picture stays out of the prompt until the model asks to look.
                context = replace(context, image=None,
                                  system_rules=f"{context.system_rules}\n{vision_tools.SYSTEM_HINT}")
        tools = list(vision_tools.specs()) if frame is not None else []
        store = getattr(conversation, "rag_store", None)
        if store is not None or knowledge_store is not None:
            tools += rag_tools.specs(store or knowledge_store)

        used_memories: list[str] = []

        async def run_tools(calls):
            results = []
            for call in calls:
                if call.name == "look_screen" and frame is not None:
                    try:
                        text, reason, called = await vision_tools.run(
                            client, call.arguments, frame, conversation.vision_cache)
                    except (httpx.HTTPError, ValueError, KeyError, IndexError, OSError) as exc:
                        report(stage="vision_tool_failed", error=type(exc).__name__)
                        text, reason, called = "现在看不到画面，请用文字回答，并说明缺少画面信息。", "failed", False
                    report(stage="vision_tool", reason=reason, model_called=called, chars=len(text))
                elif call.name in rag_tools.NAMES and (store is not None or knowledge_store is not None):
                    target = knowledge_store if call.name in rag_tools.KNOWLEDGE_SCOPES else store
                    trace: dict = {}
                    cache_key = None
                    if (call.name == "search_gameplay" and target is not None
                            and rag_tools.game_id() == rag_tools.DEFAULT_GAME):
                        raw = str(call.arguments.get("query") or "").strip()
                        canonical = raw
                        cache_key = (canonical, rag_tools.result_limit(call.arguments))
                    if cache_key in gameplay_cache:
                        text = gameplay_cache[cache_key]
                        trace["mode"] = "turn_cache"
                    elif target is None:
                        text = "这个知识库暂时查不了，请用已有信息回答。"
                    else:
                        call_used: list[str] = []
                        call_sources: list[dict] = []
                        try:
                            # 检索在事件循环外执行，并设置有限等待时间。
                            async with asyncio.timeout(3):
                                text = await asyncio.to_thread(
                                    rag_tools.run, target, call.name,
                                    {**call.arguments, "query": cache_key[0]} if cache_key else call.arguments,
                                    used=call_used, sources=call_sources, trace=trace,
                                )
                        except (TimeoutError, KeyError, ValueError, OSError, RuntimeError, sqlite3.Error) as exc:
                            report(stage="rag_tool_failed", tool=call.name, error=type(exc).__name__)
                            text = "这个知识库暂时查不了，请用已有信息回答。"
                        else:
                            # 超时或失败的后台线程结果不进入本轮回传。
                            used_memories.extend(call_used)
                            if cache_key is not None:
                                gameplay_cache[cache_key] = text
                            knowledge_sources.extend(call_sources)
                    report(stage="rag_tool", tool=call.name, chars=len(text),
                           retrieval_mode=trace.get("mode", ""), vector_available=trace.get("vector_available", False))
                else:
                    text = "没有这个工具，请用文字回答。"
                results.append({"role": "tool", "tool_call_id": call.id, "content": text})
            return results

        try:
            with measure("vision"), measure(f"reply_{reply_mode}"):
                received = False

                async def publish(delta: str):
                    nonlocal received
                    received = True
                    if on_reply and (chunk := style.feed(delta)):
                        await on_reply(transcript, chunk)

                raw = await generate_reply(
                    client, context, publish if on_reply else None,
                    tools=tools or None, run_tools=run_tools if tools else None)
                tail = style.feed("" if received else raw, final=True)
                if on_reply and tail:
                    await on_reply(transcript, tail)
                answer = style.spoken
                report(stage="spoken_reply", detailed=style.detailed, generated_chars=len(raw),
                       spoken_chars=len(answer))
        except (httpx.HTTPError, HTTPException, ValueError, KeyError, TypeError, AttributeError, IndexError):
            return TurnResult(transcript=transcript, warning="转写已完成，但模型未返回有效回答。")
        if store is not None and used_memories and answer:
            try:
                touched = await asyncio.to_thread(maintenance.touch_after_use, store, used_memories)
            except (KeyError, ValueError, OSError) as exc:
                report(stage="memory_touch_failed", error=type(exc).__name__)
            else:
                report(stage="memory_touched", count=touched)
        # 只信任知识工具真正命中的来源；模型回答里出现的 URL 一律不采集。
        sources = _merge_sources(knowledge_sources)
        if not sources and knowledge_store is None:
            sources = _merge_sources(legacy_sources)
    return TurnResult(transcript=transcript, answer=answer, reply_mode=reply_mode, sources=sources or None,
                      visual_evidence="image" if image_bytes else None,
                      memory_matches=memory_matches)
