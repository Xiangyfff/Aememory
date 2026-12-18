"""语音提示只保留本连接中近期完成的场景标签。"""
from time import monotonic, time_ns

from ..perception.world_state import CURRENT_MAX_AGE_MS
from ..speech.contracts import SpeechContext
from .audio_turn import AudioTurn

HINT_TTL = 30.0


def _fresh(world) -> bool:
    if world is None:
        return False
    now = time_ns() // 1_000_000
    return (0 <= now - world.captured_at <= CURRENT_MAX_AGE_MS
            and (world.current.status != "confirmed" or
                 (world.current_scene() is not None and 0 <= now - world.current.verified_at <= CURRENT_MAX_AGE_MS)))


def recent(conversation):
    return tuple(q for q, _ in conversation.history)[-2:]


class SpeechHints:
    """每条语音连接独立持有，仅缓存已完成轮次的标签，绝不缓存音频或画面。"""

    def __init__(self):
        self.context = SpeechContext()
        self.expires = 0.

    def for_start(self, game_context, questions):
        if not game_context or monotonic() >= self.expires:
            return SpeechContext(game_context, recent=questions)
        hint = self.context
        return SpeechContext(True, hint.members, hint.active, hint.scene, hint.category, questions)

    def commit(self, audio: AudioTurn, confirmed: SpeechContext):
        # 播报可能超过画面的有效期。只沿用当时已验证的标签，热词期限从截图时刻算起。
        self.context = SpeechContext()
        self.expires = 0.
        if not audio.game_context or audio.world is None:
            return
        age = (time_ns() // 1_000_000 - audio.world.captured_at) / 1000
        if 0 <= age < HINT_TTL:
            hint = current_context(audio, ()) if _fresh(audio.world) else confirmed
            self.context = SpeechContext(True, hint.members, hint.active, hint.scene, hint.category)
            self.expires = monotonic() + HINT_TTL - age


def current_context(audio: AudioTurn, questions) -> SpeechContext:
    world = audio.world
    if not _fresh(world):
        return SpeechContext(audio.game_context, recent=questions)
    return SpeechContext(audio.game_context, scene=world.current_scene(),
                         category=getattr(world.current, "category", None), recent=questions)
