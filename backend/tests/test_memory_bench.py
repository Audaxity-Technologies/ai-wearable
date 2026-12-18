"""The memory bench's data must agree with itself.

The bench (`evals/memory_bench/run.py`) loads torch and runs outside pytest;
these checks are the part that can run on every commit: a gold answer naming
a conversation that was renamed or removed would quietly score as a miss for
every algorithm, which reads as "retrieval got worse".
"""

from __future__ import annotations

import json

from evals.memory_bench.run import (
    EXPERIENCES,
    auroc,
    conversation_order,
    experience_units,
    load_corpus,
    load_questions,
    repaired_sources,
    units,
)


def test_corpus_parses_every_conversation_with_lines() -> None:
    conversations = load_corpus()
    assert len(conversations) == 46
    assert all(c.lines for c in conversations)
    assert len({c.id for c in conversations}) == len(conversations)
    times = [c.at for c in conversations]
    assert times == sorted(times)


def test_every_gold_answer_names_a_real_conversation() -> None:
    known = {c.id for c in load_corpus()}
    for q in load_questions():
        assert set(q["gold"]) <= known, q["id"]
        if q["kind"] == "abstain":
            assert not q["gold"], q["id"]
        else:
            assert q["gold"], q["id"]
        if "current" in q:
            assert set(q["current"]) <= set(q["gold"]), q["id"]


def test_windows_cover_every_line() -> None:
    conversations = load_corpus()
    covered = {
        line
        for unit in units(conversations, "window")
        for line in unit.text.split("\n")
    }
    assert covered == {line for c in conversations for line in c.lines}


def test_a_conversation_is_scored_by_its_best_unit() -> None:
    pool = units(load_corpus()[:2], "line")
    scores = [0.0] * len(pool)
    scores[-1] = 5.0
    order, top = conversation_order(pool, scores)
    assert order[0] == pool[-1].conversation
    assert top == 5.0


def test_auroc_reads_as_a_probability() -> None:
    assert auroc([2.0, 3.0], [1.0]) == 1.0
    assert auroc([1.0], [2.0]) == 0.0
    assert auroc([1.0], [1.0]) == 0.5


def test_a_lesson_quoted_from_an_uncited_conversation_gets_cited() -> None:
    conversations = load_corpus()
    record = {
        "decision": "Paid FrameWorks upfront (c05).",
        "outcome": "Late.",
        "lesson": '"Lesson for me: never pay an agency a hundred percent upfront."',
        "lesson_said": True,
        "sources": ["c05"],
    }
    assert repaired_sources(record, conversations) == ["c05", "c14"]


def test_a_citation_to_nothing_is_not_kept() -> None:
    record = {"decision": "x (c99)", "lesson": "", "sources": ["c98"]}
    assert repaired_sources(record, load_corpus()) == []


def test_generated_experiences_only_cite_the_corpus() -> None:
    if not EXPERIENCES.exists():
        return
    known = {c.id for c in load_corpus()}
    data = json.loads(EXPERIENCES.read_text(encoding="utf-8"))
    assert data["experiences"]
    assert {u.conversation for u in experience_units(load_corpus())} <= known
