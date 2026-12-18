"""Field extraction (light LLM). Returns, per field, a list of occurrences
{value, quote, article, page, lot}; [] means the CDC does not say it.
A blank ("……") is an occurrence with value None and the blank in the quote."""
import logging
import re
from concurrent.futures import ThreadPoolExecutor

from . import config, llm
from .textutil import BLANK_RE, is_blank, locate, parse_number, quote_in_text, sentence_around, strip_accents

log = logging.getLogger("ouvrage.extract")
CHUNK_CHARS = 110_000


def fields_for_rules(rp, rule_ids):
    ids = []
    for f in rp.fields:
        if set(f.get("rules", [])) & set(rule_ids):
            ids.append(f["id"])
    return ids


def marked_text(doc, sections):
    """Document text with [p.N] [Art. X – titre] markers so the extractor can cite page/article."""
    out = []
    for s in sections:
        tag = f"[p.{s['page']}]" + (f" [Art. {s['article']}]" if s.get("article") else "")
        out.append(f"{tag}\n{s['text']}")
    return "\n\n".join(out)


def _schema(field_ids):
    occ = llm.obj({"value": llm.nullable(llm.STR), "quote": llm.STR, "article": llm.nullable(llm.STR),
                   "page": llm.nullable({"type": "integer"}), "lot": llm.nullable(llm.STR)})
    return llm.obj({"fields": llm.arr(llm.obj({"field": llm.enum(field_ids), "occurrences": llm.arr(occ)}))})


SYSTEM = (
    "Tu extrais des champs d'un cahier des charges (marché public algérien). Pour chaque champ demandé, renvoie TOUTES "
    "ses occurrences dans le document : value (valeur normalisée courte : nombre pour les montants/taux/durées, mot-clé pour "
    "les enums, résumé court pour les clauses), quote (citation EXACTE, copiée mot pour mot, 1 à 3 phrases), article "
    "(numéro d'article si visible dans les marqueurs [Art. X]), page (marqueur [p.N]), lot (numéro de lot si la valeur ne "
    "concerne qu'un lot, sinon null).\n"
    "Règles : si le champ est absent du document, occurrences = []. Si la valeur est laissée en blanc (« …… », « XX », "
    "« ____ »), renvoie une occurrence avec value = null et la citation contenant le blanc. Si une même information apparaît "
    "avec deux valeurs différentes, renvoie les deux occurrences. N'invente rien ; ne paraphrase pas la citation. "
    "Les formulaires à remplir par le soumissionnaire (lettre de soumission, déclarations) ne comptent pas."
)


def extract_fields(doc, sections, rp, field_ids):
    if not field_ids:
        return {}
    if llm.is_offline():
        return heuristic_extract(doc, sections, rp, field_ids)
    text = marked_text(doc, sections)
    chunks = [text[i:i + CHUNK_CHARS] for i in range(0, len(text), CHUNK_CHARS)] or [""]
    catalogue = "\n".join(f"- {fid} ({rp.field_by_id[fid]['type']}): {rp.field_by_id[fid]['description']} "
                          f"[mots usuels : {', '.join(rp.field_by_id[fid].get('aliases', [])[:6])}]" for fid in field_ids)
    schema = _schema(field_ids)

    def run(chunk):
        user = f"Champs à extraire :\n{catalogue}\n\nDocument :\n{chunk}"
        return llm.json_call(SYSTEM, user, schema, tier="extract", max_tokens=16000)

    result = {fid: [] for fid in field_ids}
    try:
        with ThreadPoolExecutor(max_workers=config.MAX_PARALLEL_LLM) as ex:
            outs = list(ex.map(run, chunks))
    except llm.LLMError as e:
        log.warning("extraction LLM failed (%s) – heuristic extraction", e)
        out = heuristic_extract(doc, sections, rp, field_ids)
        for v in out.values():
            for o in v:
                o["method"] = "heuristic_fallback"
        return out
    full = doc.text
    for out in outs:
        for item in out.get("fields", []):
            fid = item.get("field")
            if fid not in result:
                continue
            for o in item.get("occurrences", []):
                q = (o.get("quote") or "").strip()
                o["quote_verified"] = quote_in_text(q, full)
                if o["quote_verified"] and not o.get("page"):
                    o["page"] = locate(q, doc)[0]
                if o.get("value") and is_blank(str(o["value"])):
                    o["value"] = None
                o["method"] = "llm"
                result[fid].append(o)
    return result


# ------------------------------------------------------------------ offline heuristics
def _candidate_sections(sections, mapping, rp, fdef):
    mapped = [m["idx"] for m in mapping if m["section_id"] == fdef["section"]]
    return [sections[i] for i in mapped]


ORG_RE = re.compile(r"\b([ÉE]tablissement(?: [Pp]ublic)?(?: [Hh]ospitalier)?|Universit[ée]|[ÉE]cole (?:nationale|sup[ée]rieure)|Minist[èe]re|Centre|Commune|Wilaya|Banque|Direction)\s+(?:de la |de l'|des |du |de |d')?[A-ZÉ][\w'-]+(?:\s[A-ZÉ][\w'-]+)?")


def heuristic_extract(doc, sections, rp, field_ids, mapping=None):
    """Deterministic extraction used without an LLM key (demo/tests). Weaker than the LLM:
    looks in the mapped section first, then for the field's aliases anywhere."""
    from .mapping import map_sections
    mapping = mapping or map_sections(sections, rp, use_llm=False)
    full = doc.text
    lowfull = strip_accents(full)
    res = {}
    for fid in field_ids:
        fdef = rp.field_by_id[fid]
        cands = _candidate_sections(sections, mapping, rp, fdef)
        occs = []
        typ = fdef["type"]
        aliases = [strip_accents(a) for a in fdef.get("aliases", [])]
        # search zones: mapped sections, else whole text around aliases
        zones = [(s["text"], s) for s in cands]
        if fid in ("visas_juridiques", "service_contractant"):
            zones = [(s["text"], s) for s in sections]
        if not zones and typ in ("percent", "number", "duration_days", "duration_months", "text", "list", "enum"):
            for a in aliases:
                for m in re.finditer(re.escape(a), lowfull):
                    sent = sentence_around(full, m.start(), m.end())
                    sec = next((s for s in sections if s["start"] <= m.start() < s["end"]), None)
                    zones.append((sent, sec))
                    if len(zones) > 4:
                        break
        seen = set()
        for ztext, sec in zones:
            art = sec.get("article") if sec else None
            page = sec.get("page") if sec else None
            low = strip_accents(ztext)
            if typ in ("percent", "number", "duration_days", "duration_months"):
                unit = {"percent": r"\s*%", "duration_days": r"\s*(?:jours?|mois)\b", "duration_months": r"\s*mois", "number": r""}[typ]
                found = False
                for a in aliases or [""]:
                    for m in re.finditer(re.escape(a), low):
                        window = ztext[m.start(): m.start() + 160]
                        mm = re.search(r"(\d[\d \u202f.,]*)\)?" + unit, window, re.I) if unit else re.search(r"(\d[\d \u202f.,]*)", window)
                        blank = BLANK_RE.search(window)
                        if blank and (not mm or blank.start() < mm.start()):
                            q = sentence_around(ztext, m.start() + blank.start())
                            if q not in seen:
                                occs.append({"value": None, "quote": q, "article": art, "page": page, "lot": None})
                                seen.add(q)
                            found = True
                        elif mm:
                            q = sentence_around(ztext, m.start() + mm.start())
                            key = (q, mm.group(1))
                            if key not in seen:
                                val = parse_number(mm.group(1))
                                if typ == "duration_days" and val is not None and re.search(r"mois", mm.group(0), re.I):
                                    val = val * 30  # months -> days
                                occs.append({"value": str(val), "quote": q, "article": art, "page": page, "lot": None})
                                seen.add(key)
                            found = True
                        if found:
                            break
                    if found:
                        break
            elif typ == "enum":
                for v in fdef.get("values", []):
                    pat = strip_accents(v).replace("_", " ")
                    pat = {"revisable": r"\brevisables?\b(?!.*non)", "ferme": r"\bfermes?\b", "consultation": r"\bconsultation\b",
                           "ao_ouvert": r"appel d'offres? (national )?ouvert"}.get(v, re.escape(pat))
                    m = re.search(pat, low)
                    if m and not (v == "revisable" and re.search(r"non revisables?", low)):
                        q = sentence_around(ztext, m.start(), m.end())
                        if q not in seen:
                            occs.append({"value": v, "quote": q, "article": art, "page": page, "lot": None})
                            seen.add(q)
                        break
            elif typ == "list" and fid in ("criteres_evaluation", "sous_criteres_points"):
                for line in ztext.split("\n"):
                    m = re.search(r"(\d+)\s*points?", line, re.I)
                    if m and ":" in line and not re.search(r"not[ée]es? sur|total|inf[ée]rieure", line, re.I):
                        occs.append({"value": m.group(1) if fid == "sous_criteres_points" else line.strip(" -"), "quote": line.strip(),
                                     "article": art, "page": page, "lot": None})
            elif typ == "list" and fid == "visas_juridiques":
                for m in re.finditer(r"(?:loi|d[ée]cret(?: pr[ée]sidentiel| ex[ée]cutif)?|ordonnance)\s*n°?\s*(\d{2}-\d{2,3})", ztext, re.I):
                    occs.append({"value": m.group(1), "quote": sentence_around(ztext, m.start(), m.end()), "article": art, "page": page, "lot": None})
            elif fid == "service_contractant":
                for m in ORG_RE.finditer(ztext):
                    v = " ".join(m.group(0).split())
                    if strip_accents(v) not in {strip_accents(o["value"]) for o in occs}:
                        occs.append({"value": v, "quote": sentence_around(ztext, m.start(), m.end()), "article": art, "page": page, "lot": None})
            else:
                q = None
                heading = ztext.split("\n", 1)[0]
                body = ztext.split("\n", 1)[1].strip() if "\n" in ztext else ""
                for a in aliases:
                    i = low.find(a)
                    if i >= 0:
                        q = sentence_around(ztext, i, i + len(a))
                        if q.strip() == heading.strip() and body:
                            q = body[:300]
                        break
                if q and q not in seen:
                    occs.append({"value": None if is_blank(q) else q[:200], "quote": q, "article": art, "page": page, "lot": None})
                    seen.add(q)
        if fid == "total_points_annonce":
            occs = []
            for s in cands:
                m = re.search(r"(?:not[ée]e?s? sur|sur un total de|total(?: de)?)\s*(\d+)\s*points?", s["text"], re.I)
                if m:
                    occs.append({"value": m.group(1), "quote": sentence_around(s["text"], m.start(), m.end()), "article": s["article"], "page": s["page"], "lot": None})
        if fid == "note_eliminatoire":
            occs = []
            for s in cands:
                m = re.search(r"(?:inf[ée]rieure? [àa]|note (?:minimale|[ée]liminatoire)[^\d]{0,20})\s*(\d+)\s*points?", s["text"], re.I)
                if m:
                    occs.append({"value": m.group(1), "quote": sentence_around(s["text"], m.start(), m.end()), "article": s["article"], "page": s["page"], "lot": None})
        for o in occs:
            o["quote_verified"] = True
            o["method"] = "heuristic"
        res[fid] = occs
    return res
