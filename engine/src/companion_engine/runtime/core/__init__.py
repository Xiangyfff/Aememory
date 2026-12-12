"""Runtime 核心对象：事件、回合、任务与取消。

这一层只包含「状态」与「状态迁移规则」，不执行任何模型、TTS 或网络调用。
执行器（TurnRunner / AgentLoop / OutputManager）在后续阶段接入，先保证
对象与状态机可以被独立测试。
"""
