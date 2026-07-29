"""Character-level normalization. Runs before ANY other processing.

The single highest-value function in the pipeline. OCR renders the circled
option markers (U+2460-2463) as almost anything: (1), O, ®, @, 0, or nothing.
Everything downstream depends on finding those four markers reliably.

ORDERING TRAP, learned the hard way: unicodedata.normalize("NFKC", "①")
returns "1". NFKC helpfully destroys exactly the characters this pipeline
depends on. So markers are swapped out for private-use sentinels BEFORE NFKC
runs, then restored afterwards.
"""
import re
import unicodedata

MARKERS = ["①", "②", "③", "④"]  # (1)(2)(3)(4) circled
_SENTINELS = ["", "", "", ""]  # private use area

# Every glyph OCR has been observed to emit for each circled digit.
_MARKER_VARIANTS = {
    0: ["①", "⓵", "➀", "➊", "❶", "(1)", "（1）", "[1]", "{1}"],
    1: ["②", "⓶", "➁", "➋", "❷", "(2)", "（2）", "[2]", "{2}"],
    2: ["③", "⓷", "➂", "➌", "❸", "(3)", "（3）", "[3]", "{3}"],
    3: ["④", "⓸", "➃", "➍", "❹", "(4)", "（4）", "[4]", "{4}"],
}

_CHAR_FIXES = {
    "–": "-", "—": "-", "−": "-",   # dashes
    "‘": "'", "’": "'",
    "“": '"', "”": '"',
    "×": "x", "÷": "/",
    " ": " ",
}


def _protect(text: str) -> str:
    """Swap all marker variants to sentinels so NFKC cannot eat them."""
    for idx, variants in _MARKER_VARIANTS.items():
        for v in variants:
            text = text.replace(v, _SENTINELS[idx])
    return text


def _restore(text: str) -> str:
    for idx, s in enumerate(_SENTINELS):
        text = text.replace(s, MARKERS[idx])
    return text


def normalize_chars(text: str) -> str:
    text = _protect(text)
    text = unicodedata.normalize("NFKC", text)
    for bad, good in _CHAR_FIXES.items():
        text = text.replace(bad, good)
    text = re.sub(r"[ \t]+", " ", text)
    return _restore(text).strip()


def repair_marker_ocr(text: str) -> str:
    """Recover markers OCR turned into look-alike ASCII.

    Deliberately conservative. A bare '2' is far more often part of a Std-1
    maths question than an option marker, so we only rewrite when the shape is
    unambiguous: a lone circle-ish glyph, at a token boundary, followed by
    whitespace and then content.
    """
    # Lone (O), ®, @, © etc. standing where a marker should be.
    text = re.sub(r"(?<![\w])[®©ⓓ@](?=\s+\S)", MARKERS[0], text)
    return text


def clean(text: str) -> str:
    return repair_marker_ocr(normalize_chars(text))


def marker_positions(text: str):
    """[(char_index, ordinal 1-4)] for canonical markers, in text order."""
    return [(i, MARKERS.index(c) + 1) for i, c in enumerate(text) if c in MARKERS]


def strip_markers(text: str) -> str:
    for m in MARKERS:
        text = text.replace(m, " ")
    return re.sub(r"\s+", " ", text).strip()


if __name__ == "__main__":
    # The bug this module exists to prevent.
    raw = "12. 87 + 12 = how much ?  ① 12  ② 75  ③ 87  ④ 99."
    assert unicodedata.normalize("NFKC", raw).count("①") == 0, "NFKC is destructive"
    out = clean(raw)
    assert out.count("①") == 1 and len(marker_positions(out)) == 4, out
    print("markers survive normalization:", marker_positions(out))
    print(out)
