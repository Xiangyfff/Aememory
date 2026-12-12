"""Task：一次可调度、可取消、可依赖的执行单元。

Turn 下面是 Task。工具调用、模型调用、TTS 合成、记忆检索都是 Task；它们
共享一个 Turn 的取消令牌，但可以有不同的依赖关系与并发上限。
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4


class TaskKind(StrEnum):
    ASR = "asr"
    CONTEXT = "context"
    MODEL = "model"
    TOOL = "tool"
    TTS = "tts"
    MEMORY = "memory"
    DELEGATE = "delegate"


class TaskState(StrEnum):
    PENDING = "PENDING"
    READY = "READY"
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    CANCEL_REQUESTED = "CANCEL_REQUESTED"
    CANCELLED = "CANCELLED"
    TIMED_OUT = "TIMED_OUT"
    RETRY_WAIT = "RETRY_WAIT"


TERMINAL_STATES = frozenset({
    TaskState.SUCCEEDED,
    TaskState.FAILED,
    TaskState.CANCELLED,
    TaskState.TIMED_OUT,
})

ALLOWED: dict[TaskState, frozenset[TaskState]] = {
    TaskState.PENDING: frozenset({TaskState.READY, TaskState.CANCELLED, TaskState.FAILED}),
    TaskState.READY: frozenset({TaskState.RUNNING, TaskState.CANCELLED, TaskState.TIMED_OUT}),
    TaskState.RUNNING: frozenset({
        TaskState.SUCCEEDED, TaskState.FAILED, TaskState.CANCEL_REQUESTED, TaskState.TIMED_OUT,
    }),
    TaskState.CANCEL_REQUESTED: frozenset({TaskState.CANCELLED, TaskState.SUCCEEDED}),
    TaskState.RETRY_WAIT: frozenset({TaskState.READY, TaskState.FAILED, TaskState.CANCELLED}),
}


class InvalidTransition(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class Task:
    turn_id: UUID
    kind: TaskKind
    created_at: int
    depends_on: tuple[UUID, ...] = ()
    deadline_at: int | None = None
    attempts: int = 0
    idempotency_key: str = ""
    state: TaskState = TaskState.PENDING
    result: Any = None
    error_code: str | None = None
    stale: bool = False
    detached: bool = False
    task_id: UUID = field(default_factory=uuid4)

    @property
    def finished(self) -> bool:
        return self.state in TERMINAL_STATES

    def advance(self, target: TaskState) -> "Task":
        if target not in ALLOWED.get(self.state, frozenset()):
            raise InvalidTransition(f"{self.state} -> {target}")
        return replace(self, state=target)


class DependencyGraph:
    """依赖图 + 调度：只做状态推进，不启动协程。"""

    def __init__(self) -> None:
        self._tasks: dict[UUID, Task] = {}

    def __len__(self) -> int:
        return len(self._tasks)

    def add(self, task: Task) -> Task:
        unknown = [dep for dep in task.depends_on if dep not in self._tasks]
        if unknown:
            raise ValueError(f"依赖的任务不存在: {unknown}")
        self._tasks[task.task_id] = task
        return task

    def get(self, task_id: UUID) -> Task:
        return self._tasks[task_id]

    def all(self) -> tuple[Task, ...]:
        return tuple(self._tasks.values())

    def _blocked(self, task: Task) -> bool:
        return any(self._tasks[dep].state in
                   (TaskState.FAILED, TaskState.CANCELLED, TaskState.TIMED_OUT)
                   for dep in task.depends_on)

    def promote(self) -> tuple[Task, ...]:
        """把依赖已满足的 PENDING 提升为 READY；依赖失败的直接判 FAILED。"""
        promoted: list[Task] = []
        for task in list(self._tasks.values()):
            if task.state is not TaskState.PENDING:
                continue
            if self._blocked(task):
                self._tasks[task.task_id] = replace(task, state=TaskState.FAILED,
                                                    error_code="dependency_failed")
                continue
            if all(self._tasks[dep].state is TaskState.SUCCEEDED for dep in task.depends_on):
                self._tasks[task.task_id] = task.advance(TaskState.READY)
                promoted.append(self._tasks[task.task_id])
        return tuple(promoted)

    def running(self, task_id: UUID) -> Task:
        task = self._tasks[task_id].advance(TaskState.RUNNING)
        self._tasks[task_id] = replace(task, attempts=task.attempts + 1)
        return self._tasks[task_id]

    def attempt(self, task_id: UUID) -> Task:
        """记一次重试尝试；状态保持在 RUNNING，只累加次数。"""
        task = self._tasks[task_id]
        self._tasks[task_id] = replace(task, attempts=task.attempts + 1)
        return self._tasks[task_id]

    def succeed(self, task_id: UUID, result: Any) -> Task:
        task = self._tasks[task_id].advance(TaskState.SUCCEEDED)
        self._tasks[task_id] = replace(task, result=result)
        return self._tasks[task_id]

    def fail(self, task_id: UUID, error_code: str) -> Task:
        task = self._tasks[task_id].advance(TaskState.FAILED)
        self._tasks[task_id] = replace(task, error_code=error_code)
        return self._tasks[task_id]

    def timeout(self, task_id: UUID) -> Task:
        task = self._tasks[task_id].advance(TaskState.TIMED_OUT)
        self._tasks[task_id] = replace(task, error_code="timeout")
        return self._tasks[task_id]

    def cancel(self, task_id: UUID) -> Task:
        task = self._tasks[task_id]
        if task.finished:
            return task
        target = TaskState.CANCEL_REQUESTED if task.state is TaskState.RUNNING else TaskState.CANCELLED
        self._tasks[task_id] = task.advance(target)
        return self._tasks[task_id]

    def finish_cancel(self, task_id: UUID) -> Task:
        task = self._tasks[task_id]
        if task.state is TaskState.CANCEL_REQUESTED:
            self._tasks[task_id] = task.advance(TaskState.CANCELLED)
        return self._tasks[task_id]

    def active(self) -> tuple[Task, ...]:
        return tuple(task for task in self._tasks.values() if not task.finished)
