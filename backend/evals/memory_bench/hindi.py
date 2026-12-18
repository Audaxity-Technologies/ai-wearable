"""The same 44 questions, asked the way an Indian user asks them.

    python -m evals.memory_bench.hindi            # English, Hinglish, Hindi
    python -m evals.memory_bench.hindi --read     # ...read by the LLM first

The corpus and gold are the bench's own; only the question's language
changes, so any drop is the language's doing. `--read` sends the invented
questions to the configured LLM and caches its readings beside this file.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

from app.config import Settings
from app.models.ask import SourceKind
from evals.memory_bench.production import USER, build, score
from evals.memory_bench.run import load_questions

HERE = Path(__file__).resolve().parent
HINDI = HERE / "questions_hi.json"
READ = HERE / "questions_read.json"


async def main(read: bool, words: bool = False) -> None:
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    hindi = json.loads(HINDI.read_text(encoding="utf-8"))
    questions = load_questions()
    reader = None
    if read or words:
        from app.services.llm.factory import build_reader_driver
        from app.services.query import QueryReader, QueryReading

        # `--words`: no model at all, the word list only.
        reader = QueryReader(llm=build_reader_driver(Settings()) if read else None)
        saved = {}
        if read and READ.exists():
            saved = json.loads(READ.read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory() as tmp:
        service = await build(Path(tmp))
        print("asked in  | hit@3 rec@5 | fact para multi update advice | abst | unread")
        for name, pick in (
            ("English", lambda q: q["q"]),
            ("Hinglish", lambda q: hindi[q["id"]][0]),
            ("Hindi", lambda q: hindi[q["id"]][1]),
        ):
            rankings: dict[str, list[str]] = {}
            tops: dict[str, float] = {}
            unread = 0
            for q in questions:
                text = pick(q)
                kwargs = {}
                if reader is not None:
                    if text in saved:
                        reading = QueryReading.model_validate(saved[text])
                    else:
                        reading = await reader.read(text)
                        if not reading.failed:
                            saved[text] = reading.model_dump(mode="json")
                            READ.write_text(
                                json.dumps(saved, ensure_ascii=False, indent=1),
                                encoding="utf-8",
                            )
                    unread += reading.failed
                    kwargs["reading"] = reading
                result = await service.retrieve(text, user_id=USER, limit=10, **kwargs)
                found = [i for i in result.items if i.kind is SourceKind.CONVERSATION]
                rankings[q["id"]] = [i.id for i in found]
                tops[q["id"]] = max((i.similarity or 0.0 for i in found), default=0.0)
            m = score(rankings, tops)
            print(f"{name:9} | {m['hit@3']:.2f}  {m['rec@5']:.2f} | {m['fact']:.2f} "
                  f"{m['paraphrase']:.2f} {m['multi']:.2f} {m['update']:.2f} "
                  f"{m['advice']:.2f} | {m['abst']:.2f} | {unread}")


if __name__ == "__main__":
    asyncio.run(main("--read" in sys.argv, "--words" in sys.argv))
