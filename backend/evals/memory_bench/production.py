"""The bench, run through the retriever the app actually uses.

    python -m evals.memory_bench.production
    python -m evals.memory_bench.production --sweep   # floor/boost grid

`run.py` compares algorithms in isolation. This seeds real repositories with
the corpus - sessions, segments, the utterance index - and asks every
question through `RetrievalService` with the configured embedder and an
encrypted-on-disk `VectorIndex`, exactly as `/ask` does. If the integration
loses what the algorithm found (a wrong key, a missed sentence, a cut that is
too tight), it shows here and not in `run.py`.

`--sweep` re-ranks the same retrieved candidates under different
`SEMANTIC_FLOOR` and `KEYWORD_BOOST` values, which is how the shipped values
were chosen. Model and corpus stay local; nothing leaves the machine.
"""

from __future__ import annotations

import argparse
import base64
import asyncio
import datetime as dt
import os
import tempfile
import time
from pathlib import Path

from app.config import Settings
from app.core.crypto import build_cipher
from app.models.analysis import ConversationAnalysis
from app.models.ask import SourceKind
from app.models.domain import Segment, Session, TranscriptSpan
from app.models.memory import Memory
from app.models.tasks import Task
from app.models.utterances import Utterance
from app.repositories.blob import LocalBlobStore
from app.repositories.json_repo import JsonRepository
from app.services import retrieval
from app.services.embeddings.factory import build_embedder
from app.services.embeddings.index import VectorIndex
from app.services.retrieval import RetrievalService
from app.services.utterances import UtteranceService
from evals.memory_bench.run import auroc, load_corpus, load_questions

USER = "bench-user"


async def build(root: Path) -> RetrievalService:
    settings = Settings(data_dir=root, embedding_provider="local")
    # A throwaway key: the bench exercises encryption at rest like the app,
    # and nothing it writes outlives the temporary directory.
    cipher = build_cipher(base64.b64encode(os.urandom(32)).decode())
    store = root / "store"

    def repo(name: str, model: type) -> JsonRepository:
        return JsonRepository(store / f"{name}.json", model, cipher=cipher)

    sessions = repo("sessions", Session)
    analyses = repo("analyses", ConversationAnalysis)
    utter_repo = repo("utterances", Utterance)
    utterances = UtteranceService(utterances=utter_repo)

    for c in load_corpus():
        session = Session(id=c.id, user_id=USER, tz="Asia/Kolkata", started_at=c.at)
        await sessions.put(session)
        await analyses.put(
            ConversationAnalysis(id=c.id, session_id=c.id, title=c.title)
        )
        spans = [
            TranscriptSpan(start_s=i * 10.0, end_s=i * 10.0 + 8.0, text=line)
            for i, line in enumerate(c.lines)
        ]
        segment = Segment(
            id=f"seg-{c.id}", session_id=c.id, user_id=USER, seq=0,
            started_at=c.at, duration_s=len(spans) * 10.0,
            mime_type="audio/m4a", size_bytes=1, blob_key=f"b-{c.id}", spans=spans,
        )
        await utterances.rebuild_for_session(session, [segment])
        session.transcript = "\n".join(c.lines)
        await sessions.put(session)

    embedder = build_embedder(settings)
    assert embedder is not None
    return RetrievalService(
        sessions=sessions,
        analyses=analyses,
        memories=repo("memories", Memory),
        tasks=repo("tasks", Task),
        utterances=utter_repo,
        vectors=VectorIndex(
            embedder=embedder,
            store=LocalBlobStore(root / "vectors", cipher=cipher),
        ),
    )


def score(rankings: dict[str, list[str]], tops: dict[str, float]) -> dict[str, float]:
    questions = load_questions()
    hits = rec = cur = n = n_cur = 0.0
    by_kind: dict[str, list[float]] = {}
    answerable, unanswerable = [], []
    for q in questions:
        order = rankings[q["id"]]
        if q["kind"] == "abstain":
            unanswerable.append(tops[q["id"]])
            continue
        answerable.append(tops[q["id"]])
        gold = set(q["gold"])
        hit = 1.0 if gold & set(order[:3]) else 0.0
        recall = len(gold & set(order[:5])) / len(gold)
        hits += hit
        rec += recall
        n += 1
        metric = recall if q["kind"] in ("multi", "advice") else hit
        by_kind.setdefault(q["kind"], []).append(metric)
        if "current" in q:
            shown = next((cid for cid in order if cid in gold), None)
            cur += 1.0 if shown in q["current"] else 0.0
            n_cur += 1
    out = {"hit@3": hits / n, "rec@5": rec / n, "cur": cur / n_cur,
           "abst": auroc(answerable, unanswerable)}
    out |= {k: sum(v) / len(v) for k, v in by_kind.items()}
    return out


async def main(sweep: bool) -> None:
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    started = time.monotonic()
    with tempfile.TemporaryDirectory() as tmp:
        service = await build(Path(tmp))
        questions = load_questions()

        grid = (
            [(f, b) for f in (0.3, 0.4, 0.5, 0.55, 0.6) for b in (0.0, 0.05, 0.1, 0.2)]
            if sweep
            else [(retrieval.SEMANTIC_FLOOR, retrieval.KEYWORD_BOOST)]
        )
        shipped = (retrieval.SEMANTIC_FLOOR, retrieval.KEYWORD_BOOST)
        print("floor boost | hit@3 rec@5 | fact para multi update advice | cur abst | "
              "avg items on never-discussed questions")
        for floor, boost in grid:
            retrieval.SEMANTIC_FLOOR, retrieval.KEYWORD_BOOST = floor, boost
            rankings: dict[str, list[str]] = {}
            tops: dict[str, float] = {}
            padding = []
            for q in questions:
                result = await service.retrieve(q["q"], user_id=USER, limit=10)
                convs = [i for i in result.items if i.kind is SourceKind.CONVERSATION]
                rankings[q["id"]] = [i.id for i in convs]
                tops[q["id"]] = max((i.similarity or 0.0 for i in convs), default=0.0)
                if q["kind"] == "abstain":
                    padding.append(len(convs))
            m = score(rankings, tops)
            print(f"{floor:.2f}  {boost:.2f} | {m['hit@3']:.2f}  {m['rec@5']:.2f} | "
                  f"{m['fact']:.2f} {m['paraphrase']:.2f} {m['multi']:.2f} "
                  f"{m['update']:.2f} {m['advice']:.2f} | {m['cur']:.2f} {m['abst']:.2f} | "
                  f"{sum(padding) / len(padding):.1f}")
        retrieval.SEMANTIC_FLOOR, retrieval.KEYWORD_BOOST = shipped
        # The same service with no embedder: what shipped before P1.
        vectors, service._vectors = service._vectors, None
        rankings, tops = {}, {}
        for q in questions:
            result = await service.retrieve(q["q"], user_id=USER, limit=10)
            convs = [i for i in result.items if i.kind is SourceKind.CONVERSATION]
            rankings[q["id"]] = [i.id for i in convs]
            tops[q["id"]] = convs[0].score if convs else 0.0
        m = score(rankings, tops)
        print(f"keywords    | {m['hit@3']:.2f}  {m['rec@5']:.2f} | "
              f"{m['fact']:.2f} {m['paraphrase']:.2f} {m['multi']:.2f} "
              f"{m['update']:.2f} {m['advice']:.2f} | {m['cur']:.2f} {m['abst']:.2f} |")
        service._vectors = vectors
    print(f"({time.monotonic() - started:.0f} s, {dt.date.today()})")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--sweep", action="store_true")
    asyncio.run(main(parser.parse_args().sweep))
