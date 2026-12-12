import re

from .builder import terms
from .models import Evidence
from ..memory.session import FactVersion, fact_key

def select_session_evidence(question: str, candidates: tuple[FactVersion, ...],
                            state_keys: frozenset[tuple[str, str]] = frozenset()) -> tuple[Evidence, ...]:
    query = terms(question)
    past = bool(re.search(r"最初|原来|一开始|当时|改口前", question))
    ranked = sorted((fact for fact in candidates if past or fact.valid_until is None), key=lambda fact: (
        len(query & terms(fact.item.subject + fact.item.quote + fact.item.summary)),
        fact.valid_until is not None if past else False, fact.item.turn,
    ), reverse=True)
    follow_up = bool(re.search(r"刚才|之前|上次|记得|决定|还有|接着", question))
    selected = [fact for fact in ranked
                if (fact_key(fact.item) not in state_keys or past) and
                (follow_up or query & terms(fact.item.subject + fact.item.quote))]
    states = {"active": "有效", "superseded": "旧版本", "completed": "已完成",
              "retracted": "已撤回", "disputed": "有冲突，需向玩家确认"}
    return tuple(Evidence(
        "summary", f"本会话第{fact.item.turn}轮（近期玩家原话优先），{states[fact.status]}，"
        f"{fact.item.subject}：{fact.item.summary}。玩家原话：{fact.item.quote}",
        reference=f"turn:{fact.item.turn}",
    ) for fact in selected[:6])
