"""Query expansion: find the thing even when it was said another way.

Retrieval matches query terms against text as substrings. That is honest and
debuggable, but it only finds the words you happen to guess. Three gaps showed
up on real recordings:

1. **Plurals.** "interviews" never matched "interview". Substring matching is
   one-directional, so the shorter form finds the longer one but not the
   reverse. Stemming the *query* closes it, and nothing else has to change.

2. **Synonyms.** `retrieval.py` predicted this one: "revisit when 'what did we
   decide about the pitch' starts missing 'investor deck' - alias lists
   first". These are those alias lists.

3. **Language.** The owner speaks Hindi, Urdu and English, often in one
   sentence, and Whisper transcribes each in its own script. "paise" said
   aloud lands as "पैसे" or "پیسے" depending on which the model picked, and a
   search for "money" found none of them. Groups here span all four forms -
   English, Devanagari, Urdu and the Latin transliteration people actually
   type on a phone keyboard.

Expansions never score as highly as the word the user typed. An exact hit
still outranks an alias hit, so adding vocabulary here sharpens recall without
quietly reordering results. Which expansions fired is recorded and returned,
because this app shows its working: a hit on "deck" for a search for "pitch"
has to be visible as that, not presented as if the user had asked for "deck".
"""

from __future__ import annotations

#: Weight multiplier for a hit on the exact word the user typed.
EXACT = 1.0

#: ...for a hit on a stemmed form ("interview" for "interviews").
INFLECTION = 0.9

#: ...for a hit on a different word that means the same thing. Deliberately
#: well below EXACT: an alias is a guess about intent, not evidence.
ALIAS = 0.55

#: A stem shorter than this is not searched on its own. Matching is by
#: substring, so "part" would hit "apartment" and "department"; short stems
#: cost far more in false positives than they gain in recall.
#:
#: A short stem is still used to look up aliases, where the risk does not
#: apply - "bills" finds the invoice group through "bill" without "bill"
#: itself becoming a substring query.
MIN_STEM = 5

#: Groups of surface forms that mean the same thing. Every member expands to
#: every other member. Scripts are mixed on purpose - that is the point.
#:
#: Kept deliberately tight. An earlier lesson on this codebase was that
#: permissive matching produces confident nonsense, and a wrong alias is
#: worse than a missing one: it puts an unrelated conversation in front of
#: the user with a citation that looks legitimate.
_GROUPS: tuple[frozenset[str], ...] = (
    # --- money -----------------------------------------------------------
    frozenset({"money", "payment", "paid", "pay", "cash", "amount",
               "पैसे", "पैसा", "रुपये", "रुपए", "paisa", "paise", "rupaye",
               "پیسے", "پیسہ", "روپے"}),
    frozenset({"price", "cost", "rate", "charge", "quote", "quotation",
               "कीमत", "दाम", "भाव", "keemat", "daam", "bhaav",
               "قیمت", "دام"}),
    frozenset({"salary", "wage", "income", "तनख्वाह", "वेतन", "tankhwah",
               "تنخواہ"}),
    frozenset({"loan", "debt", "borrow", "lend", "udhaar", "उधार", "कर्ज",
               "قرض", "ادھار"}),
    # --- time ------------------------------------------------------------
    # "कल" is both yesterday and tomorrow in Hindi; the tense decides, and
    # that is the transcript's job, not this table's.
    frozenset({"tomorrow", "कल", "kal", "کل"}),
    frozenset({"today", "आज", "aaj", "آج"}),
    frozenset({"yesterday", "बीता", "कल", "kal", "کل"}),
    frozenset({"morning", "सुबह", "subah", "صبح"}),
    frozenset({"evening", "शाम", "shaam", "sham", "شام"}),
    frozenset({"night", "रात", "raat", "رات"}),
    frozenset({"week", "हफ्ते", "हफ्ता", "सप्ताह", "hafta", "hafte", "ہفتہ"}),
    frozenset({"month", "महीने", "महीना", "mahina", "mahine", "مہینہ"}),
    frozenset({"deadline", "due", "last date", "आखिरी", "aakhri", "آخری"}),
    # --- work and commitments --------------------------------------------
    frozenset({"work", "job", "task", "काम", "kaam", "کام"}),
    frozenset({"meeting", "meet", "call", "sync", "discussion",
               "मीटिंग", "बैठक", "meeting", "baithak", "میٹنگ", "ملاقات"}),
    frozenset({"interview", "इंटरव्यू", "साक्षात्कार", "انٹرویو"}),
    frozenset({"project", "प्रोजेक्ट", "پروجیکٹ"}),
    frozenset({"deliver", "send", "ship", "submit", "भेज", "भेजना", "bhej",
               "بھیج"}),
    frozenset({"promise", "commit", "commitment", "वादा", "vaada", "وعدہ"}),
    frozenset({"remind", "reminder", "याद", "yaad", "یاد"}),
    frozenset({"finish", "complete", "done", "खत्म", "पूरा", "khatam",
               "poora", "ختم", "پورا"}),
    frozenset({"cancel", "cancelled", "रद्द", "radd", "منسوخ"}),
    frozenset({"postpone", "delay", "late", "देर", "der", "دیر"}),
    # --- documents and artefacts -----------------------------------------
    frozenset({"pitch", "deck", "presentation", "slides", "प्रेजेंटेशन"}),
    frozenset({"document", "doc", "file", "paper", "दस्तावेज", "कागज",
               "kaagaz", "کاغذ", "دستاویز"}),
    frozenset({"invoice", "bill", "receipt", "बिल", "रसीद", "raseed",
               "بل", "رسید"}),
    frozenset({"contract", "agreement", "अनुबंध", "समझौता", "معاہدہ"}),
    frozenset({"report", "रिपोर्ट", "رپورٹ"}),
    frozenset({"email", "mail", "ईमेल", "ای میل"}),
    frozenset({"message", "text", "sms", "मैसेज", "संदेश", "sandesh",
               "پیغام"}),
    # --- people and places ------------------------------------------------
    frozenset({"client", "customer", "ग्राहक", "क्लाइंट", "graahak",
               "گاہک"}),
    frozenset({"team", "टीम", "ٹیم"}),
    frozenset({"family", "परिवार", "घरवाले", "parivaar", "خاندان"}),
    frozenset({"doctor", "डॉक्टर", "ڈاکٹر"}),
    frozenset({"office", "ऑफिस", "दफ्तर", "daftar", "دفتر"}),
    frozenset({"home", "house", "घर", "ghar", "گھر"}),
    frozenset({"market", "shop", "store", "बाजार", "दुकान", "bazaar",
               "dukaan", "بازار", "دکان"}),
    frozenset({"hospital", "अस्पताल", "aspataal", "ہسپتال"}),
    # --- buying -----------------------------------------------------------
    frozenset({"buy", "purchase", "order", "खरीद", "khareed", "خرید"}),
    frozenset({"sell", "sale", "बेच", "bech", "فروخت"}),
    frozenset({"book", "booking", "reserve", "बुक", "बुकिंग", "بکنگ"}),
    # --- health and personal ----------------------------------------------
    frozenset({"medicine", "tablet", "dawai", "दवा", "दवाई", "دوا"}),
    frozenset({"appointment", "अपॉइंटमेंट", "اپائنٹمنٹ"}),
    frozenset({"travel", "trip", "journey", "यात्रा", "सफर", "safar",
               "سفر"}),
    frozenset({"ticket", "टिकट", "ٹکٹ"}),
)


def _build_index() -> dict[str, frozenset[str]]:
    """surface form -> every other form that means the same thing."""
    index: dict[str, set[str]] = {}
    for group in _GROUPS:
        for form in group:
            # A form may sit in more than one group ("कल" is tomorrow and
            # yesterday); union rather than overwrite.
            index.setdefault(form, set()).update(group - {form})
    return {form: frozenset(others) for form, others in index.items()}


_INDEX = _build_index()


def root(term: str) -> str | None:
    """`term` with a plural or simple verb ending removed, or None.

    Morphology only - says nothing about whether the result is safe to
    search. Use `stem` for that.
    """
    for suffix, replacement in (
        ("ies", "y"),
        ("es", ""),
        ("s", ""),
        ("ing", ""),
        ("ed", ""),
    ):
        if term.endswith(suffix):
            candidate = term[: -len(suffix)] + replacement
            if candidate and candidate != term:
                return candidate
    return None


def stem(term: str) -> str | None:
    """A shorter form of `term` worth searching on its own, or None.

    Matching is by substring, so the stem finds the original too:
    "interview" hits both "interview" and "interviews". Short roots are
    refused - see MIN_STEM.
    """
    candidate = root(term)
    if candidate and len(candidate) >= MIN_STEM:
        return candidate
    return None


def expand(term: str) -> dict[str, float]:
    """Surface forms to search for `term`, each with a weight multiplier.

    The term itself always wins. Never returns a form that would be weaker
    than one already present, so an alias can't dilute an exact hit.
    """
    forms: dict[str, float] = {term: EXACT}

    searchable = stem(term)
    if searchable:
        forms[searchable] = max(forms.get(searchable, 0.0), INFLECTION)

    # The root is used for alias lookup even when it is too short to search
    # directly, so "bills" still reaches the invoice group.
    for source in (term, root(term)):
        if not source:
            continue
        for alias in _INDEX.get(source, ()):
            forms[alias] = max(forms.get(alias, 0.0), ALIAS)

    return forms


def expansions_for(terms: list[str]) -> dict[str, list[str]]:
    """What each term was also searched as - for showing the user.

    Only the extra forms, so an empty value means the term was taken
    literally and there is nothing to explain.
    """
    out: dict[str, list[str]] = {}
    for term in terms:
        extra = sorted(form for form in expand(term) if form != term)
        if extra:
            out[term] = extra
    return out
