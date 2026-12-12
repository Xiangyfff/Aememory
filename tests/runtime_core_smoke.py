"""Runtime 核心对象与状态机的离线测试（不联网、不起服务）。"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engine" / "src"))

from companion_engine.runtime.core.session import SessionRuntime  # noqa: E402
from companion_engine.runtime.core.cancel import (  # noqa: E402
    CancelReason, CancelPolicy, CancelToken, Verdict, check_result,
)
from companion_engine.runtime.core.events import EventKind, EventSource, RuntimeEvent, event  # noqa: E402
from companion_engine.runtime.core.tasks import (  # noqa: E402
    DependencyGraph, InvalidTransition as TaskTransition, Task, TaskKind, TaskState,
)
from companion_engine.runtime.core.turns import (  # noqa: E402
    InvalidTransition, Turn, TurnState, TurnStore,
)


def check_events() -> None:
    item = event(EventKind.SPEECH_START, EventSource.PLAYER, occurred_at=10, turn_hint="x")
    assert item.kind is EventKind.SPEECH_START
    assert item.payload["turn_hint"] == "x"
    try:
        item.payload["turn_hint"] = "y"  # type: ignore[index]
    except TypeError:
        pass
    else:
        raise AssertionError("payload 必须只读")
    turn_id = uuid4()
    assert item.with_turn(turn_id).turn_id == turn_id
    try:
        RuntimeEvent(EventKind.TEXT_SUBMIT, EventSource.PLAYER, -1)
    except ValueError:
        pass
    else:
        raise AssertionError("负时间戳必须拒绝")


def check_turn_machine() -> None:
    store = TurnStore()
    session = uuid4()
    turn = store.create(session, now_ms=1000, deadline_ms=61_000)
    assert turn.state is TurnState.CREATED and turn.sequence == 1
    try:
        store.create(session, now_ms=1001)
    except InvalidTransition:
        pass
    else:
        raise AssertionError("并发 Turn 必须拒绝")

    store.advance(TurnState.PREPARING)
    store.advance(TurnState.RUNNING)
    store.advance(TurnState.GENERATING)
    store.advance(TurnState.OUTPUTTING)
    done = store.finish(TurnState.COMPLETED, answer="你好")
    assert done.finished and done.answer == "你好"

    try:
        store.advance(TurnState.RUNNING)
    except InvalidTransition:
        pass
    else:
        raise AssertionError("终态不可再迁移")

    # 非法跳步：CREATED 不能直接 GENERATING
    store2 = TurnStore()
    t2 = store2.create(session, now_ms=0)
    try:
        t2.advance(TurnState.GENERATING)
    except InvalidTransition:
        pass
    else:
        raise AssertionError("跳步必须拒绝")

    # 抢占：老的 Turn 进 INTERRUPTED，同时记录被谁抢占
    store3 = TurnStore()
    a = store3.create(session, now_ms=0)
    store3.advance(TurnState.PREPARING)
    interrupted = a.interrupted_by_barge_in(uuid4())
    assert interrupted.state is TurnState.INTERRUPTED and interrupted.interrupted_by is not None


def check_task_graph() -> None:
    graph = DependencyGraph()
    turn = uuid4()
    asr = graph.add(Task(turn_id=turn, kind=TaskKind.ASR, created_at=0))
    ctx = graph.add(Task(turn_id=turn, kind=TaskKind.CONTEXT, created_at=0, depends_on=(asr.task_id,)))
    model = graph.add(Task(turn_id=turn, kind=TaskKind.MODEL, created_at=0, depends_on=(ctx.task_id,)))
    tool = graph.add(Task(turn_id=turn, kind=TaskKind.TOOL, created_at=0, depends_on=(ctx.task_id,)))

    assert [t.task_id for t in graph.promote()] == [asr.task_id]
    assert graph.get(model.task_id).state is TaskState.PENDING
    graph.running(asr.task_id)
    graph.succeed(asr.task_id, "转写")
    ready = {t.task_id for t in graph.promote()}
    assert ready == {ctx.task_id}
    graph.running(ctx.task_id)
    graph.succeed(ctx.task_id, "上下文")
    ready = {t.task_id for t in graph.promote()}
    assert ready == {model.task_id, tool.task_id}

    # 依赖失败：ctx 失败后，未开始的下游直接判 FAILED
    graph2 = DependencyGraph()
    first = graph2.add(Task(turn_id=turn, kind=TaskKind.ASR, created_at=0))
    second = graph2.add(Task(turn_id=turn, kind=TaskKind.MODEL, created_at=0, depends_on=(first.task_id,)))
    graph2.promote()
    graph2.running(first.task_id)
    graph2.fail(first.task_id, "upstream_network")
    graph2.promote()
    assert graph2.get(second.task_id).state is TaskState.FAILED

    # 取消：RUNNING -> CANCEL_REQUESTED -> CANCELLED
    graph3 = DependencyGraph()
    only = graph3.add(Task(turn_id=turn, kind=TaskKind.TTS, created_at=0))
    graph3.promote()
    graph3.running(only.task_id)
    assert graph3.cancel(only.task_id).state is TaskState.CANCEL_REQUESTED
    assert graph3.finish_cancel(only.task_id).state is TaskState.CANCELLED

    try:
        graph3.get(only.task_id).advance(TaskState.RUNNING)
    except TaskTransition:
        pass
    else:
        raise AssertionError("终态不可迁移")

    try:
        graph3.add(Task(turn_id=turn, kind=TaskKind.TOOL, created_at=0, depends_on=(uuid4(),)))
    except ValueError:
        pass
    else:
        raise AssertionError("未知依赖必须拒绝")


async def check_cancel_and_gate() -> None:
    token = CancelToken(turn_id=uuid4())
    wait = asyncio.create_task(token.wait())
    assert not token.cancelled
    token.cancel(CancelReason.BARGE_IN)
    await asyncio.wait_for(wait, timeout=1)
    assert token.cancelled and token.reason is CancelReason.BARGE_IN

    turn_id = uuid4()
    assert check_result(result_turn_id=turn_id, active_turn_id=turn_id, turn_state=TurnState.RUNNING,
                        token=None) is Verdict.ACCEPT
    assert check_result(result_turn_id=uuid4(), active_turn_id=turn_id, turn_state=TurnState.RUNNING,
                        token=None) is Verdict.STALE
    assert check_result(result_turn_id=turn_id, active_turn_id=turn_id, turn_state=TurnState.RUNNING,
                        token=token) is Verdict.STALE
    assert check_result(result_turn_id=turn_id, active_turn_id=turn_id, turn_state=TurnState.OUTPUTTING,
                        token=None) is Verdict.DROPPED
    assert check_result(result_turn_id=turn_id, active_turn_id=turn_id, turn_state=TurnState.COMPLETED,
                        token=None) is Verdict.DROPPED
    assert CancelPolicy().barge_in is True


def check_session_runtime() -> None:
    session = uuid4()
    runtime = SessionRuntime(session)
    first = uuid4()
    turn = runtime.begin_turn(first)
    assert turn.state is TurnState.CREATED and runtime.is_current(first)
    assert runtime.advance(first, TurnState.PREPARING) is not None
    assert runtime.advance(first, TurnState.OUTPUTTING) is None  # 非法跳步被吞掉，不抛给 IO 层
    assert runtime.finish(first, TurnState.COMPLETED) is not None
    assert not runtime.is_current(first)
    # 自己回合结束后才到的结果：不再是「当前回合」，按过期丢弃
    assert runtime.verdict(first) is Verdict.DROPPED

    second = uuid4()
    runtime.begin_turn(second)
    assert runtime.is_current(second)
    # 新 Turn 起来后，旧 Turn 的结果一律视为过期
    assert runtime.verdict(first) is Verdict.STALE
    assert runtime.cancel(first) is Verdict.STALE  # 已结束的 Turn 取消是幂等的空操作

    token = runtime.token(second)
    assert token is not None and not token.cancelled
    assert runtime.cancel(second) is Verdict.STALE
    assert token.cancelled and runtime.turns.active.state is TurnState.INTERRUPTED
    assert runtime.finish(second, TurnState.COMPLETED) is None  # 终态不可再迁移

    assert runtime.verdict(uuid4()) is Verdict.STALE
    for _ in range(80):
        runtime._tokens[uuid4()] = CancelToken(turn_id=uuid4())  # noqa: SLF001
    runtime.forget(uuid4())
    assert len(runtime._tokens) <= 66  # noqa: SLF001


def main() -> None:
    check_events()
    check_turn_machine()
    check_task_graph()
    asyncio.run(check_cancel_and_gate())
    check_session_runtime()
    print("Runtime core: event/turn/task state machines, dependency scheduling and cancel gate passed.")


if __name__ == "__main__":
    main()
