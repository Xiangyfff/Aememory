"""一次轮次独占的检索执行器。工作线程不持有会话或可对外发布的容器。"""
import asyncio
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field

from fastapi import HTTPException

from ..diagnostics import report
from ..providers import rag_tools


@dataclass
class TurnRetrieval:
    active: Callable[[], bool]
    cache: dict = field(default_factory=dict)
    sources: list = field(default_factory=list)
    used: list = field(default_factory=list)

    def check(self):
        if not self.active():
            raise HTTPException(409, "本轮已中断。")

    async def fetch(self, store, name, args):
        self.check()
        query = str(args.get("query") or "").strip()
        limit = rag_tools.result_limit(args)
        key = (name, query, limit)
        if key in self.cache:
            report(stage="rag_tool", tool=name, retrieval_mode="turn_cache", chars=len(self.cache[key]))
            return self.cache[key]
        used, sources, trace = [], [], {}
        try:
            async with asyncio.timeout(3):
                result = await asyncio.to_thread(rag_tools.run, store, name, {**args, "query": query},
                                                 used=used, sources=sources, trace=trace)
        except (TimeoutError, KeyError, ValueError, OSError, RuntimeError, sqlite3.Error) as exc:
            self.check()
            report(stage="rag_tool_failed", tool=name, error=type(exc).__name__)
            return "本轮资料暂不可用。请用已有信息回答。"
        self.check()
        self.cache[key] = result
        self.sources.extend(sources)
        self.used.extend(used)
        report(stage="rag_tool", tool=name, chars=len(result),
               retrieval_mode=trace.get("mode", ""), vector_available=trace.get("vector_available", False))
        return result
