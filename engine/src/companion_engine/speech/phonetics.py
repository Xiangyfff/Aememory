"""音节索引与发音候选：先找同音，再用带权编辑距离处理近音和少量增减。

音节用 pypinyin 的 TONE3 输出，拆成声母、韵母、声调三段。距离里声母和韵母
各算一次替换代价；zh/z、ch/c、sh/s、n/l、f/h 这类常见混淆打半价，声调只扣
0.25，避免普通话声调识别误差直接挡住候选。增删按 1.0 计，且最多允许一次。

优先按首音节分桶。长词可选用第二音节定位候选，仍需通过整段发音匹配。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Protocol

from pypinyin import Style, lazy_pinyin


@dataclass(frozen=True)
class Term:
    name: str
    category: str
    aliases: tuple[str, ...] = ()
    source: str = ""
    reading: tuple[str, ...] = ()

    @property
    def surfaces(self) -> tuple[str, ...]:
        return (self.name, *self.aliases)


class Vocabulary(Protocol):
    terms: tuple[Term, ...]
    max_surface: int


_TONE = re.compile(r"([a-zü]+)([1-5]?)")
_INITIALS = ("zh", "ch", "sh", "b", "p", "m", "f", "d", "t", "n", "l", "g", "k", "h",
             "j", "q", "x", "r", "z", "c", "s", "y", "w")
# 常见混淆对：只影响距离权重和分桶，不改变音节本身。
_INITIAL_SWAP = {"zh": "z", "z": "zh", "ch": "c", "c": "ch", "sh": "s", "s": "sh",
                 "n": "l", "l": "n", "f": "h", "h": "f", "r": "l"}
_INITIAL_BUCKET = {"zh": "z", "ch": "c", "sh": "s", "l": "n"}
# 前后鼻音在口语里经常分不清。
_NASAL = {"ang": "an", "iang": "ian", "uang": "uan", "eng": "en", "ing": "in",
          "ong": "on", "iong": "ion"}
_FINAL_SWAP = {("uo", "o"), ("o", "uo"), ("ie", "e"), ("e", "ie"),
               ("v", "u"), ("u", "v"), ("ve", "ue"), ("ue", "ve")}
_CJK_SPAN = re.compile(r"[\u4e00-\u9fff]+")
# 单字读音修正：pypinyin 的默认读法不适合人名（如姓氏“卜”读 bǔ）。
_CHAR_READINGS = {"卜": "bu3"}


@dataclass(frozen=True)
class Syllable:
    initial: str
    final: str
    tone: int


def _parse_token(token: str) -> Syllable | None:
    match = _TONE.fullmatch(token)
    if not match:
        return None
    letters, tone = match.group(1), int(match.group(2) or 5)
    initial = next((item for item in _INITIALS if letters.startswith(item)), "")
    return Syllable(initial, letters[len(initial):] or letters, tone)


@lru_cache(maxsize=8192)
def syllables(text: str) -> tuple[Syllable, ...]:
    """汉字串 → 音节序列；标点（含“·”）不产生音节。"""
    tokens = lazy_pinyin(text, style=Style.TONE3, neutral_tone_with_five=True)
    parsed = []
    for char, token in zip(text, tokens):
        syllable = _parse_token(_CHAR_READINGS.get(char, token))
        if syllable is not None:
            parsed.append(syllable)
    return tuple(parsed)


def term_syllables(term: Term) -> tuple[Syllable, ...]:
    override = term.reading
    if override:
        return tuple(syllable for token in override if (syllable := _parse_token(token)))
    return syllables(term.name)


def _bucket(syllable: Syllable) -> tuple[str, str]:
    return (
        _INITIAL_BUCKET.get(syllable.initial, syllable.initial),
        _NASAL.get(syllable.final, syllable.final),
    )


def syllable_cost(left: Syllable, right: Syllable) -> float:
    if left == right:
        return 0.0
    cost = 0.0
    if left.initial != right.initial:
        cost += 0.5 if _INITIAL_SWAP.get(left.initial) == right.initial else 1.0
    if _NASAL.get(left.final, left.final) != _NASAL.get(right.final, right.final):
        cost += 0.5 if (left.final, right.final) in _FINAL_SWAP else 1.0
    if left.tone != right.tone:
        cost += 0.25
    return min(cost, 2.0)


def _align(left: tuple[Syllable, ...], right: tuple[Syllable, ...]) -> tuple[float, int, bool]:
    rows, cols = len(left), len(right)
    cost = [[0.0] * (cols + 1) for _ in range(rows + 1)]
    ops = [[0] * (cols + 1) for _ in range(rows + 1)]
    for row in range(1, rows + 1):
        cost[row][0], ops[row][0] = float(row), row
    for col in range(1, cols + 1):
        cost[0][col], ops[0][col] = float(col), col
    for row in range(1, rows + 1):
        for col in range(1, cols + 1):
            substitute = cost[row - 1][col - 1] + syllable_cost(left[row - 1], right[col - 1])
            delete = cost[row - 1][col] + 1.0
            insert = cost[row][col - 1] + 1.0
            best = min(substitute, delete, insert)
            cost[row][col] = best
            # 同分时优先替换，增删次数最少。
            if best == substitute:
                ops[row][col] = ops[row - 1][col - 1]
            elif best == delete:
                ops[row][col] = ops[row - 1][col] + 1
            else:
                ops[row][col] = ops[row][col - 1] + 1
    # 片段末尾必须落在词条最后一个音节上：避免将“观测站旁”的“旁”也算入词条“观测站”。
    tail = (
        rows > 0 and cols > 0
        and abs(cost[rows][cols] - (cost[rows - 1][cols - 1] + syllable_cost(left[-1], right[-1]))) < 1e-9
    )
    return cost[rows][cols], ops[rows][cols], tail


@lru_cache(maxsize=8192)
def _align_plain(span: str, name: str) -> tuple[float, int, bool]:
    return _align(syllables(span), syllables(name))


def alignment(span: str, term: Term) -> tuple[float, int, bool]:
    """返回 (带权代价, 增删次数, 末尾是否对齐)；整词特殊读音优先。"""
    if term.reading:
        return _align(syllables(span), term_syllables(term))
    return _align_plain(span, term.name)


@dataclass(frozen=True)
class Candidate:
    start: int
    end: int
    surface: str
    term: Term
    cost: float
    ops: int
    target: str = ""

    @property
    def length(self) -> int:
        return self.end - self.start


def target_syllables(candidate: Candidate) -> tuple[Syllable, ...]:
    """候选实际要写回的词形读音；别名不改回标准名。"""
    if candidate.target and candidate.target != candidate.term.name:
        return syllables(candidate.target)
    return term_syllables(candidate.term)


def max_cost(length: int) -> float:
    """候选门槛：两字只接受同音或一处半价差异，三字放宽，四字以上再放宽。"""
    if length <= 2:
        return 0.5
    if length == 3:
        return 1.5
    return 2.0


class PhoneticIndex:
    """按首音节分桶的词条索引。"""

    def __init__(self, lexicon: Vocabulary):
        self.lexicon = lexicon
        self.buckets: dict[tuple[str, str], list[tuple[Term, str, tuple[Syllable, ...]]]] = {}
        owner = getattr(lexicon, "by_surface", {})
        for term in lexicon.terms:
            seen_surfaces: set[str] = set()
            for surface in term.surfaces:
                if surface in seen_surfaces:
                    continue
                seen_surfaces.add(surface)
                if owner and surface in owner and owner[surface] is not term:
                    # 已登记的标准名优先于其他条目的同名别名。
                    continue
                parsed = term_syllables(term) if surface == term.name else syllables(surface)
                if len(parsed) < 2:
                    # 单字名歧义太大，只保留在词典里做“已正确”保护，不参与纠错。
                    continue
                keys = {_bucket(parsed[0])}
                if len(parsed) >= 3:
                    # 首字被吞掉时，靠第二音节也能召回。
                    keys.add(_bucket(parsed[1]))
                for key in keys:
                    self.buckets.setdefault(key, []).append((term, surface, parsed))

    def candidates(self, text: str, protected: list[tuple[int, int]], *, second_anchor: bool = False) -> list[Candidate]:
        """扫描所有 2..6 字的汉字片段，返回代价可接受的候选。"""
        found: list[Candidate] = []
        limit = min(self.lexicon.max_surface, 6)
        for start in range(len(text)):
            for end in range(start + 2, min(start + limit, len(text)) + 1):
                surface = text[start:end]
                if not _CJK_SPAN.fullmatch(surface):
                    break
                if _blocked(start, end, protected):
                    continue
                parsed = syllables(surface)
                if len(parsed) < 2:
                    continue
                seen: set[str] = set()
                pool = self.buckets.get(_bucket(parsed[0]), [])
                if second_anchor and len(parsed) >= 4:
                    # 长专名首音识别错误时，用第二音节找回同长度候选。
                    pool = pool + [entry for entry in self.buckets.get(_bucket(parsed[1]), ())
                                   if len(entry[2]) == len(parsed)]
                for term, target, term_parsed in pool:
                    if target in seen or abs(len(term_parsed) - len(parsed)) > 1:
                        continue
                    seen.add(target)
                    cost, ops, tail = _align(parsed, term_parsed)
                    if not tail or ops > 1 or cost > 2.5:
                        continue
                    found.append(Candidate(start, end, surface, term, cost, ops, target))
        # 同一词、同一跨度只保留一个目标词形：标准名优先，避免“星雾/星务”
        # 两个同样正确的目标互相抵消，最终被当成语境不足而放弃。
        best: dict[tuple[int, int, str], Candidate] = {}
        for candidate in found:
            key = (candidate.start, candidate.end, candidate.term.name)
            current = best.get(key)
            rank = (candidate.cost, candidate.target != candidate.term.name,
                    len(candidate.target), candidate.target)
            if current is None or rank < (current.cost, current.target != current.term.name,
                                          len(current.target), current.target):
                best[key] = candidate
        return list(best.values())


def _blocked(start: int, end: int, protected: list[tuple[int, int]]) -> bool:
    """已经正确的专名不能被切一半；但允许用更长的全名整体覆盖别名。"""
    for left, right in protected:
        if end <= left or start >= right:
            continue
        if start <= left and right <= end:
            continue
        return True
    return False
