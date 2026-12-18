"""Reading Hindi and Hinglish questions, with and without a model."""

from __future__ import annotations

import datetime as dt
import json

import pytest

from app.services.hindi import romanise, to_english
from app.services.llm.fake_driver import FakeLLMDriver
from app.services.query import Language, QueryReader, language_of

NOW = dt.datetime(2026, 12, 17, 20, 0, tzinfo=dt.UTC)  # already the 18th in India


@pytest.mark.parametrize(("text", "expected"), [
    ("What did I promise Priya?", Language.ENGLISH),
    ("Is the hostel near the main road?", Language.ENGLISH),
    ("What did Sana say to me?", Language.ENGLISH),
    ("Papa ki surgery kab hai?", Language.HINGLISH),
    ("Priya ko kal bola tha", Language.HINGLISH),
    ("कल क्या हुआ?", Language.HINDI),
])
def test_language(text, expected):
    assert language_of(text) is expected


def test_names_and_everyday_words_survive_the_word_list():
    assert [romanise(w) for w in ("प्रिया", "अनिल", "संजय", "नमकीन")] == [
        "priya", "anil", "sanjay", "namkin",
    ]
    english = to_english("कल मैंने प्रिया से क्या वादा किया था?")
    assert "priya" in english and "promise" in english
    assert "dad" in to_english("Papa ke ghutne ki surgery kab hai?")


async def test_english_never_spends_a_request():
    llm = FakeLLMDriver(responses=[])
    reading = await QueryReader(llm=llm).read(
        "What did I promise yesterday?", tz="Asia/Kolkata", now=NOW
    )
    assert reading.searches == ["What did I promise yesterday?"]
    assert reading.said == (dt.date(2026, 12, 17), dt.date(2026, 12, 17))


async def test_the_model_decides_which_way_kal_points():
    llm = FakeLLMDriver(responses=[json.dumps({
        "english": "What do I have to do tomorrow?", "rephrased": "Tasks for tomorrow",
        "words": ["काम/kaam", "कल", "kab"],
        "due_from": "2026-12-19", "due_to": "nonsense", "said_from": None,
    })])
    reading = await QueryReader(llm=llm).read("Kal kya karna hai?", now=NOW)
    assert reading.due == (dt.date(2026, 12, 19), dt.date(2026, 12, 19))
    assert reading.words == ["काम", "kaam"]
    assert "Kal kya karna hai?" not in reading.searches


async def test_a_dead_model_leaves_the_word_list():
    reading = await QueryReader(llm=FakeLLMDriver(responses=["not json"])).read(
        "पापा की सर्जरी कब है?"
    )
    assert reading.failed and "surgery" in reading.searches[0]


async def test_hindi_question_finds_the_english_conversation_and_dates_count(client, container):
    from app.models.ask import SourceKind
    from app.models.tasks import Task, TaskStatus

    due = dt.date(2026, 12, 19)
    for title, day in (("Renew the insurance", due), ("Budget review", dt.date(2027, 1, 9))):
        await container.tasks_repo.put(Task(
            user_id="u1", title=title, owner="user", due_date=day,
            status=TaskStatus.PENDING, act="commitment", source_session_id="s", source_quote=title,
        ))
    service = container.ask_service._retrieval  # noqa: SLF001
    reader = QueryReader(llm=None)
    found = await service.retrieve(
        "बीमा का क्या हुआ?", user_id="u1", reading=await reader.read("बीमा का क्या हुआ?")
    )
    assert found.items[0].title == "Renew the insurance"

    reading = await reader.read("Kal kya hai?")
    reading.due_from = reading.due_to = due
    found = await service.retrieve("Kal kya hai?", user_id="u1", reading=reading)
    assert [i.title for i in found.items if i.kind is SourceKind.TASK] == ["Renew the insurance"]


def test_kal_is_yesterday_after_a_past_verb_and_tomorrow_otherwise():
    assert "yesterday" in to_english("Kal Priya ne kya bola tha?")
    assert "yesterday" in to_english("कल क्या हुआ था?")
    assert "tomorrow" in to_english("Kal kya karna hai?")
    assert "day after tomorrow" in to_english("परसों क्या है?")


async def test_tomorrow_is_a_deadline_not_a_memory():
    reading = await QueryReader(llm=None).read("What do I have tomorrow?", now=NOW)
    assert reading.due == (dt.date(2026, 12, 18), dt.date(2026, 12, 18))
    assert reading.said is None


async def test_chat_uses_every_word_not_the_first(container):
    from app.models.utterances import Utterance

    at = dt.datetime(2026, 12, 10, 9, 0, tzinfo=dt.UTC)
    for n, text in enumerate([
        "Dad said the weather is lovely",
        "Dad's knee surgery is on the fourteenth",
        "The surgery of the old banyan tree",
    ]):
        await container.utterances_repo.put(Utterance(
            user_id="u1", session_id="s1", text=text, segment_id="g1", seq=n,
            started_at=at, ended_at=at,
        ))
    parser = container.question_parser
    for question in ("dad knee surgery", "Papa ke ghutne ki surgery kab hai?"):
        answer = await parser.answer(question, user_id="u1")
        assert "knee surgery" in answer.utterances[0]["text"], question
        assert answer.resolved.text == question
