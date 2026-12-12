"""状态通道：只保留仍有效的已确认事实，撤回与旧版本不进入上下文。"""

from companion_engine.context.session_evidence import select_session_evidence
from companion_engine.memory.session import FactVersion, Item, Segment, SessionMemory


def publish(memory: SessionMemory, chunk, *items):
    assert memory.publish(memory.version, chunk, Segment(items=tuple(items)))


def main():
    memory = SessionMemory()
    questions = ["我们去码头找宝箱吧", "我想走山路过去", "算了还是改走公路更快", "我们已经到码头了", "还没到码头，先别记"]
    for index, question in enumerate(questions, start=1):
        memory.append(question, f"第{index}轮答案")
    turns = list(memory.raw)

    publish(memory, turns[:2],
            Item(turn=1, kind="goal", operation="add", subject="目的地", quote="去码头", summary="去码头找宝箱"),
            Item(turn=2, kind="preference", operation="add", subject="路线", quote="走山路", summary="走山路靠近宝箱"))
    publish(memory, turns[2:3],
            Item(turn=3, kind="preference", operation="add", subject="路线", quote="改走公路", summary="改走公路更快"))

    state = memory.active_state()
    assert [(line.item.subject, line.status) for line in state] == [("目的地", "active"), ("路线", "disputed")]
    assert [line.item.turn for line in state] == [1, 3]

    publish(memory, turns[3:4],
            Item(turn=4, kind="goal", operation="complete", subject="目的地", quote="到码头", summary="已经到达码头"))
    assert {line.item.subject: line.status for line in memory.active_state()}["目的地"] == "completed"

    publish(memory, turns[4:5],
            Item(turn=5, kind="goal", operation="retract", subject="目的地", quote="还没到", summary="目的地说法作废"))
    statuses = {line.item.subject: line.status for line in memory.active_state()}
    assert statuses["目的地"] == "retracted" and statuses["路线"] in ("active", "disputed"), "撤回项保留为已撤回"

    memory.previous_facts.append(FactVersion(
        Item(turn=1, kind="goal", operation="add", subject="旧目标", quote="去教堂", summary="去教堂"),
        valid_until=3, status="superseded"))
    assert all(line.item.subject != "旧目标" for line in memory.active_state())
    keys = frozenset(memory.state)
    assert not select_session_evidence("路线怎么走", memory.snapshot(), keys), "状态通道中的事实不应重复进引用"
    assert select_session_evidence("一开始我们想走哪条路线", memory.snapshot(), keys), "追问旧版本时仍要给出引用"
    memory.close()
    print("State channel keeps active/completed/disputed/retracted facts and drops superseded ones.")


if __name__ == "__main__":
    main()
