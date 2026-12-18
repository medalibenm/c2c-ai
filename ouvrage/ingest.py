"""Upload → text with page numbers. PDF (pdfplumber), DOCX (python-docx), TXT/MD."""
import hashlib
import io
import re
from dataclasses import dataclass, field

SCAN_CHARS_PER_PAGE = 200
DOCX_CHARS_PER_PAGE = 3000  # DOCX has no pages: approximate one page per 3,000 characters


@dataclass
class Document:
    doc_id: str
    filename: str
    pages: list            # list of page texts
    low_confidence: bool = False
    warnings: list = field(default_factory=list)

    @property
    def text(self):
        return "\n".join(self.pages)

    def page_of(self, offset):
        """1-based page number of a character offset in self.text."""
        pos = 0
        for i, p in enumerate(self.pages):
            pos += len(p) + 1
            if offset < pos:
                return i + 1
        return len(self.pages)

    def to_dict(self):
        return {"doc_id": self.doc_id, "filename": self.filename, "pages": self.pages,
                "low_confidence": self.low_confidence, "warnings": self.warnings}

    @classmethod
    def from_dict(cls, d):
        return cls(d["doc_id"], d["filename"], d["pages"], d.get("low_confidence", False), d.get("warnings", []))


def _clean(t):
    t = t.replace("\u00a0", " ").replace("\u2019", "'").replace("\uf0b7", "-")
    t = re.sub(r"[ \t]+", " ", t)
    return re.sub(r"\n{3,}", "\n\n", t).strip()


def _pdf_pages(data):
    import pdfplumber
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        return [_clean(p.extract_text() or "") for p in pdf.pages]


def _docx_pages(data):
    import docx
    d = docx.Document(io.BytesIO(data))
    lines = []
    body = d.element.body
    for child in body.iterchildren():
        tag = child.tag.split("}")[-1]
        if tag == "p":
            txt = "".join(n.text or "" for n in child.iter() if n.tag.endswith("}t"))
            if child.xpath(".//w:br[@w:type='page']"):
                lines.append("\f")
            lines.append(txt)
        elif tag == "tbl":
            for row in child.iter():
                if row.tag.endswith("}tr"):
                    cells = []
                    for c in row.iterchildren():
                        if c.tag.endswith("}tc"):
                            cells.append(" ".join((n.text or "") for n in c.iter() if n.tag.endswith("}t")).strip())
                    lines.append(" | ".join(cells))
    text = "\n".join(lines)
    chunks = text.split("\f") if "\f" in text else [text]
    pages = []
    for ch in chunks:  # split long chunks into ~pages
        ch = _clean(ch)
        while len(ch) > DOCX_CHARS_PER_PAGE * 1.5:
            cut = ch.rfind("\n", 0, DOCX_CHARS_PER_PAGE)
            cut = cut if cut > 0 else DOCX_CHARS_PER_PAGE
            pages.append(ch[:cut].strip())
            ch = ch[cut:].strip()
        pages.append(ch)
    return [p for p in pages if p] or [""]


def load_bytes(filename, data):
    name = filename.lower()
    if name.endswith(".pdf"):
        pages = _pdf_pages(data)
    elif name.endswith(".docx"):
        pages = _docx_pages(data)
    elif name.endswith((".txt", ".md")):
        txt = data.decode("utf-8", errors="replace")
        raw = txt.split("\f") if "\f" in txt else [txt]
        pages = []
        for r in raw:
            r = _clean(r)
            while len(r) > DOCX_CHARS_PER_PAGE * 1.5:
                cut = r.rfind("\n", 0, DOCX_CHARS_PER_PAGE)
                cut = cut if cut > 0 else DOCX_CHARS_PER_PAGE
                pages.append(r[:cut].strip())
                r = r[cut:].strip()
            pages.append(r)
    else:
        raise ValueError("Format non supporté (PDF, DOCX, TXT, MD).")
    doc_id = hashlib.sha1(data).hexdigest()[:12]
    doc = Document(doc_id, filename, pages)
    avg = sum(len(p) for p in pages) / max(len(pages), 1)
    if name.endswith(".pdf") and avg < SCAN_CHARS_PER_PAGE:
        doc.low_confidence = True
        doc.warnings.append(f"Moins de {SCAN_CHARS_PER_PAGE} caractères par page en moyenne : document probablement scanné. "
                            "Lancer un OCR (ex. ocrmypdf) avant l'audit ; résultats à faible confiance.")
    return doc


def load_path(path):
    from pathlib import Path
    p = Path(path)
    return load_bytes(p.name, p.read_bytes())
