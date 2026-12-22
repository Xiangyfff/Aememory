"""本轮口语要求与播报边界。工具调用及其原始资料始终完整保留。"""
import re

_DETAIL = re.compile(
    r"详细|细说|仔细说|展开|具体讲|讲讲故事|从头讲|讲完整|完整.{0,6}(?:攻略|流程|故事|介绍|说|讲)"
    r"|一步步|一步一步|逐[个条项]|列[出举]|全部|所有|分别|对比|比较一下|长一点|多说|分步骤|原文|原话|复述|翻译"
)
_SHORT = re.compile(r"不用详细|不必详细|别展开|简短|简单说|一句话|别说那么多|长话短说|不要多说|别多说")
_LANGUAGE = re.compile(r"发音|读音|怎么读|怎么念|念对|读对|纠[正错]|转写|识别成|听成|听到我说|拼音|原话|复述")
_END = re.compile(r"[。！？!?；;\n]+")


def _boundary(text: str) -> int | None:
    # 语音流可能在「？」和后引号之间断开。引用中的问号不能结束整句。
    for match in _END.finditer(text):
        before = text[:match.start()]
        if any(before.count(left) > before.count(right) for left, right in
               (("“", "”"), ("「", "」"), ("『", "』"), ("（", "）"))):
            continue
        return match.end()
    return None



# 只跳过明确的转写说明，避免把正常的反问、剧情台词和事实更正当成错词说明。
_ASR_NOTE = re.compile(
    r"^(?:[“「‘][^”」’\n]{1,12}[”」’](?:(?:应该是|应是|是|我按|可能是|应该指)[“「‘][^”」’\n]{1,12}"
    r"[”」’](?:吧|理解)?[。！？!?]|.{0,12}语音转错)"
    r"|先更正一下[，,]是.{1,12}[，,]不是[“「‘])"
)


class ReplyStyle:
    def __init__(self, question: str, *, visual: bool, multiple: bool):
        self.brief = bool(_SHORT.search(question))
        self.detailed = not self.brief and bool(
            multiple or _DETAIL.search(question) or re.search(r"[？?]\s*(?:还有|另外|顺便|以及)", question))
        self.language = bool(_LANGUAGE.search(question))
        # 只在完整句结束时收口，为角色接话留出第三句。
        self.max_sentences, self.stop_after, self.soft_limit = (2, 46, 64) if self.brief else (3, 75, 96)
        if "一句话" in question:
            self.max_sentences = 1
        self.visual = visual
        self._pending = ""
        self._spoken = ""
        self._sentences = 0
        self._done = False

    def instructions(self) -> str:
        rules = []
        if not self.language:
            rules.append("按玩家整句的意思直接接话。直接使用正确专名，不复述错词、不评价发音或转写。"
                         "能从上下文听懂就直接回答，别只说‘你说的是某某吧’。问缺装备怎么办，先给有依据的替代方案。"
                         "听不清且歧义会改变答案时再请玩家澄清。")
        if self.detailed:
            rules.append("按要求讲清各项，保留必要条件。")
        elif self.brief:
            rules.append("只用一句话答到点上。" if self.max_sentences == 1 else
                         "简短回答，通常一两句、合计20到50个字，不展开或追问。")
        else:
            rules.append("实时语音，通常35到80个字，最多三句。先接住对方的话，有问题先回答，简单回应可以更短。"
                         "玩家只说了打算时，可以顺着他的兴致问一个关键问题；信息够了就提出一个具体建议或说说自己的想法。"
                         "结合刚聊过的内容和已确认的画面，别重复问，也别每轮都用问句收尾。")
        if self.visual:
            rules.append("只用本轮确认的画面信息。没有看清就说明无法确认。"
                         "看风景时挑一处触动你的细节，说你自己的感受或联想，别逐项报幕。"
                         "玩家明确要找东西、读数字或描述细节时再按需说清。")
        return "\n" + "".join(rules)

    def feed(self, text: str, *, final: bool = False) -> str:
        """只向字幕和语音发送同一份确定的文本，绝不从数字或句子中间截断。"""
        if self._done:
            return ""
        if self.detailed:
            self._spoken += text
            return text
        self._pending += text
        start = len(self._spoken)
        while self._pending:
            end = _boundary(self._pending)
            if end is None:
                if not final:
                    break
                end = len(self._pending)
            sentence = self._pending[:end].strip()
            rest = self._pending[end:]
            if not self._spoken and not self.language and _ASR_NOTE.match(sentence):
                if not rest.strip() and not final:
                    break
                if rest.strip():
                    self._pending = rest
                    continue
            self._pending = rest
            if not sentence:
                continue
            if (len(self._spoken) >= 12 and len(self._spoken) + len(sentence) > self.soft_limit
                    and not self._spoken.startswith(("先纠正", "先更正", "先说明"))):
                self._done = True
                break
            if sentence.endswith(("；", ";")):
                sentence = sentence[:-1] + "。"
            self._spoken += sentence
            self._sentences += 1
            if self._sentences >= self.max_sentences or len(self._spoken) >= self.stop_after:
                self._done = True
                break
        return self._spoken[start:]

    @property
    def spoken(self) -> str:
        return self._spoken
