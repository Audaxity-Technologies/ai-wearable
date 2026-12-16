"""Is this question asking what happened, or what to do?

"When is the launch?" wants a fact. "Should I pay the agency upfront?" wants
advice, and advice from this assistant means something specific: what *you*
did last time, what came of it, and what you concluded - not what people in
general should do.

Deterministic, on purpose. The mode changes what the answer is allowed to
contain, so it must not depend on a model's mood. The patterns cover English,
romanised Hindi (Hinglish), and Devanagari, because that is how this user
talks. The caller can always force a mode.
"""

from __future__ import annotations

import re

from app.models.ask import AskMode


_ADVICE = re.compile(
    r"""
    \b(should|shall)\s+(i|we)\b
  | \bshould\s+(my|our|the)\b.*\?
  | \b(is|was|would)\s+it\s+(be\s+)?(a\s+)?(good|bad|smart|wise|right|better|worth|too\s+(early|late|soon|risky))\b
  | \b(do|would)\s+you\s+(think|recommend|suggest|advise)\b
  | \bwhat\s+(should|would|do)\s+(i|we|you)\s+do\b
  | \bwhat\s+would\s+you\s+do\b
  | \b(better|wiser)\s+to\b
  | \b(advice|advise|recommend)\b
  | \bworth\s+it\b
  | \bor\s+should\s+(i|we)\b
    # Hinglish
  | \bchahiye\b | \bchaiye\b
  | \bkya\s+(karu|karun|karoon|karein|karen)\b
  | \b(karu|karun|karoon)\s+kya\b
  | \b(sahi|theek|thik|accha|acha)\s+(rahega|hoga|rahegi|hogi)\b
  | \bkarna\s+(sahi|theek|thik)\b
    """,
    re.IGNORECASE | re.VERBOSE,
)

# Devanagari has no \b at word edges in Python's re; plain search.
_ADVICE_DEVANAGARI = re.compile(r"चाहिए|करूँ|करूं|सही\s*रहेगा|ठीक\s*रहेगा|सलाह")

#: Asking what happened, even when it contains "should": "what did I say I
#: should do about X" is a question about the past.
_ABOUT_THE_PAST = re.compile(
    r"\b(did|had)\s+(i|we|he|she|they)\s+(say|said|decide|agree|tell)\b"
    r"|\bwhat\s+did\b.*\bshould\b",
    re.IGNORECASE,
)


def is_advice(question: str) -> bool:
    text = question.strip()
    if not text or _ABOUT_THE_PAST.search(text):
        return False
    return bool(_ADVICE.search(text) or _ADVICE_DEVANAGARI.search(text))


def resolve(mode: AskMode, question: str) -> AskMode:
    if mode is not AskMode.AUTO:
        return mode
    return AskMode.ADVICE if is_advice(question) else AskMode.ANSWER
