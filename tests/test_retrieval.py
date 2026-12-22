"""Offline checks for per-turn retrieval and late evidence."""
import asyncio
from unittest.mock import patch

import pytest
from fastapi import HTTPException

from companion_engine.runtime.retrieval import TurnRetrieval


def test_cache_is_scoped_by_tool_limit_and_turn():
    async def check():
        store = object()
        turn = TurnRetrieval(lambda: True)
        with patch("companion_engine.runtime.retrieval.rag_tools.run", return_value="found") as search:
            await turn.fetch(store, "search_gameplay", {"query": " stars "})
            await turn.fetch(store, "search_gameplay", {"query": "stars", "limit": 3})
            assert search.call_count == 1
            await turn.fetch(store, "search_gameplay", {"query": "stars", "limit": 1})
            await turn.fetch(store, "search_game_lore", {"query": "stars"})
            await TurnRetrieval(lambda: True).fetch(store, "search_gameplay", {"query": "stars"})
            assert search.call_count == 4
    asyncio.run(check())


def test_cancelled_turn_discards_late_sources_and_memory_ids():
    active = True
    turn = TurnRetrieval(lambda: active)

    def finish_after_cancel(*args, used, sources, trace):
        nonlocal active
        used.append("memory")
        sources.append({"title": "sample"})
        active = False
        return "late"

    with patch("companion_engine.runtime.retrieval.rag_tools.run", side_effect=finish_after_cancel):
        with pytest.raises(HTTPException) as error:
            asyncio.run(turn.fetch(object(), "search_game_lore", {"query": "stars"}))
    assert error.value.status_code == 409
    assert not turn.cache and not turn.used and not turn.sources
