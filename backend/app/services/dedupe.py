"""Deciding whether two commitments are the same commitment.

## The problem this exists for

Six days of real use produced 36 tasks, of which 16 were repeats of
something already captured. The interview alone appeared five times:

    "Remind me of interview"
    "Interview at six"
    "Interview you tomorrow"
    "Interview at 5 pm"
    "Attend review"

Dedupe was an exact match on the normalised title, so all five were
distinct. That is not a tuning problem, it is the wrong comparison: the
user mentions the same appointment in five conversations and phrases it
differently every time, because people do.

## The comparison that works, and why not the obvious ones

**Not string similarity.** "Interview at 5 pm" and "Interview at six" are
barely alike as strings, while "Complete physics assignment" and "Complete
math assignment" are nearly identical and are two different pieces of
homework. Edit distance ranks these exactly backwards.

**Not word overlap.** Jaccard gives the two assignments 0.5 and the two
interviews 0.33 - again backwards, for the same reason.

What separates them is *which* words differ. The assignments differ by a
distinguishing noun (physics, math). The interviews differ only in how the
time was said (5 pm, six, tomorrow). So:

1. strip the time words, because the date and time are compared
   separately and far more reliably than prose
2. strip the scaffolding people wrap a commitment in ("remind me to")
3. ask whether one title's remaining words are wholly CONTAINED in the
   other's

Containment, not overlap. "Interview" is contained in "interview tomorrow",
so they are one thing. "Physics assignment" is not contained in "math
assignment" and never will be, so they stay two.

## Deliberately conservative

This project's recurring failure is permissive matching that passes its
unit tests and produces nonsense on real input. Merging two real
commitments is worse than keeping two copies of one: a duplicate is
annoying and visible, a wrong merge silently loses something the user
agreed to. So every rule here errs towards keeping them apart, and the
date gate in `same_commitment` refuses a merge whenever two known dates
disagree, however alike the words.
"""

from __future__ import annotations

import datetime as dt
import re

#: Words that carry no identity. Verbs of scheduling and the scaffolding
#: of asking ("remind me to...") go here: they describe what the user wants
#: done ABOUT the thing, not what the thing is.
_SCAFFOLDING = frozenset(
    """
    a an the to of for and or my me i you it its is are was were be been
    do does did done go going goes went get got have has had
    this that these those there here then than with without about
    some any all more most just very really quite also too
    remind reminder remember dont forget note make made take taken
    need needs needed want wants wanted should must will shall would could
    set setting put add adding schedule scheduled book booking
    on in at by from up out off over
    """.split()
)

#: Anything that only says WHEN. Stripped because the date and time live in
#: their own fields, where they can be compared exactly; leaving them in
#: the words makes "at 5 pm" and "at six" look like different subjects.
_TIME_WORDS = frozenset(
    """
    am pm oclock clock hour hours minute minutes
    today tomorrow tonight yesterday morning afternoon evening night noon
    midnight day days week weeks weekend month months year years
    monday tuesday wednesday thursday friday saturday sunday
    january february march april may june july august september october
    november december
    one two three four five six seven eight nine ten eleven twelve
    first second third next last coming upcoming later soon early late
    baje bje kal aaj subah shaam raat
    """.split()
)

_WORD = re.compile(r"[^\W\d_]+", re.UNICODE)


def content_words(title: str) -> frozenset[str]:
    """What a title is ABOUT: no scaffolding, no times, no digits.

    Digits are dropped by the pattern itself, so "5" and "11" never
    distinguish two titles - the date fields do that job properly.
    """
    words = _WORD.findall((title or "").casefold())
    return frozenset(
        word
        for word in words
        if word not in _SCAFFOLDING and word not in _TIME_WORDS
    )


def dates_agree(left: dt.date | None, right: dt.date | None) -> bool:
    """Whether two dates can belong to the same commitment.

    An unknown date does not contradict a known one: "remind me of the
    interview" with no date is plausibly the same interview as the one on
    Thursday, and refusing to merge on that basis is how five copies
    happen. Two KNOWN dates that differ do contradict, and no amount of
    word similarity overrides it - "do work today" and "do work tomorrow"
    are two days of work.
    """
    if left is None or right is None:
        return True
    return left == right


def same_commitment(
    left_title: str,
    right_title: str,
    *,
    left_due: dt.date | None = None,
    right_due: dt.date | None = None,
) -> bool:
    """Whether these are two mentions of one thing."""
    if not dates_agree(left_due, right_due):
        return False

    left = content_words(left_title)
    right = content_words(right_title)
    # A title with no content words left is pure scaffolding ("remind me
    # tomorrow"). It identifies nothing, so it matches nothing: letting it
    # match would make it a vacuum that absorbs every other commitment.
    if not left or not right:
        return False

    return left <= right or right <= left
