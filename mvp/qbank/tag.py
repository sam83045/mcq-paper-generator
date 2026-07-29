"""Heuristic tagging - deliberately dumb, deliberately transparent.

This is Phase 1 of the three-phase strategy, minus the LLM. Every tag here is
a rule you can read, argue with, and correct. The point of the MVP is to see
how far rules alone get you before you pay for a model - and on Std-1 content,
the answer turns out to be "surprisingly far".

Nothing here writes a difficulty it believes in. difficulty_source is always
recorded so these values can be overwritten by real attempt data later.
"""
import re

TOPIC_RULES = [
    ("Place Value",   r"\bplace value\b|\btens?\b.*\bunits?\b|\bT\b\s*\bU\b"),
    ("Number Names",  r"\bin words\b|\bwrite .* in (words|figures?|numerals?)\b|\bnumber name\b"),
    ("Ordinal Numbers", r"\bordinal\b|\b(first|second|third|fourth|fifth|eighteenth|twentieth)\b"),
    ("Addition",      r"\+|\bmore than\b|\badd(ition)?\b|\bsum\b|\btotal\b|\baltogether\b"),
    ("Subtraction",   r"(?<!\w)-(?!\w)|\bless than\b|\bsubtract\b|\bminus\b|\btake away\b|\bdifference\b"),
    ("Comparison",    r"\bgreatest\b|\bsmallest\b|\bbiggest\b|\blargest\b|\bcompare\b|\bascending\b|\bdescending\b|>|<"),
    ("Counting",      r"\bhow many\b|\bcount\b"),
    ("Number Series", r"\bnumber series\b|\bseries\b|\bcomes? (just )?(before|after|between)\b|\bmissing (number|term)\b"),
    ("Time",          r"\bo'?clock\b|\bwatch\b|\bclock\b|\bhour\b|\bminute\b|\btime\b"),
    ("Money",         r"\brupee|\bpaise\b|\bRs\.?\b|₹"),
    ("Measurement",   r"\blonger\b|\bshorter\b|\bheavier\b|\blighter\b|\btaller\b|\bmeasure\b|\blitre\b|\bgram\b|\bmetre\b"),
    ("Shapes",        r"\bcircle|\btriangle|\bsquare|\brectangle|\bshape|\bsides?\b|\bcorners?\b"),
    ("Patterns",      r"\bpattern\b|\bshaded\b|\bunshaded\b|\bodd one out\b"),
    ("Abacus",        r"\babacus\b|\bshown in figure\b|\bnumber shown\b"),

    # --- Science / EVS (Std 1) ---
    ("Human Body",    r"\borgans?\b|\bbody\b|\bsense\b|\bteeth\b|\bskeleton\b|\bheart\b|\blungs?\b"),
    ("Food & Health", r"\bfood\b|\beat\b|\bfruit\b|\bvegetable\b|\bnutriti|\bhealthy\b|\bseeds?\b"),
    ("Animals",       r"\banimals?\b|\bbirds?\b|\bwings\b|\blives? in\b|\bstable\b|\bflesh\b|\bmonkey\b|\bamphibi"),
    ("Plants",        r"\bplants?\b|\bleaf\b|\bleaves\b|\broots?\b|\bstem\b|\bflower\b|\bphotosynth"),
    ("Water & Air",   r"\bwater\b|\bair\b|\bgas\b|\boxygen\b|\bcarbon dioxide\b|\brain\b"),
    ("Clothing & Shelter", r"\bclothes?\b|\bclothing\b|\bwear\b|\bhouse\b|\bshelter\b|\bseason\b"),
    ("Community Helpers", r"\bbarber\b|\bcarpenter\b|\bcoolie\b|\bpostman\b|\bdoctor\b|\bteacher\b|\bluggage\b|\bknown as\b"),

    # --- Intelligence / Reasoning ---
    ("Odd One Out",   r"\bodd (man|one) out\b|\bdoes not belong\b"),
    ("Analogy",       r"\bis to\b.*\bas\b|\banalog"),
]

QTYPE_RULES = [
    ("match",       r"\bmatch (the )?(following|column)\b"),
    ("true-false",  r"\btrue or false\b|\bstate whether\b"),
    ("fill-blank",  r"_{3,}|\[\s*\]|\bfill in the blank\b"),
]

SKILL_HINTS = {
    "Place Value":  "identify place value of a digit",
    "Number Names": "convert numeral to words",
    "Ordinal Numbers": "use ordinal number names",
    "Time":         "read an analog clock",
    "Abacus":       "read a number from an abacus",
}


def topics_for(text: str):
    t = text.lower()
    found = [name for name, pat in TOPIC_RULES if re.search(pat, t, re.I)]
    # 'Counting' fires on almost every stem; drop it when something specific hit.
    if len(found) > 1 and "Counting" in found:
        found.remove("Counting")
    return found[:3] or ["Unclassified"]


def qtype_for(q):
    text = q.stem
    for name, pat in QTYPE_RULES:
        if re.search(pat, text, re.I):
            return name
    if len(q.options) == 4:
        return "mcq4"
    if len(q.options) > 0:
        return f"mcq{len(q.options)}"
    return "unknown"


def difficulty_score(q, position_ratio: float) -> float:
    """A continuous proxy. Not a difficulty - a stand-in until real data exists.

    Magnitude of the numbers involved, whether a diagram must be read, reading
    load, and how far into the paper it sits (practice books order roughly by
    difficulty within a section).
    """
    nums = [int(n) for n in re.findall(r"\b\d{1,4}\b", q.stem)]
    biggest = max(nums) if nums else 0
    score = 0.0
    if biggest >= 100:
        score += 0.35
    elif biggest >= 50:
        score += 0.20
    if q.figures:
        score += 0.20
    words = len(q.stem.split())
    if words > 18:
        score += 0.15
    elif words > 12:
        score += 0.07
    score += position_ratio * 0.40
    return score


def difficulty_from_scores(scores):
    """Label by tertile within the corpus, not by absolute cutoffs.

    Absolute thresholds were tried first and produced zero 'hard' questions on
    Std-1 content - the numbers are simply too small to trip any sensible bar,
    which then made every difficulty-mixed blueprint unsatisfiable. Tertiles say
    something defensible instead: 'the hardest third of what we have'. Still a
    placeholder, still overwritten by real attempt data.
    """
    import statistics
    if not scores:
        return []
    srt = sorted(scores)
    lo = srt[len(srt) // 3]
    hi = srt[(2 * len(srt)) // 3]
    out = []
    for s in scores:
        out.append("easy" if s <= lo else ("medium" if s <= hi else "hard"))
    return out


def tag_question(q, position_ratio: float, grade=None, difficulty=None):
    topics = topics_for(q.stem + " " + " ".join(q.options))
    return {
        "topic": topics,
        "skill": [SKILL_HINTS[t] for t in topics if t in SKILL_HINTS],
        "qtype": qtype_for(q),
        "difficulty": difficulty,
        "difficulty_source": "heuristic+position (tertile)",
        "grade": grade,
        "confidence": 0.6,
    }
