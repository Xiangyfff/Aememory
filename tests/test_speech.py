"""Offline checks for the generic speech pipeline."""
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest

from companion_engine.context.reply_style import ReplyStyle
from companion_engine.providers.chat import bounded_request
from companion_engine.runtime import turn_service, voice_session as voice
from companion_engine.runtime.conversation import Conversation
from companion_engine.speech.contracts import Correction, PlainSpeech, SpeechContext
from companion_engine.speech.phonetics import PhoneticIndex, Term
from companion_engine.speech.ranking import choose


def test_ambiguous_phonetics_require_evidence():
    terms = (Term("星雾", "名称"), Term("星务", "名称"))
    index = PhoneticIndex(SimpleNamespace(terms=terms, max_surface=2))
    matches = index.candidates("星物", [])
    assert choose(matches, SpeechContext(), intent=1) is None
    context = SpeechContext(True, ("星雾",), "星雾")
    assert choose(matches, context, intent=1).term.name == "星雾"


class ExampleSpeech(PlainSpeech):
    def hotwords(self, context):
        return ("星雾",)

    async def correct(self, text, context):
        return Correction(text.replace("星物", "星雾"))


@pytest.mark.parametrize("adapter, words, expected", [
    (PlainSpeech(), (), "星物在哪？"),
    (ExampleSpeech(), ("星雾",), "星雾在哪？"),
])
def test_final_transcript_is_shared(adapter, words, expected):
    async def check():
        conversation = Conversation(speech_adapter=adapter)
        state = SimpleNamespace(conversation=conversation, rag=None, http_client=AsyncMock())
        socket = SimpleNamespace(app=SimpleNamespace(state=state), send_json=AsyncMock())
        session = voice.VoiceSession(socket, conversation, voice.StreamingAsrConfig("test"))
        turn = uuid4()
        with patch.object(voice, "transcribe_stream", AsyncMock(return_value="星物在哪？")) as asr, patch.object(
                turn_service, "generate_reply", AsyncMock(return_value="去观测站。")) as model:
            await session.control(json.dumps(dict(type="start", turn_id=str(turn))))
            await session.binary(voice.HEADER.pack(voice.PCM, turn.bytes, 0) + bytes(voice.PCM_FRAME_BYTES))
            await session.control(json.dumps(dict(type="finish", turn_id=str(turn), frames=1,
                                                  keep_frames=1, has_image=False)))
            await asyncio.wait_for(session.worker, 5)
            frames = [call.args[0] for call in socket.send_json.await_args_list]
            assert asr.await_args.kwargs["hotwords"] == words
            assert [f["text"] for f in frames if f["type"] == "transcript_final"] == [expected]
            assert expected in model.await_args.args[1].question_text()
            assert conversation.history[-1][0] == expected
    asyncio.run(check())


def test_request_budget_keeps_question_and_tool_exchange():
    rows = [{"role": "system", "content": "rules"}, {"role": "user", "content": "x" * 600},
            {"role": "assistant", "content": "prior"}, {"role": "user", "content": "current"},
            {"role": "assistant", "content": "", "tool_calls": [{"id": "a"}]},
            {"role": "tool", "tool_call_id": "a", "content": "result"}]
    body = {"messages": rows}
    assert bounded_request(body, 400)["messages"] == [rows[0], *rows[3:]]
    with pytest.raises(ValueError):
        bounded_request(body, 30)


@pytest.mark.parametrize("streamed", [True, False])
def test_spoken_text_matches_answer(streamed):
    chunks = ["“新物”应", "该是“星雾”吧。", "去观测站。", "先选好观测点。", "我再从头讲讲。", "第四句。"]
    updates = []

    async def model(client, context, publish, **kwargs):
        if publish:
            for text in chunks:
                await publish(text)
        return "".join(chunks)

    async def receive(_, delta):
        updates.append(delta)

    with patch.object(turn_service, "generate_reply", model):
        result = asyncio.run(turn_service.run_turn(
            None, Conversation(), "星雾去哪看？", receive if streamed else None))
    assert result.answer == "去观测站。先选好观测点。我再从头讲讲。"
    if streamed:
        assert "".join(updates) == result.answer


def test_short_replies_keep_quoted_facts_and_allow_detail():
    for question, text in [
        ("详细讲讲你的故事", "第一句。第二句。第三句。"),
        ("你听成什么了？", "“新物”应该是“星雾”吧。你刚才没说完。"),
        ("这是什么地方？", "“远方”是我给它起的名字。你还记得吗？"),
        ("怎么配？", "暴击率先到70.5%。"),
    ]:
        style = ReplyStyle(question, visual=False, multiple=False)
        assert style.feed(text, final=True) == text


@pytest.mark.parametrize("question,expected", [
    ("一句话回答", "甲。"),
    ("请简短回答", "甲。乙。"),
    ("你好", "甲。乙。丙。"),
    ("请详细讲解", "甲。乙。丙。丁。"),
])
def test_reply_length_modes(question, expected):
    style = ReplyStyle(question, visual=False, multiple=False)
    assert style.feed("甲。乙。丙。丁。", final=True) == expected


def test_alias_ownership_and_deduplication():
    first = Term("星雾", "名称", aliases=("星务", "星物"))
    second = Term("星物", "名称")
    index = PhoneticIndex(SimpleNamespace(terms=(first, second), max_surface=2, by_surface={"星物": second}))
    matches = index.candidates("星务", [])
    assert sorted((m.term.name, m.target) for m in matches) == [("星物", "星物"), ("星雾", "星雾")]
    # 允许完整别名匹配，但不能截取已保护词的一部分。
    assert not index.candidates("星务站", [(0, 3)])
