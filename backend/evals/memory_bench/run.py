"""Memory retrieval bench: which algorithm finds a life's evidence best.

    python -m evals.memory_bench.run            # every algorithm
    python -m evals.memory_bench.run --fast     # keyword-only, no models

The existing retrieval eval (`evals/question_runner.py`) checks that the
question *parser* resolves the right filter. This one asks a different
question: once the candidate set is "everything this person ever said", which
ranker puts the right conversations first? It exists because the product is
moving from "find my task" to "advise me from my own experience", and that
second kind of question shares almost no words with its evidence.

It runs outside pytest on purpose: the dense rankers load torch (20 s here)
and the models are only on this machine's Hugging Face cache. Nothing is
downloaded - `HF_HUB_OFFLINE` is forced - so a missing model is skipped and
reported, never fetched.

## What is compared

Rankers, each over the same units:
- `bm25`      production's field-weighted BM25 (`core.ranking.Scorer`) with the
              production paraphrase table, so the baseline is what ships today.
- `dense:*`   cosine over sentence embeddings, three small local models.
- `hybrid`    reciprocal rank fusion of bm25 and the best dense model.
- `+rerank`   a cross-encoder re-scoring hybrid's top 30.
- `+recency`  hybrid with a third, half-weight ranking by recency.

Units, for the dense rankers:
- `line`      one spoken line, as said.
- `ctx`       the line under a header of when / where / who / what meeting:
              the "contextual retrieval" idea, a line rarely says its own date.
- `window`    three-line windows, stride two, under the same header: the
              grain Omi indexes at (8/6 lines on its longer transcripts).

Conversations are scored by their best unit (MaxP), because the answer to a
question is a conversation the user can open, not a line out of context.

## Metrics

- `hit@3`   any gold conversation among the first three.
- `rec@5`   share of gold conversations among the first five. Advice and
            multi-session questions need several, so this is their number.
- `mrr`     reciprocal rank of the first gold conversation.
- `cur`     update questions only: of the gold conversations, is the first
            one shown a current one rather than an outdated one?
- `abst`    AUROC separating answerable questions from never-discussed ones
            by the top score alone. 0.5 means the score cannot tell "I know"
            from "I am guessing"; that is what a "you never mentioned that"
            answer would have to stand on.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
CORPUS = HERE / "life_corpus.md"
QUESTIONS = HERE / "questions.json"
RESULTS = HERE / "results.md"
EXPERIENCES = HERE / "experiences.json"

TOP_CONVERSATIONS = 5
RERANK_DEPTH = 30

DENSE_MODELS = {
    # name: (hub id, query prefix the model was trained with)
    "minilm": ("sentence-transformers/all-MiniLM-L6-v2", ""),
    "mpnet": ("sentence-transformers/all-mpnet-base-v2", ""),
    "bge-small": (
        "BAAI/bge-small-en-v1.5",
        "Represent this sentence for searching relevant passages: ",
    ),
}
RERANKER = "BAAI/bge-reranker-base"


# --- corpus ---------------------------------------------------------------


@dataclass(frozen=True)
class Conversation:
    id: str
    at: dt.datetime
    place: str
    people: str
    title: str
    lines: tuple[str, ...]

    @property
    def header(self) -> str:
        return (
            f"{self.at:%A %d %B %Y}, {self.place}. "
            f"{self.title}, with {self.people}."
        )


@dataclass(frozen=True)
class Unit:
    conversation: str
    text: str
    header: str


_HEAD = re.compile(r"^## (c\d+) \| ([^|]+)\| ([^|]+)\| ([^|]+)\| (.+)$")


def load_corpus(path: Path = CORPUS) -> list[Conversation]:
    conversations: list[Conversation] = []
    current: dict | None = None
    for raw in path.read_text(encoding="utf-8").splitlines():
        match = _HEAD.match(raw)
        if match:
            if current:
                conversations.append(Conversation(**current))
            cid, at, place, people, title = (g.strip() for g in match.groups())
            current = {
                "id": cid,
                "at": dt.datetime.fromisoformat(at),
                "place": place,
                "people": people,
                "title": title,
                "lines": (),
            }
        elif current and ": " in raw and not raw.startswith("#"):
            current["lines"] = (*current["lines"], raw.strip())
    if current:
        conversations.append(Conversation(**current))
    return conversations


def units(conversations: Sequence[Conversation], grain: str) -> list[Unit]:
    out: list[Unit] = []
    for c in conversations:
        if grain == "window":
            size, stride = 3, 2
            starts = range(0, max(len(c.lines) - size, 0) + 1, stride)
            spans = [c.lines[s : s + size] for s in starts]
            if spans and spans[-1][-1] != c.lines[-1]:
                spans.append(c.lines[-size:])
            for span in spans:
                out.append(Unit(c.id, "\n".join(span), c.header))
        else:
            for line in c.lines:
                out.append(Unit(c.id, line, c.header))
    return out


_CITED = re.compile(r"\bc\d{2}\b")


def repaired_sources(record: dict, conversations: Sequence[Conversation]) -> list[str]:
    """The record's sources, plus what its own text shows it rests on.

    Measured on the first generated set: 3 of 7 records cited fewer
    conversations than they used - an outcome quoted from c14 while citing
    only c05 and c12. A citation list is a claim like any other, so it is
    checked against the text rather than trusted: ids the record names inline,
    and the conversation a quoted lesson actually came from, are added.
    """
    known = {c.id for c in conversations}
    sources = set(record.get("sources", []))
    blob = " ".join(str(record.get(f, "")) for f in ("decision", "outcome", "lesson"))
    sources |= {cid for cid in _CITED.findall(blob) if cid in known}
    quote = record.get("lesson", "").strip("\"“” ")[:40]
    if record.get("lesson_said") and quote:
        sources |= {c.id for c in conversations if quote in " ".join(c.lines)}
    return sorted(sources & known)


def experience_units(conversations: Sequence[Conversation]) -> list[Unit]:
    """One unit per (experience, conversation it rests on).

    A conversation an experience cites is reachable through it, which is the
    point: the question "should I pay upfront?" matches the lesson, and the
    lesson leads to the conversations where it was learnt.
    """
    if not EXPERIENCES.exists():
        return []
    records = json.loads(EXPERIENCES.read_text(encoding="utf-8"))["experiences"]
    out: list[Unit] = []
    for r in records:
        text = " ".join(
            str(r.get(f, "")) for f in ("situation", "decision", "outcome", "lesson")
        )
        text = _CITED.sub("", text)
        for cid in repaired_sources(r, conversations):
            out.append(Unit(cid, text, "Experience"))
    return out


def load_questions(path: Path = QUESTIONS) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8"))["questions"]


# --- rankers --------------------------------------------------------------
#
# A ranker takes a question and returns one score per unit, higher is better.


Ranker = Callable[[str], list[float]]


def bm25_ranker(pool: Sequence[Unit]) -> Ranker:
    from app.core.ranking import Scorer
    from app.services.retrieval import query_concepts, query_terms

    rows = [{"text": u.text, "header": u.header} for u in pool]

    def rank(question: str) -> list[float]:
        terms = query_terms(question)
        if not terms:
            return [0.0] * len(pool)
        scorer = Scorer(rows, query_concepts(terms))
        return [
            scorer.score(i, "text", 1.0)[0] + scorer.score(i, "header", 0.4)[0]
            for i in range(len(pool))
        ]

    return rank


def dense_ranker(name: str, pool: Sequence[Unit], grain: str) -> Ranker:
    from sentence_transformers import SentenceTransformer

    hub_id, prefix = DENSE_MODELS[name]
    model = SentenceTransformer(hub_id, device="cpu")
    texts = [u.text if grain == "line" else f"{u.header}\n{u.text}" for u in pool]
    matrix = model.encode(texts, normalize_embeddings=True, batch_size=64)

    def rank(question: str) -> list[float]:
        vector = model.encode([prefix + question], normalize_embeddings=True)[0]
        return [float(x) for x in matrix @ vector]

    return rank


def weighted_rrf(
    rankings: Sequence[Sequence[float]],
    weights: Sequence[float],
    keys: Sequence[str],
) -> list[float]:
    from app.core.ranking import RRF_K, ordinal_ranks

    fused = [0.0] * len(keys)
    for scores, weight in zip(rankings, weights, strict=True):
        for index, rank in enumerate(ordinal_ranks(scores, keys)):
            fused[index] += weight / (RRF_K + rank + 1)
    return fused


# --- scoring --------------------------------------------------------------


def conversation_order(
    pool: Sequence[Unit], scores: Sequence[float]
) -> tuple[list[str], float]:
    """Conversations best first by their best unit, and the top score."""
    best: dict[str, float] = {}
    for unit, score in zip(pool, scores, strict=True):
        if score > best.get(unit.conversation, float("-inf")):
            best[unit.conversation] = score
    order = sorted(best, key=lambda cid: (-best[cid], cid))
    return order, (best[order[0]] if order else 0.0)


def auroc(positives: Sequence[float], negatives: Sequence[float]) -> float:
    """P(a random answerable top score beats a random unanswerable one)."""
    if not positives or not negatives:
        return float("nan")
    wins = sum(
        1.0 if p > n else 0.5 if p == n else 0.0
        for p in positives
        for n in negatives
    )
    return wins / (len(positives) * len(negatives))


@dataclass
class Row:
    name: str
    by_kind: dict[str, dict[str, float]]
    abstention: float
    misses: list[str]


def evaluate(
    name: str,
    pool: Sequence[Unit],
    score_of: Callable[[dict], list[float]],
    questions: Sequence[dict],
) -> Row:
    sums: dict[str, dict[str, float]] = {}
    counts: dict[str, int] = {}
    answerable: list[float] = []
    unanswerable: list[float] = []
    misses: list[str] = []

    for q in questions:
        order, top = conversation_order(pool, score_of(q))
        if q["kind"] == "abstain":
            unanswerable.append(top)
            continue
        answerable.append(top)
        gold = set(q["gold"])
        first = next((i for i, cid in enumerate(order) if cid in gold), None)
        metrics = {
            "hit@3": 1.0 if first is not None and first < 3 else 0.0,
            "rec@5": len(gold & set(order[:TOP_CONVERSATIONS])) / len(gold),
            "mrr": 1.0 / (first + 1) if first is not None else 0.0,
        }
        if "current" in q:
            shown = next(cid for cid in order if cid in gold)
            metrics["cur"] = 1.0 if shown in q["current"] else 0.0
        if first is None or first >= 3:
            misses.append(q["id"])
        for kind in (q["kind"], "all"):
            bucket = sums.setdefault(kind, {})
            for metric, value in metrics.items():
                if kind == "all" and metric == "cur":
                    continue
                bucket[metric] = bucket.get(metric, 0.0) + value
            counts[kind] = counts.get(kind, 0) + 1

    by_kind = {
        kind: {m: v / counts[kind] for m, v in bucket.items()}
        for kind, bucket in sums.items()
    }
    return Row(name, by_kind, auroc(answerable, unanswerable), misses)


# --- report ---------------------------------------------------------------

KINDS = ("fact", "paraphrase", "multi", "update", "advice")


def render(rows: Sequence[Row], questions: Sequence[dict], seconds: float) -> str:
    n = {k: sum(1 for q in questions if q["kind"] == k) for k in (*KINDS, "abstain")}
    head = "| ranker | all hit@3 | all mrr | " + " | ".join(
        f"{k} ({n[k]})" for k in KINDS
    ) + " | cur | abst |"
    lines = [
        "# Memory retrieval bench - results",
        "",
        f"{len(questions)} questions over {CORPUS.name}; "
        f"{n['abstain']} of them about things never said. "
        f"Generated by `python -m evals.memory_bench.run` in {seconds:.0f} s.",
        "",
        "Per kind: `fact`, `paraphrase` show hit@3; `multi`, `advice` show "
        "rec@5 (they need several conversations); `update` shows hit@3.",
        "",
        head,
        "|" + "---|" * (head.count("|") - 1),
    ]
    for row in rows:
        cells = [
            row.name,
            f"{row.by_kind['all']['hit@3']:.2f}",
            f"{row.by_kind['all']['mrr']:.2f}",
        ]
        for kind in KINDS:
            metric = "rec@5" if kind in ("multi", "advice") else "hit@3"
            cells.append(f"{row.by_kind.get(kind, {}).get(metric, 0.0):.2f}")
        cells.append(f"{row.by_kind.get('update', {}).get('cur', 0.0):.2f}")
        cells.append(f"{row.abstention:.2f}")
        lines.append("| " + " | ".join(cells) + " |")
    lines += ["", "## Missed at top 3", ""]
    for row in rows:
        lines.append(f"- `{row.name}`: {', '.join(row.misses) or 'none'}")
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--fast", action="store_true", help="bm25 only")
    args = parser.parse_args(argv)

    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
    started = time.monotonic()

    conversations = load_corpus()
    questions = load_questions()
    when = {c.id: c.at for c in conversations}
    rows: list[Row] = []

    line_pool = units(conversations, "line")
    bm25 = bm25_ranker(line_pool)
    bm25_cache = {q["id"]: bm25(q["q"]) for q in questions}
    rows.append(evaluate("bm25", line_pool, lambda q: bm25_cache[q["id"]], questions))

    if not args.fast:
        dense_cache: dict[tuple[str, str], dict[str, list[float]]] = {}
        for grain in ("line", "ctx", "window"):
            pool = units(conversations, "window" if grain == "window" else "line")
            for model in DENSE_MODELS:
                try:
                    rank = dense_ranker(model, pool, grain)
                except OSError as error:
                    print(f"skip dense:{model}: not cached ({error})", file=sys.stderr)
                    continue
                cache = {q["id"]: rank(q["q"]) for q in questions}
                dense_cache[(model, grain)] = cache
                rows.append(
                    evaluate(
                        f"dense:{model}/{grain}",
                        pool,
                        lambda q, c=cache: c[q["id"]],
                        questions,
                    )
                )

        # Hybrids are built over the line pool, which every ranker shares.
        dense_rows = [r for r in rows if r.name.startswith("dense:") and not r.name.endswith("/window")]
        if dense_rows:
            best = max(dense_rows, key=lambda r: r.by_kind["all"]["mrr"])
            model, grain = best.name.removeprefix("dense:").split("/")
            dense = dense_cache[(model, grain)]
            keys = [f"{u.conversation}:{i}" for i, u in enumerate(line_pool)]
            recency = [when[u.conversation].timestamp() for u in line_pool]

            hybrid = {
                q["id"]: weighted_rrf(
                    [bm25_cache[q["id"]], dense[q["id"]]], [1.0, 1.0], keys
                )
                for q in questions
            }
            rows.append(
                evaluate(f"hybrid(bm25+{best.name.removeprefix('dense:')})",
                         line_pool, lambda q: hybrid[q["id"]], questions)
            )
            with_recency = {
                q["id"]: weighted_rrf(
                    [bm25_cache[q["id"]], dense[q["id"]], recency],
                    [1.0, 1.0, 0.5],
                    keys,
                )
                for q in questions
            }
            rows.append(
                evaluate("hybrid+recency", line_pool,
                         lambda q: with_recency[q["id"]], questions)
            )

            try:
                from sentence_transformers import CrossEncoder

                cross = CrossEncoder(RERANKER, device="cpu")
            except OSError as error:
                print(f"skip rerank: not cached ({error})", file=sys.stderr)
            else:
                reranked: dict[str, list[float]] = {}
                for q in questions:
                    fused = hybrid[q["id"]]
                    depth = sorted(range(len(fused)), key=lambda i: -fused[i])[:RERANK_DEPTH]
                    pairs = [
                        (q["q"], f"{line_pool[i].header}\n{line_pool[i].text}")
                        for i in depth
                    ]
                    logits = cross.predict(pairs)
                    scores = [float("-inf")] * len(line_pool)
                    for i, logit in zip(depth, logits, strict=True):
                        scores[i] = float(logit)
                    reranked[q["id"]] = scores
                rows.append(
                    evaluate("hybrid+rerank", line_pool,
                             lambda q: reranked[q["id"]], questions)
                )

        experiences = experience_units(conversations)
        if experiences and ("bge-small", "line") in dense_cache:
            pool = line_pool + experiences
            rank = dense_ranker("bge-small", pool, "line")
            cache = {q["id"]: rank(q["q"]) for q in questions}
            rows.append(
                evaluate("dense:bge-small/line+experiences", pool,
                         lambda q: cache[q["id"]], questions)
            )
            bm25_x = bm25_ranker(pool)
            bm25_x_cache = {q["id"]: bm25_x(q["q"]) for q in questions}
            rows.append(
                evaluate("bm25+experiences", pool,
                         lambda q: bm25_x_cache[q["id"]], questions)
            )

    report = render(rows, questions, time.monotonic() - started)
    RESULTS.write_text(report, encoding="utf-8")
    print(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
