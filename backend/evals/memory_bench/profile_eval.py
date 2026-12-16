"""P6 on the bench: Kabir's routines, and the profile written from his year.

    python -m evals.memory_bench.profile_eval

Seeds the fictional corpus with its people and places, loads the P3
experiences from `experiences_production.json`, runs one profile refresh
through the configured LLM chain, and then:

- checks the routines against what the corpus was written to contain;
- checks the profile for what it must say (`MUST`) and what it must never
  put in Kabir's mouth (`NEVER`: Ishaan's view of operations);
- asks a judge model, per line, whether its cited evidence supports it,
  whether it is about Kabir, and whether it is generic filler.

Sends the fictional corpus to Groq. Writes `profile_results.json`.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import sys
import tempfile
from pathlib import Path

from app.config import Settings
from app.core.errors import LLMError
from app.core.text import extract_json_object
from app.models.domain import Participation, Segment, Session, TranscriptSpan
from app.models.experiences import Experience
from app.models.people import Person
from app.models.places import CoarsePlace, SessionPlace
from app.models.profile import ProfileLine, ProfileState, Routine, RoutineStatus
from app.models.utterances import Utterance
from app.repositories.json_repo import JsonRepository
from app.services.llm.factory import build_llm_driver
from app.services.fallback import cooldown_for
from app.services.llm.groq_driver import GroqLLMDriver
from app.services.profile import ProfileService
from app.services.utterances import UtteranceService
from evals.memory_bench.production import PRODUCED
from evals.memory_bench.run import load_corpus

USER = "bench-user"
HERE = Path(__file__).resolve().parent
JUDGE_MODEL = "qwen/qwen3.8-27b"
JUDGE_BATCH = 5
#: The bench's "today": the last conversation is 16 November.
NOW = dt.datetime(2026, 11, 20, 12, tzinfo=dt.UTC)
NOT_PLACES = {"Phone", "Zoom"}

#: Each: a name, and words any one of which a line must contain.
MUST = {
    "pays in milestones": ["milestone"],
    "trial before hiring": ["trial"],
    "does not underprice": ["underpric", "serious ones pay", "price"],
    "Riya": ["riya"],
    "Maa": ["maa"],
}
NEVER = {"Ishaan's dislike of follow-ups": ["follow-up", "follow up", "operations is not"]}
ROUTINES = {
    "Tuesday mornings with Riya, now": (1, "Riya", RoutineStatus.ACTIVE),
    "Monday mornings with Riya, until August": (0, "Riya", RoutineStatus.LAPSED),
}

JUDGE = """You check lines of a profile written about Kabir, each with the
evidence it cites. For each line answer:
- supported: the evidence shows it (true/false).
- about_kabir: it describes Kabir or his relationship with someone ("Riya
  is your cofounder" counts) - false only if it puts someone else's view,
  habit or words on Kabir (true/false).
- generic: it would fit almost anyone ("you value hard work") (true/false).
- lasting: it describes something that holds over time - a rule, lesson,
  preference, rhythm or relationship - not a one-off event (true/false).
JSON only: {"verdicts": [{"n": int, "supported": bool, "about_kabir": bool,
"generic": bool, "lasting": bool, "why": str}]}"""


def _log(*parts) -> None:
    print(*parts, file=sys.stderr, flush=True)


async def seed(root: Path) -> ProfileService:
    def repo(name: str, model: type) -> JsonRepository:
        return JsonRepository(root / f"{name}.json", model)

    sessions = repo("sessions", Session)
    utterances = repo("utterances", Utterance)
    people = repo("people", Person)
    index = UtteranceService(utterances=utterances)
    await people.put(Person(id="p-kabir", user_id=USER, canonical_name="Kabir", is_self=True))
    for c in load_corpus():
        names = [n.strip() for n in c.people.split(",")]
        session = Session(
            id=c.id, user_id=USER, tz="Asia/Kolkata", started_at=c.at, title=c.title,
            transcript="\n".join(c.lines),
            participants=[Participation(person_id=f"p-{n.lower()}", name=n) for n in names],
            places=(
                [] if c.place in NOT_PLACES
                else [SessionPlace(place=CoarsePlace(label=c.place), seconds=600)]
            ),
        )
        await sessions.put(session)
        await index.rebuild_for_session(session, [Segment(
            id=f"g-{c.id}", session_id=c.id, user_id=USER, seq=0, started_at=c.at,
            duration_s=len(c.lines) * 10.0, mime_type="audio/m4a", size_bytes=1,
            blob_key=f"b-{c.id}",
            spans=[TranscriptSpan(start_s=i * 10.0, end_s=i * 10.0 + 8, text=t)
                   for i, t in enumerate(c.lines)],
        )])
    experiences = repo("experiences", Experience)
    for row in json.loads(PRODUCED.read_text(encoding="utf-8"))["experiences"]:
        await experiences.put(Experience.model_validate(row))
    return ProfileService(
        lines=repo("profile", ProfileLine), routines=repo("routines", Routine),
        state=repo("state", ProfileState), sessions=sessions, utterances=utterances,
        experiences=experiences, people=people, llm=build_llm_driver(Settings()),
        clock=lambda: NOW,
    )


def _evidence(line: ProfileLine, routines: dict[str, Routine], exps: dict[str, Experience],
              people: str = "") -> str:
    parts = [e.text for e in line.evidence]
    parts += [routines[r].description for r in line.routine_ids if r in routines]
    parts += [f"Decided: {exps[x].decision}. Outcome: {exps[x].outcome}. Lesson: {exps[x].lesson}"
              for x in line.experience_ids if x in exps]
    if line.section.value == "people" or not parts:
        parts.append(f"(who he talks with, how often, and about what) {people}")
    return " | ".join(parts)


async def run() -> None:
    settings = Settings()
    with tempfile.TemporaryDirectory() as tmp:
        service = await seed(Path(tmp))
        started = dt.datetime.now()
        report = await service.refresh(USER)
        _log("refresh", report.model_dump(), f"{(dt.datetime.now() - started).seconds}s")
        lines = await service.profile(USER)
        routines = await service.routines(USER)
        exps = {e.id: e for e in await service._experiences.list(user_id=USER)}
        sessions = await service._sessions.list(user_id=USER)
        people = "; ".join(
            f"{p['name']}: {p['count']} conversations, {p['first']:%B %Y} to {p['last']:%B %Y}"
            + (f", talked about: {', '.join(p['about'])}" if p["about"] else "")
            for p in service._people_summary(sessions, {"kabir"})
        )

    by_id = {r.id: r for r in routines}
    routine_checks = {
        name: any(r.weekday == day and who in r.people and r.status is status for r in routines)
        for name, (day, who, status) in ROUTINES.items()
    }
    text = [ln.text.lower() for ln in lines]
    must = {k: any(any(w in t for w in words) for t in text) for k, words in MUST.items()}
    never = {k: [ln.text for ln in lines if any(w in ln.text.lower() for w in words)]
             for k, words in NEVER.items()}

    judge = GroqLLMDriver(api_key=settings.groq_api_key, model=JUDGE_MODEL)
    verdicts: list[dict] = []
    numbered = list(enumerate(lines, 1))
    # The judge's free tier allows 1,000 output tokens a minute: small
    # batches, and a wait when it says so.
    for i in range(0, len(numbered), JUDGE_BATCH):
        batch = "\n".join(
            f"{n}. LINE: {ln.text}\n   EVIDENCE: {_evidence(ln, by_id, exps, people)}"
            for n, ln in numbered[i:i + JUDGE_BATCH]
        )
        for attempt in range(6):
            try:
                answer = await judge.complete_json(system=JUDGE, user=batch)
                break
            except LLMError as exc:
                if attempt == 5:
                    raise
                _log("judge waits:", str(exc)[:120])
                await asyncio.sleep(cooldown_for(str(exc)) or 30)
        verdicts += json.loads(extract_json_object(answer.text or "{}")).get("verdicts", [])

    out = {
        "model": getattr(service._llm, "name", "?"),
        "report": report.model_dump(),
        "routines": [r.description + f" [{r.status.value}]" for r in routines],
        "routine_checks": routine_checks,
        "must": must, "never": never,
        "lines": [
            {"section": ln.section.value, "text": ln.text, "quote": ln.quote,
             "support": ln.support, "sessions": ln.source_session_ids,
             "verdict": next((v for v in verdicts if v.get("n") == n), None)}
            for n, ln in enumerate(lines, 1)
        ],
        "summary": {
            "lines": len(lines),
            "supported": sum(bool(v.get("supported")) for v in verdicts),
            "about_kabir": sum(bool(v.get("about_kabir")) for v in verdicts),
            "generic": sum(bool(v.get("generic")) for v in verdicts),
            "lasting": sum(bool(v.get("lasting")) for v in verdicts),
            "tentative": sum(ln.tentative for ln in lines),
            "with_quote": sum(bool(ln.quote) for ln in lines),
        },
    }
    (HERE / "profile_results.json").write_text(
        json.dumps(out, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(json.dumps({k: out[k] for k in ("routines", "routine_checks", "must", "never",
                                          "summary")}, indent=2, ensure_ascii=False))
    for row in out["lines"]:
        v = row["verdict"] or {}
        print(f"- [{row['section']}] {row['text']}  (support {row['support']}; "
              f"supported={v.get('supported')} kabir={v.get('about_kabir')} "
              f"generic={v.get('generic')} lasting={v.get('lasting')})")


if __name__ == "__main__":
    asyncio.run(run())
