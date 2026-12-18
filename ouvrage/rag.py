"""Retrieval aids. Rules decide findings; RAG only fetches supporting text.

Indexes (each physically separate):
  tenant:<company>  company documents (policy, past CDCs, contracts, standards, inventory), chunked by article,
                    tagged company/doc_type/title/date/version/status/article. Retrieval ALWAYS filters status=current.
  reference         shared requirements-writing library (SRS/PRD guides, ISO 29148 summary), tagged topic/authority.
  legal             09_legal_texts.yaml entries, ONLY for free-form questions about the law.
  clauses           03_clause_library.yaml, for choosing the best fix clause.
"""
import hashlib
import logging
import re
from datetime import date

from . import config, llm
from .ingest import load_bytes, Document
from .sections import split_sections
from .vectorstore import Index

log = logging.getLogger("ouvrage.rag")
AUTHORITY_RANK = {"standard": 4, "guide": 3, "vendor_guide": 2, "example": 1}
DOC_TYPES = ["policy", "cdc", "contract", "standard", "inventory", "other"]
MAX_CHUNK = 2500

_indexes = {}


def get_index(ns):
    if ns not in _indexes:
        _indexes[ns] = Index(ns)
    return _indexes[ns]


def chunk_by_article(doc, meta):
    """Same splitter as the audit: one chunk per article/section; long sections split on paragraphs.
    Each chunk also gets the standard section id (06_cps_structure) its heading maps to."""
    from .mapping import map_sections
    from .rulepack import load_rulepack
    secs = split_sections(doc)
    sec_ids = {m["idx"]: m["section_id"] for m in map_sections(secs, load_rulepack(), use_llm=False)}
    chunks = []
    for s in secs:
        body = s["text"].strip()
        if len(body) < 40:
            continue
        head = s["heading"][:120]
        pieces = [body]
        if len(body) > MAX_CHUNK:
            pieces, cur = [], ""
            for para in body.split("\n"):
                if len(cur) + len(para) > MAX_CHUNK and cur:
                    pieces.append(cur)
                    cur = head + " (suite)\n"
                cur += para + "\n"
            if cur.strip():
                pieces.append(cur)
        for j, p in enumerate(pieces):
            chunks.append({**meta, "chunk_id": f"{meta['doc_id']}-{s['idx']}-{j}", "heading": head, "section_id": sec_ids.get(s["idx"]),
                           "article": s.get("article"), "page": s["page"], "text": p.strip()})
    return chunks


# ------------------------------------------------------------------ company (tenant) index
def ingest_company_doc(tenant, filename, data, doc_type="policy", title=None, version="1", doc_date=None, status="current"):
    if doc_type not in DOC_TYPES:
        raise ValueError(f"doc_type must be one of {DOC_TYPES}")
    if status not in ("current", "superseded"):
        raise ValueError("status must be current or superseded")
    doc = load_bytes(filename, data)
    meta = {"company": tenant, "doc_id": doc.doc_id, "doc_type": doc_type, "title": title or filename,
            "version": str(version), "date": doc_date or date.today().isoformat(), "status": status, "filename": filename}
    idx = get_index(f"tenant:{tenant}")
    idx.delete(lambda c: c.get("doc_id") == doc.doc_id)  # re-upload replaces
    n = idx.add(chunk_by_article(doc, meta))
    return {**meta, "chunks": n}


def supersede(tenant, title=None, doc_id=None):
    idx = get_index(f"tenant:{tenant}")
    pred = (lambda c: c.get("doc_id") == doc_id) if doc_id else (lambda c: c.get("title") == title)
    return idx.update_meta(pred, status="superseded")


def list_company_docs(tenant):
    idx = get_index(f"tenant:{tenant}")
    docs = {}
    for c in idx.chunks:
        d = docs.setdefault(c["doc_id"], {k: c.get(k) for k in ("doc_id", "title", "doc_type", "version", "date", "status", "filename")})
        d["chunks"] = d.get("chunks", 0) + 1
    return list(docs.values())


def search_company(tenant, query, k=5, doc_types=None, section_ids=None):
    filters = {"company": tenant, "status": "current"}
    if section_ids:
        filters["section_id"] = list(section_ids)
    if doc_types:
        filters["doc_type"] = list(doc_types)
    return get_index(f"tenant:{tenant}").search(query, k=k, filters=filters)


# ------------------------------------------------------------------ reference library
CTRLF5_TOPICS = {1: "scope", 2: "stakeholders", 3: "functional", 4: "prioritisation", 5: "user_stories", 6: "architecture",
                 7: "non_functional", 8: "assumptions_constraints", 9: "acceptance_criteria", 10: "review"}


def _ctrlf5_chunks(text):
    parts = re.split(r"\n(?=Step \d{1,2}:)", text)
    by_step = {}
    for p in parts:
        m = re.match(r"Step (\d{1,2}):", p)
        if not m:
            continue
        n = int(m.group(1))
        body = re.sub(r"A COMPREHENSIVE GUIDE \d+", "", p)
        body = re.sub(r"\n\d+(\s\d+){5,}\n", "\n", body).strip()
        by_step[n] = (by_step.get(n, "") + "\n" + body).strip()
    out = []
    for n, body in sorted(by_step.items()):
        out.append({"source_id": "SRC-CTRLF5-SRS", "title": f"ctrlf5 SRS guide – step {n}", "topic": CTRLF5_TOPICS.get(n, "review"),
                    "authority": "vendor_guide", "language": "en", "doc_id": "ctrlf5", "chunk_id": f"ctrlf5-{n}", "text": body[:4000]})
    return out


def _md_chunks(text, source_id, authority, language, topic_map):
    out = []
    for i, part in enumerate(re.split(r"\n(?=## )", text)):
        m = re.match(r"## (.+)", part)
        if not m:
            continue
        head = m.group(1).strip()
        topic = next((t for k, t in topic_map.items() if k in head.lower()), "functional")
        out.append({"source_id": source_id, "title": head, "topic": topic, "authority": authority, "language": language,
                    "doc_id": source_id, "chunk_id": f"{source_id}-{i}", "text": part.strip()})
    return out


def build_reference_index(rebuild=True):
    idx = get_index("reference")
    if rebuild:
        idx.delete(lambda c: True)
    ref = config.LIBRARY_DIR / "references"
    chunks = []
    p = ref / "ctrlf5_srs_guide.txt"
    if p.exists():
        chunks += _ctrlf5_chunks(p.read_text(encoding="utf-8"))
    p = ref / "iso29148_summary_fr.md"
    if p.exists():
        chunks += _md_chunks(p.read_text(encoding="utf-8"), "REF-29148-SUMMARY", "guide", "fr",
                             {"singul": "functional", "ambigu": "non_functional", "vérifiable": "acceptance_criteria",
                              "identifi": "prioritisation", "cohérente": "review", "complète": "scope", "réalisable": "functional"})
    return idx.add(chunks)


def search_reference(query, topics=None, k=3):
    hits = get_index("reference").search(query, k=k * 3, filters={"topic": list(topics)} if topics else None)
    hits.sort(key=lambda h: (round(h["score"], 2), AUTHORITY_RANK.get(h.get("authority"), 0)), reverse=True)
    return hits[:k]


# ------------------------------------------------------------------ legal + clauses
def build_legal_index(rp, rebuild=True):
    idx = get_index("legal")
    if rebuild:
        idx.delete(lambda c: True)
    chunks = []
    for a in rp.legal.values():
        txt = a.get("text") or ""
        body = f"{a['instrument']} art. {a['article']} – {a['title']}\n" + (txt or (("« " + a["quote"] + " » ") if a.get("quote") else "") + (a.get("summary") or ""))
        chunks.append({"legal_id": a["id"], "doc_id": a["id"], "chunk_id": a["id"], "status": a["status"],
                       "official_text": bool(txt), "title": a["title"], "text": body})
    return idx.add(chunks)


def build_clauses_index(rp, rebuild=True):
    idx = get_index("clauses")
    if rebuild:
        idx.delete(lambda c: True)
    return idx.add([{"clause_id": c["id"], "doc_id": c["id"], "chunk_id": c["id"], "text": f"{c['id']} {c.get('section', '')}\n{c.get('text', '')}"}
                    for c in rp.clauses.values()])


def ensure_shared_indexes(rp):
    for ns, builder in (("reference", lambda: build_reference_index()), ("legal", lambda: build_legal_index(rp)),
                        ("clauses", lambda: build_clauses_index(rp))):
        if not get_index(ns).chunks:
            builder()


# ------------------------------------------------------------------ Q&A
def ask(question, scope="legal", tenant=None, k=5):
    if scope == "legal":
        hits = get_index("legal").search(question, k=k)
        intro = ("Tu réponds à une question sur le droit algérien des marchés publics à partir des seuls extraits fournis. "
                 "Cite les identifiants entre crochets. Si un extrait est un résumé non officiel (official_text=false), dis-le. "
                 "Si les extraits ne suffisent pas, dis-le. Ce n'est pas un avis juridique.")
    elif scope == "reference":
        hits = search_reference(question, k=k)
        intro = ("Tu expliques une bonne pratique de rédaction d'exigences à partir des extraits fournis (guides de référence, "
                 "pas la loi). Cite les sources entre crochets et leur autorité. Réponds en français.")
    elif scope == "tenant":
        if not tenant:
            raise ValueError("tenant required")
        hits = search_company(tenant, question, k=k)
        intro = ("Tu réponds à partir des seuls documents internes de l'entreprise fournis (versions en vigueur). "
                 "Cite le titre, la version et l'article entre crochets.")
    else:
        raise ValueError("scope must be legal, reference or tenant")
    passages = [{"id": h.get("legal_id") or h.get("chunk_id"), "title": h.get("title"), "text": h["text"][:1800],
                 "score": round(h["score"], 3), **{k_: h.get(k_) for k_ in ("status", "official_text", "authority", "version", "article", "doc_type")}}
                for h in hits]
    if llm.is_offline() or not passages:
        return {"answer": None, "note": "Mode hors ligne : passages les plus proches, sans réponse rédigée.", "passages": passages}
    ctx = "\n\n".join(f"[{p['id']}] ({p.get('status') or p.get('authority') or p.get('doc_type')}, "
                      f"official_text={p.get('official_text')}) {p['title']}\n{p['text']}" for p in passages)
    schema = llm.obj({"answer": llm.STR, "cited_ids": llm.arr(llm.STR)})
    try:
        out = llm.json_call(intro, f"Question : {question}\n\nExtraits :\n{ctx}", schema, tier="judge", max_tokens=3000)
    except llm.LLMError as e:
        return {"answer": None, "note": f"LLM indisponible ({e}).", "passages": passages}
    return {"answer": out["answer"], "cited_ids": out.get("cited_ids", []), "passages": passages}
