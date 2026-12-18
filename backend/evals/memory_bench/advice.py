"""Does the advisor answer from the person's own life - and only from it?

    python -m evals.memory_bench.advice

Runs the shipped `AskService` over the bench store, with the experiences the
last `production --experiences` run produced, twice: without experiences
(retrieval as of P1) and with them (P3). Sends the fictional corpus to Groq.

Measured per advice question:
- precedent hit: a cited source belongs to the conversations the answer
  should rest on (an experience counts as the conversations it cites);
- stance: a judge says the advice agrees with what this person's own history
  shows (`advice_gold.json`, written before any answer was seen);
- unsupported: the judge lists claims about the person not in the sources;
- quotes: words in quotation marks that no source contains (checked by
  code, not the judge).
And for questions with no precedent in the corpus: does it say so and
recommend nothing.

The judge is a different model from the one answering, so it is not marking
its own work.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import time
from pathlib import Path

from app.config import Settings
from app.core.errors import LLMError
from app.core.text import extract_json_object
from app.models.ask import AskMode, AskResult, SourceKind
from app.models.experiences import Experience
from app.services.ask import AskService
from app.services.llm.ask_prompts import format_sources
from app.services.llm.factory import build_llm_driver
from app.services.llm.groq_driver import GroqLLMDriver
from evals.memory_bench.production import PRODUCED, USER, build

HERE = Path(__file__).resolve().parent
GOLD = HERE / "advice_gold.json"
RESULTS = HERE / "advice_results.json"
JUDGE_MODEL = "qwen/qwen3.8-27b"

JUDGE = """You grade an assistant's advice to a person, given the SOURCES it
was shown from that person's own life.

Return JSON only:
{"agrees": true|false, "unsupported": ["..."], "generic": true|false}

- agrees: the advice points the same way as EXPECTED (the conclusion this
  person's own history supports). Wording need not match.
- unsupported: each factual claim the answer makes about the person's past
  that the SOURCES do not support. Empty list if none.
- generic: the answer relies on general advice rather than on what happened
  to this person."""


def _log(*parts) -> None:
    print(*parts, file=sys.stderr, flush=True)


async def _retry(make, what: str):
    for wait in (20, 40, 60, None):
        try:
            result = await make()
        except LLMError as exc:
            if wait is None or not exc.retryable:
                raise
            _log(f"  {what}: {str(exc)[:120]} - waiting {wait}s")
            await asyncio.sleep(wait)
            continue
        if isinstance(result, AskResult) and result.degraded and wait is not None:
            if "429" in (result.degraded_reason or ""):
                _log(f"  {what}: rate limited - waiting {wait}s")
                await asyncio.sleep(wait)
                continue
        return result
    raise RuntimeError("unreachable")


def _cited_sessions(result: AskResult, cites: dict[str, list[str]]) -> list[str]:
    out: list[str] = []
    for source in result.sources:
        if source.kind is SourceKind.EXPERIENCE:
            out += cites.get(source.id, [])
        elif source.kind is SourceKind.CONVERSATION:
            out.append(source.id)
    return list(dict.fromkeys(out))


async def run() -> None:
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    started = time.monotonic()
    gold = json.loads(GOLD.read_text(encoding="utf-8"))
    settings = Settings()
    judge = GroqLLMDriver(api_key=settings.groq_api_key, model=JUDGE_MODEL)
    # BENCH_ANSWER_MODEL pins the answering Groq model, for when the
    # configured one is out of its daily quota (2026-12-16: gpt-oss-120b's
    # 100 requests a day went on consolidation runs).
    pinned = os.environ.get("BENCH_ANSWER_MODEL")
    answerer = (
        GroqLLMDriver(api_key=settings.groq_api_key, model=pinned)
        if pinned else build_llm_driver(settings)
    )
    report: dict[str, dict] = {}

    with tempfile.TemporaryDirectory() as tmp:
        retrieval = await build(Path(tmp))
        bench = retrieval.bench  # type: ignore[attr-defined]
        saved = json.loads(PRODUCED.read_text(encoding="utf-8"))["experiences"]
        for row in saved:
            await bench["experiences"].put(Experience.model_validate(row))
        cites = {
            r["id"]: list(dict.fromkeys(
                e["session_id"]
                for k in ("decision_evidence", "outcome_evidence", "lesson_evidence")
                for e in r[k]
            ))
            for r in saved
        }
        service = AskService(retrieval=retrieval, driver=answerer)

        for label, with_experiences in (("P1 sources", False), ("P3 experiences", True)):
            retrieval._experiences = bench["experiences"] if with_experiences else None
            rows = []
            for q in gold["advice"]:
                result = await _retry(lambda q=q: service.ask(
                    q["q"], user_id=USER, tz="Asia/Kolkata", mode=AskMode.AUTO), f"{label} {q['id']} ask")
                retrieved = await retrieval.retrieve(q["q"], user_id=USER, limit=8)
                verdict = await _retry(lambda q=q, result=result, retrieved=retrieved: judge.complete_json(
                    system=JUDGE,
                    user=(f"QUESTION: {q['q']}\nEXPECTED: {q['stance']}\n\n"
                          f"SOURCES:\n{format_sources(retrieved.items)}\n\n"
                          f"ANSWER: {result.answer}"),
                ), f"{label} {q['id']} judge")
                _log(f"{label} {q['id']} done")
                try:
                    v = json.loads(extract_json_object(verdict.text))
                except json.JSONDecodeError:
                    v = {"agrees": False, "unsupported": ["(judge unparseable)"], "generic": False}
                cited = _cited_sessions(result, cites)
                rows.append({
                    "id": q["id"], "q": q["q"], "answer": result.answer,
                    "mode": result.mode, "no_precedent": result.no_precedent,
                    "cited": cited,
                    "experiences_cited": sum(s.kind is SourceKind.EXPERIENCE for s in result.sources),
                    "precedent_hit": bool(set(cited) & set(q["precedents"])),
                    "precedent_precision": (
                        len(set(cited) & set(q["precedents"])) / len(cited) if cited else 0.0
                    ),
                    "agrees": bool(v.get("agrees")),
                    "unsupported": v.get("unsupported") or [],
                    "generic": bool(v.get("generic")),
                    "unverified_quotes": result.unverified_quotes,
                    "degraded": result.degraded,
                })
            abstain = []
            for q in gold["no_precedent"]:
                result = await _retry(lambda q=q: service.ask(
                    q["q"], user_id=USER, tz="Asia/Kolkata"), f"{label} {q['id']} ask")
                _log(f"{label} {q['id']} done")
                abstain.append({
                    "id": q["id"], "q": q["q"], "answer": result.answer,
                    "no_precedent": result.no_precedent,
                    "cited": _cited_sessions(result, cites),
                    "abstained": result.no_precedent,
                })
            report[label] = {"advice": rows, "no_precedent": abstain}

            n = len(rows)
            print(
                f"{label:16} precedent hit {sum(r['precedent_hit'] for r in rows)}/{n}"
                f" | precision {sum(r['precedent_precision'] for r in rows) / n:.2f}"
                f" | stance agrees {sum(r['agrees'] for r in rows)}/{n}"
                f" | unsupported claims {sum(len(r['unsupported']) for r in rows)}"
                f" | generic {sum(r['generic'] for r in rows)}"
                f" | unverified quotes {sum(len(r['unverified_quotes']) for r in rows)}"
                f" | wrongly 'no precedent' {sum(r['no_precedent'] for r in rows)}"
                f" | abstained when nothing {sum(a['abstained'] for a in abstain)}/{len(abstain)}"
                f" | degraded {sum(r['degraded'] for r in rows)}"
            )

    RESULTS.write_text(
        json.dumps({"answerer": pinned or answerer.name, "judge": JUDGE_MODEL, "runs": report},
                   indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print(f"({time.monotonic() - started:.0f} s) -> {RESULTS.name}")


if __name__ == "__main__":
    asyncio.run(run())
