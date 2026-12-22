"""只比较同一段文字的候选。游戏提供是否在场、近期提及以及该处是否为专名。"""
from .contracts import SpeechContext
from .phonetics import Candidate, syllables, target_syllables


def choose(candidates: list[Candidate], context: SpeechContext, *, intent: float,
           allow_distant_active: bool = False) -> Candidate | None:
    """保留原文是默认选项。发音很远时必须有本轮正在操控的角色和明确的人物问法。"""
    ranked = []
    for item in candidates:
        if item.ops:
            continue
        name = item.term.name
        active = name == context.active and name in context.members
        visible = active or name in context.members
        # 单字名可能只是普通词的一部分，空目标也不能当作一次命中。
        recent = any(surface in question for surface in (name, item.target)
                     if len(surface) >= 2 for question in context.recent)
        strong = allow_distant_active and active and intent == 1
        if item.cost > min(1.5, item.length * .5):
            # 即使正在操控，也不能仅凭首字相近就改名。末音节需保留相同韵腹和韵尾。
            if not strong:
                continue
            heard = syllables(item.surface)[-1]
            target = target_syllables(item)[-1]
            rhyme = heard.final.lstrip("iuv")
            if not rhyme or rhyme != target.final.lstrip("iuv") or heard.tone != target.tone:
                continue
        if item.length == 2 and item.cost > .5 and not (visible or recent):
            continue
        if item.cost > .5 and not (visible or recent or intent == 1):
            continue
        phonetic = 1 / (1 + .6 * item.cost)
        score = .40 * phonetic + .20 * intent + .25 * (1 if active else .75 if visible else 0) + .15 * recent
        ranked.append((score, item))
    ranked.sort(key=lambda pair: pair[0], reverse=True)
    if not ranked or ranked[0][0] < .42:
        return None
    if len(ranked) > 1 and ranked[0][0] - ranked[1][0] < .055:
        return None
    return ranked[0][1]
