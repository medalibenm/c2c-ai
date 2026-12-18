import re
import unicodedata

from rapidfuzz import fuzz

BLANK_RE = re.compile(r"(\.{5,}|…{2,}|_{5,}|\[\s*à\s+compl[ée]ter\s*\]|\bXX+\b)", re.I)
NUM_RE = re.compile(r"(\d{1,3}(?:[ \u202f.]\d{3})+|\d+(?:[.,]\d+)?)")


def strip_accents(s):
    return unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()


def parse_number(s):
    """'9 500 000 DA' → 9500000 ; '20 %' → 20 ; '1,5' → 1.5 ; None if no number."""
    if s is None:
        return None
    if isinstance(s, (int, float)):
        return float(s)
    m = NUM_RE.search(str(s))
    if not m:
        return None
    raw = m.group(1)
    if re.fullmatch(r"\d{1,3}(?:[ \u202f.]\d{3})+", raw):
        raw = re.sub(r"[ \u202f.]", "", raw)
    try:
        return float(raw.replace(",", "."))
    except ValueError:
        return None


def is_blank(s):
    return bool(s) and bool(BLANK_RE.search(s))


def quote_in_text(quote, text, threshold=90):
    """Golden rule: every LLM quote must really be in the document."""
    if not quote:
        return False
    q = " ".join(quote.split())
    if len(q) < 4:
        return False
    t = " ".join(text.split())
    if q in t:
        return True
    if len(q) > 400:
        q = q[:400]
    return fuzz.partial_ratio(strip_accents(q), strip_accents(t)) >= threshold


def locate(quote, doc):
    """Return (page, offset) of a quote in the document, best effort."""
    t = doc.text
    if not quote:
        return None, None
    i = t.find(quote.strip()[:60])
    if i < 0:
        i = strip_accents(t).find(strip_accents(quote.strip()[:40]))
    return (doc.page_of(i), i) if i >= 0 else (None, None)


def sentence_around(text, i, j=None, width=300):
    """The line (paragraph) around [i, j], capped to `width` characters around the match."""
    j = j if j is not None else i
    a = text.rfind("\n", 0, i) + 1
    b = text.find("\n", j)
    b = len(text) if b < 0 else b
    if b - a > width:
        a = max(a, i - width // 2)
        b = min(b, j + width // 2)
    return text[a:b].strip()
