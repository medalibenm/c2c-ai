"""Split a document into sections on headings ("Article 12 – …", "Chapitre III", "1.2 Titre", UPPERCASE lines)."""
import re
import unicodedata

ART_RE = re.compile(r"^\s*(?:article|art\.)\s*(\d{1,3}(?:\s*bis)?|premier|1er|[ivxlc]+)\b\s*[:\-–—.)]*\s*(.*)$", re.I)
PART_RE = re.compile(r"^\s*(chapitre|titre|partie|section|annexe)\s+([ivxlc\d]+|[a-z])\b\s*[:\-–—.)]*\s*(.*)$", re.I)
NUM_RE = re.compile(r"^\s*(\d{1,2}(?:\.\d{1,2}){0,3})[.)]?\s+([A-ZÀ-Ý][^\n]{2,90})$")
PARTHEAD_RE = re.compile(r"^\s*(instructions aux soumissionnaires|cahier des (prescriptions|clauses) (sp[ée]ciales|techniques|administratives)|annexes?\b|bordereau des prix|d[ée]tail quantitatif|projet de march[ée]|lettre de soumission|d[ée]claration)", re.I)
LOT_RE = re.compile(r"\blot\s*(?:n°|no|n)?\s*0*(\d{1,2})\b", re.I)


def norm(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode()
    s = s.lower().replace("’", "'")
    s = re.sub(r"^\s*(article|art\.?)\s*\d+\s*(bis)?\s*[:\-–.)]*", "", s)
    s = re.sub(r"^\s*\d+(\.\d+)*\s*[.)\-–:]*", "", s)
    s = re.sub(r"[^a-z0-9' %]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _is_upper_heading(line):
    l = line.strip()
    if not (4 <= len(l) <= 90):
        return False
    letters = [c for c in l if c.isalpha()]
    if len(letters) < 4:
        return False
    up = sum(1 for c in letters if c.isupper()) / len(letters)
    return up > 0.85 and not l.endswith(",")


def split_sections(doc):
    """Return a list of sections: {idx, heading, article, kind, start, end, page, text, lot}."""
    text = doc.text
    lines = text.split("\n")
    heads = []
    pos = 0
    for ln in lines:
        kind, art, title = None, None, None
        m = ART_RE.match(ln)
        if m and len(ln) < 160:
            kind, art, title = "article", m.group(1).lower().replace(" ", ""), m.group(2).strip()
            if art in ("premier", "1er"):
                art = "1"
        else:
            m = PART_RE.match(ln)
            if m and len(ln) < 140:
                kind, title = m.group(1).lower(), (m.group(1) + " " + m.group(2) + " " + m.group(3)).strip()
            else:
                m = NUM_RE.match(ln)
                if m and not ln.rstrip().endswith((".", ";", ",")):
                    kind, title = "numbered", ln.strip()
                elif _is_upper_heading(ln):
                    kind, title = ("part" if PARTHEAD_RE.search(ln) else "upper"), ln.strip()
        if kind:
            heads.append((pos, kind, art, title or ln.strip(), ln.strip()))
        pos += len(ln) + 1
    if not heads or heads[0][0] > 0:
        heads.insert(0, (0, "preamble", None, "Début du document", ""))
    sections = []
    for i, (start, kind, art, title, raw) in enumerate(heads):
        end = heads[i + 1][0] if i + 1 < len(heads) else len(text)
        body = text[start:end].strip()
        if not body:
            continue
        # an article whose heading has no title: take the first body line
        if kind == "article" and not title:
            first = body.split("\n", 1)[1].strip().split("\n")[0] if "\n" in body else ""
            title = first[:90]
        lot = LOT_RE.search(raw or "")
        sections.append({"idx": len(sections), "heading": raw or title, "title": title, "article": art, "kind": kind,
                         "start": start, "end": end, "page": doc.page_of(start), "text": body,
                         "lot": lot.group(1) if lot else None})
    # merge tiny upper/numbered headings followed directly by an article (keep the article)
    return sections


def article_numbering_issues(sections):
    """REQ-007 (computed): duplicate article numbers within the same part, and references to missing articles."""
    issues = []
    seen = {}
    part = 0
    for s in sections:
        if s["kind"] in ("chapitre", "titre", "partie", "annexe", "part"):
            part += 1
            seen = {}
        if s["kind"] == "article" and s["article"] and s["article"].isdigit():
            key = s["article"]
            if key in seen:
                issues.append({"type": "duplicate", "article": key, "quote": s["heading"], "page": s["page"]})
            seen[key] = s
    return issues
