"""只比较同一段文字的候选。由调用方提供当前对象、近期提及和专名位置。"""
from .contracts import SpeechContext
from .phonetics import Candidate, syllables, term_syllables


def choose(candidates: list[Candidate], context: SpeechContext, *, intent: float,
           allow_distant_active: bool = False) -> Candidate | None:
    """保留原文是默认选项。发音很远时必须有本轮确认的当前对象和明确的提问意图。"""
    ranked = []
    for item in candidates:
        if item.ops:
            continue
        name = item.term.name
        active = name == context.active and name in context.members
        visible = active or name in context.members
        recent = any(name in question for question in context.recent)
        strong = allow_distant_active and active and intent == 1
        if item.cost > min(1.5, item.length * .5):
            # 即使正在操控，也不能仅凭首字相近就改名。末音节需保留相同韵腹和韵尾。
            if not strong:
                continue
            heard = syllables(item.surface)[-1]
            target = term_syllables(item.term)[-1]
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
