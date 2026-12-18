"""Whole-text pass: regex candidates (brands, blanks, vague words, norms without equivalence,
open scope, negotiation, manufacturer authorisation) confirmed or dismissed by the LLM in context."""
import logging
import re

from . import llm
from .checks import finding
from .textutil import sentence_around, strip_accents

log = logging.getLogger("ouvrage.textpass")
TEXTPASS_RULES = ["LEG-001", "STD-001", "REQ-001", "REQ-004", "IT-016", "IT-017", "LEG-023"]
FORM_SECTIONS = {"D.formulaires", "D.memoire"}
MAX_CANDIDATES_PER_RULE = 12


def candidates(rp, doc, sections, mapping, app):
    sec_of = {m["idx"]: m["section_id"] for m in mapping}
    text = doc.text
    out = {}
    for rid in TEXTPASS_RULES:
        if rid not in app:
            continue
        rule = rp.rule_by_id[rid]
        pats = (rule.get("detect") or {}).get("patterns") or []
        seen = set()
        for p in pats:
            for m in re.finditer(p, text, re.I):
                sec = next((s for s in sections if s["start"] <= m.start() < s["end"]), None)
                if sec and sec_of.get(sec["idx"]) in FORM_SECTIONS and rid == "REQ-004":
                    continue  # blanks in bidder forms are meant to be filled by bidders
                a = max(0, m.start() - 160)
                b = min(len(text), m.end() + 200)
                ctx = text[a:b].replace("\n", " ")
                key = (m.group(0).lower(), sec["idx"] if sec else None)
                if key in seen:
                    continue
                seen.add(key)
                out.setdefault(rid, []).append({"match": m.group(0), "context": ctx, "offset": m.start(),
                                                "line": sentence_around(text, m.start(), m.end()),
                                                "article": sec.get("article") if sec else None,
                                                "page": doc.page_of(m.start())})
        if rid in out:
            out[rid] = out[rid][:MAX_CANDIDATES_PER_RULE]
    return out


def _offline_confirm(rid, c):
    after = strip_accents(c["context"][c["context"].lower().find(c["match"].lower()):][:180])
    if rid in ("LEG-001", "STD-001"):
        return "ou equivalent" not in after and "ou similaire" not in after
    if rid == "REQ-001":
        tail = after[len(c["match"]):len(c["match"]) + 40]
        return not re.search(r"\d", tail)
    return True


def confirm(rp, cands, facts):
    """Returns findings (one per rule, occurrences = confirmed candidates)."""
    out = []
    for rid, cs in cands.items():
        rule = rp.rule_by_id[rid]
        confirmed = []
        if llm.is_offline():
            confirmed = [(c, "Candidat regex confirmé par heuristique (mode hors ligne).") for c in cs if _offline_confirm(rid, c)]
        else:
            schema = llm.obj({"decisions": llm.arr(llm.obj({"i": {"type": "integer"}, "is_defect": llm.BOOL, "reason": llm.STR}))})
            system = ("Tu vérifies des candidats repérés par expression régulière dans un cahier des charges algérien. "
                      "Pour chacun, décide si c'est vraiment le défaut décrit par la règle, en lisant le contexte. Sois strict : "
                      "en cas de doute (contexte insuffisant), is_defect = false. Raison en une phrase, en français.")
            items = "\n".join(f"[{i}] « {c['match']} » … {c['context']} …" for i, c in enumerate(cs))
            user = (f"Règle {rid} – {rule['title']}\nIndications : {(rule.get('detect') or {}).get('hints') or rule.get('hints') or ''}\n"
                    f"Message type : {rule['message']}\n\nCandidats :\n{items}")
            try:
                res = llm.json_call(system, user, schema, tier="judge", max_tokens=4000)
                by_i = {d["i"]: d for d in res.get("decisions", [])}
                confirmed = [(c, by_i[i]["reason"]) for i, c in enumerate(cs) if by_i.get(i, {}).get("is_defect")]
            except llm.LLMError as e:
                log.warning("textpass LLM failed for %s: %s", rid, e)
                confirmed = [(c, "Non confirmé (erreur LLM) – à vérifier.") for c in cs if _offline_confirm(rid, c)]
        if confirmed:
            occ, by_line = [], {}
            for c, r in confirmed:
                if c["line"] in by_line:
                    by_line[c["line"]]["match"] += ", " + c["match"]
                    continue
                o = {"quote": c["line"], "match": c["match"], "article": c["article"], "page": c["page"], "reason": r}
                by_line[c["line"]] = o
                occ.append(o)
            out.append(finding(rid, "not_respected", occ, method="regex+llm" if not llm.is_offline() else "regex+heuristic",
                               reason=confirmed[0][1],
                               placeholders={"match": ", ".join(dict.fromkeys(c["match"] for c, _ in confirmed)),
                                             "context": confirmed[0][0]["line"][:120]}))
    return out
