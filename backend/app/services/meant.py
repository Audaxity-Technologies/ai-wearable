"""Sentences that have the grammar of a plan and are not one.

Prompt rules 17 and 18 say this to the model, and the main model follows
them. The backup models, which answer whenever the main one is busy, mostly
do not: they turned "say I tell it to remind me at 4" into a reminder with
the rule in front of them. So the shapes that can be recognised for certain
are also checked here, whichever model answered.

Only certain shapes belong here. Anything needing judgement ("I could make
one") stays in the prompt, because a pattern that is wrong once silently
loses something the user really promised.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from app.core.text import normalise
from app.models.analysis import AnalysisItem, SpeechAct
from app.services.dedupe import content_words, dates_agree

#: "Say I tell it to ...": an introduction, the act of telling, and who is
#: told or what will come of it. Both halves are required: "जैसे" alone is
#: also "as soon as", and "I told him" alone is an ordinary sentence.
_EXAMPLE = re.compile(
    r"(?<!\S)(?:जैसे|मान लो|jaise|maan lo|man lo)(?!\s*(?:ही|hi)(?!\S))\s.{0,40}?"
    r"(?:बोलूंगा|बोलूँगा|बोलूंगी|बोलूँगी|बोलेगा|बोलेगी|बोलोगे|बोलूं|बोलूँ|बोला|कहूंगा|कहूँगा|कहूंगी|कहूँगी|कहोगे"
    r"|bolunga|boloonga|bolungi|bolega|bologe|bolu|kahunga|kahungi)(?!\S)"
    r"|\b(?:for example|for instance|like|say|suppose|imagine)\b,?\s+(?:if\s+|when\s+)?"
    r"(?:i|you)\s+(?:just\s+)?(?:tell|told|say|said|ask|asked)\s+(?:to\s+)?(?:it|this|the app)\b",
    re.IGNORECASE,
)

_SENTENCE_END = re.compile(r"[.?!।\n]+(?=\s|$)|\n+")

_ALARM = re.compile(r"\balarm\b|\bremind(?:er)?\b", re.IGNORECASE)

_ACTIONABLE = (SpeechAct.COMMITMENT, SpeechAct.ASSIGNMENT, SpeechAct.REQUIREMENT)


def is_example(quote: str, transcript: str) -> bool:
    """Whether `quote` was only ever said as an example of what to say.

    Judged on the sentence around the quote, because a model often quotes
    just the middle of it. If the same words were also said plainly
    somewhere else, they were meant.
    """
    needle = normalise(quote)
    if not needle:
        return False
    around = [
        sentence
        for sentence in _SENTENCE_END.split(transcript)
        if needle in normalise(sentence)
    ]
    if not around:
        # The quote runs over a sentence end: judge its own words.
        return bool(_EXAMPLE.search(quote))
    return all(_EXAMPLE.search(sentence) for sentence in around)


def fold_alarms(items: Sequence[AnalysisItem]) -> tuple[list[AnalysisItem], list[AnalysisItem]]:
    """One thing to remember, one item. Returns (kept, folded away).

    "Set an alarm for lunch at 1:25" and "go for lunch" are the same lunch.
    The alarm's time moves to the lunch, which is the thing itself. An alarm
    for nothing in particular, with no time, says nothing and is dropped.
    """
    kept = list(items)
    folded: list[AnalysisItem] = []
    for alarm in items:
        if alarm.act not in _ACTIONABLE or not _ALARM.search(alarm.title):
            continue
        about = content_words(alarm.title) - {"alarm", "confirm"}
        if not about:
            if alarm.due.raw is None and len(items) > 1:
                kept.remove(alarm)
                folded.append(alarm)
            continue
        for index, other in enumerate(kept):
            if (
                other is alarm
                or other.act not in _ACTIONABLE
                or _ALARM.search(other.title)
                or content_words(other.title) != about
                or not dates_agree(alarm.due.date, other.due.date)
                or (alarm.due.time and other.due.time and alarm.due.time != other.due.time)
            ):
                continue
            if alarm.due.time or not other.due.raw:
                kept[index] = other.model_copy(
                    update={"due": alarm.due, "source_quote": alarm.source_quote}
                )
            kept.remove(alarm)
            folded.append(alarm)
            break
    return kept, folded
