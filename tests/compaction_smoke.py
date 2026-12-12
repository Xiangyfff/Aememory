from companion_engine.context.session_evidence import select_session_evidence
from companion_engine.memory.compaction import SummaryRateLimit
from companion_engine.memory.session import Item, Segment, SessionMemory


def main():
    limit = SummaryRateLimit()
    assert limit.reserve(100, 0) == 0
    assert limit.reserve(103, 115) == 12
    for second in range(104, 109):
        assert limit.reserve(second, 0) == 0
    assert limit.reserve(109, 0) == 51
    assert limit.reserve(159, 165) == 6
    assert limit.reserve(160, 0) == 0
    history = SessionMemory()
    history.append("配队决定先练剑士", "好")
    for _ in range(23):
        history.append("普通聊天", "继续")
    first = history.select()
    assert [turn.number for turn in first] == list(range(1, 13))
    initial = Item(turn=1, kind="decision", operation="add", subject="配队",
                   quote="配队决定先练剑士", summary="先练剑士")
    try:
        history.publish(0, first, Segment(items=(initial.model_copy(update={"quote": "虚构原话"}),)))
    except ValueError:
        pass
    else:
        raise AssertionError("invalid quote accepted")
    assert history.publish(0, first, Segment(items=(initial,)))
    assert not history.publish(0, first, Segment(items=(initial,)))
    assert "剑士" in select_session_evidence("之前的配队决定？", history.snapshot())[0].text
    assert not select_session_evidence("明天会下雨吗", history.snapshot())
    for _ in range(11):
        history.append("普通聊天", "继续")
    # The next segment covers turns 13–24, and later arrivals wait for their own segment.
    history.append("配队改练弓手", "好")
    second = history.select()
    assert second[-1].number == 24
    assert history.publish(1, second, Segment(items=()))
    for _ in range(12):
        history.append("普通聊天", "继续")
    third = history.select()
    updated = Item(turn=36, kind="decision", operation="supersede", subject="配队",
                   quote="配队改练弓手", summary="改练弓手")
    assert history.publish(2, third, Segment(items=(updated,)))
    evidence = select_session_evidence("之前的配队决定？", history.snapshot())
    assert len(evidence) == 1 and "弓手" in evidence[0].text
    history.close()
    assert not history.raw and not history.snapshot()
    assert not history.publish(3, third, Segment(items=()))
    print("Chunk selection, citations, incremental replacement, duplicate and closed-session rejection passed.")


if __name__ == "__main__":
    main()
