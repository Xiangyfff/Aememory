from dataclasses import replace
from uuid import uuid4

from companion_engine.context.builder import (ContextRequest, ContextTooLarge, ContextUnavailable, Evidence,
                                              StateLine, build_context)
from companion_engine.providers.chat import build_messages


def main():
    request = ContextRequest(
        session_id=uuid4(), turn_id=uuid4(), utterance="那刚才呢？", persona="角色设定",
        recent_turns=(("旧问题" * 500, "旧答案"), ("新问题", "新答案")), now=20, budget=400,
    )
    item = Evidence("guide", "参考资料", source=("标题", "https://example.com", "1"))
    context = build_context(replace(request, evidence=(item, item, Evidence("opener", "过期", expires_at=19))))
    assert context.history == (("新问题", "新答案"),)
    assert context.evidence == (item,)
    messages = build_messages(context)
    assert messages[-1]["content"].endswith(request.utterance)
    assert context.text_bytes == sum(len(entry["content"].encode()) for entry in messages) <= request.budget

    many = ContextRequest(
        session_id=uuid4(), turn_id=uuid4(), utterance="接着聊", persona="角色设定",
        recent_turns=tuple((f"第{index}轮问题", f"第{index}轮答案") for index in range(30)),
        now=20, budget=12 * 1024, purpose="conversation",
    )
    wide = build_context(many)
    assert len(wide.history) > 6 and wide.history[-1] == ("第29轮问题", "第29轮答案")
    assert wide.budget_report.dropped_history == 30 - len(wide.history)
    tight = build_context(replace(many, budget=200))
    assert 1 <= len(tight.history) < len(wide.history)

    state = (StateLine(3, "目的地", "去码头找宝箱", "active"),
             StateLine(5, "宝箱", "已经打开过", "completed"),
             StateLine(7, "路线", "玩家先说走山上、后改走公路", "disputed"))
    stated = build_context(replace(request, budget=12 * 1024, state=state, utterance="我们接下来去哪？"))
    assert stated.state == state and "第7轮·有冲突" in stated.system_rules
    assert "已撤回" in stated.system_rules and stated.budget_report.dropped_state == 0
    assert build_messages(stated)[0]["content"].count("本会话已确认的状态") == 1
    trimmed = build_context(replace(request, state=state, budget=200, utterance="我们接下来去哪？"))
    assert len(trimmed.state) < len(state) and trimmed.budget_report.dropped_state == len(state) - len(trimmed.state)

    map_fact = Evidence("map", "探索度 5%")
    exact = build_context(replace(request, evidence=(item, map_fact), image=b"jpeg"))
    assert exact.history == () and exact.image is None and exact.evidence == (map_fact,)
    assert len(build_messages(exact)) == 2

    image = build_context(replace(request, image=b"jpeg", visual_rules="使用本轮画面", glossary="游戏术语"))
    assert build_messages(image)[-1]["content"][1]["type"] == "image_url"
    assert "游戏术语" in image.system_rules
    try:
        build_context(replace(request, budget=1))
    except ContextTooLarge:
        pass
    else:
        raise AssertionError("Expected the required text to exceed the budget")
    try:
        build_context(replace(request, persona=" "))
    except ContextUnavailable:
        pass
    else:
        raise AssertionError("Missing persona accepted")

    current = replace(request, snapshot_version=(18, 2), purpose="game_event", utterance="星雾配队",
                      recent_turns=(), budget=1200)
    verified = Evidence("tool", "星雾配队结果", reference="tool-request-1", turn_id=current.turn_id,
                        session_id=current.session_id, observed_at=20, expires_at=22, required=True)
    aborted = replace(verified, text="跨轮", turn_id=uuid4())
    stale = replace(verified, text="过期", expires_at=19)
    denied = replace(verified, text="撤权", authorized=False)
    updated = current.with_tool_results((verified, verified, aborted, stale, denied), now=21)
    result = build_context(updated)
    assert result.evidence == (verified,) and result.snapshot_version == (18, 2)
    assert result.evidence_version == 1 and result.purpose == "evidence_answer"
    assert updated.with_tool_results((verified,), now=21).evidence_version == 1
    assert build_context(replace(updated, now=23)).evidence == ()
    assert build_context(replace(updated, count_tokens=len)).budget_report.unit == "tokens"

    def unavailable(_text):
        raise RuntimeError()

    assert build_context(replace(updated, count_tokens=unavailable)).budget_report.unit == "bytes"
    assert build_context(replace(current, image=b"jpeg", media_authorized=False)).image is None
    print("Context budget, complete history, evidence expiry and deduplication, map and image passed.")


if __name__ == "__main__":
    main()
