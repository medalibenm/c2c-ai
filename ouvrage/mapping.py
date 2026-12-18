import re
"""Map document sections to 06_cps_structure.yaml: aliases (rapidfuzz) → key terms → LLM fallback."""
import logging

from rapidfuzz import fuzz

from . import llm
from .sections import norm

log = logging.getLogger("ouvrage.mapping")
ALIAS_THRESHOLD = 88
KEYTERM_MIN = 2


def _alias_table(rp):
    choices, owners = [], []
    for s in rp.sections:
        for a in [s["title"]] + list(s.get("aliases", []) or []):
            choices.append(norm(a))
            owners.append(s["id"])
    return choices, owners


def _score(h, c):
    """Heading vs alias. Full-string similarity, or the alias contained in the heading
    when it covers most of it ("objet" must not win over "objet du marche")."""
    s = fuzz.token_sort_ratio(h, c)
    ht, ct = re.split(r"[ ']+", h), re.split(r"[ ']+", c)  # split elisions: d'evaluation -> d evaluation
    if ct and set(ct) <= set(ht) and len(ct) / len(ht) >= 0.6:
        s = max(s, 95 + min(len(ct), 5))
    return s


def _best_alias(h, choices):
    best = None
    for i, c in enumerate(choices):
        sc = _score(h, c)
        if best is None or sc > best[0] or (sc == best[0] and len(c) > len(choices[best[1]])):
            best = (sc, i)
    return best


def map_sections(doc_sections, rp, use_llm=True):
    choices, owners = _alias_table(rp)
    results = []
    unmatched = []
    for sec in doc_sections:
        h = norm(sec.get("title") or sec.get("heading"))
        res = {"idx": sec["idx"], "heading": sec["heading"], "page": sec["page"], "article": sec["article"],
               "section_id": None, "method": "unmatched", "score": 0}
        if h and len(h) >= 3:
            best = _best_alias(h, choices)
            if best and best[0] >= ALIAS_THRESHOLD:
                res.update(section_id=owners[best[1]], method="alias", score=round(best[0]))
        if not res["section_id"] and sec.get("kind") == "part":
            res["method"] = "part_heading"
            results.append(res)
            continue
        if not res["section_id"]:
            body = norm(sec["text"][:4000])
            scores = []
            for s in rp.sections:
                terms = [norm(t) for t in s.get("key_terms", []) or []]
                hit = sum(1 for t in terms if t and t in body)
                if hit:
                    scores.append((hit, s["id"]))
            scores.sort(reverse=True)
            if scores and scores[0][0] >= KEYTERM_MIN and (len(scores) == 1 or scores[0][0] > scores[1][0]):
                res.update(section_id=scores[0][1], method="key_terms", score=scores[0][0])
        if not res["section_id"]:
            unmatched.append((sec, res))
        results.append(res)
    if use_llm and unmatched and not llm.is_offline():
        _llm_fallback(unmatched, rp)
    return results


def _llm_fallback(unmatched, rp):
    catalogue = "\n".join(f"{s['id']}: {s['title']}" for s in rp.sections)
    items = "\n\n".join(f"[{res['idx']}] Titre: {sec['heading']}\nDébut: {sec['text'][:400]}" for sec, res in unmatched[:80])
    schema = llm.obj({"matches": llm.arr(llm.obj({"idx": {"type": "integer"}, "section_id": llm.STR}))})
    system = ("Tu classes les sections d'un cahier des charges algérien (marché public informatique) dans une structure type. "
              "Pour chaque section, renvoie l'id de la structure type qui correspond le mieux, ou \"none\" si aucune ne convient "
              "(formulaires, pages de garde, tableaux sans titre…).")
    user = f"Structure type :\n{catalogue}\n\nSections à classer :\n{items}"
    try:
        out = llm.json_call(system, user, schema, tier="extract", max_tokens=4000)
    except llm.LLMError as e:
        log.warning("section LLM fallback failed: %s", e)
        return
    by_idx = {res["idx"]: res for _, res in unmatched}
    for m in out.get("matches", []):
        r = by_idx.get(m.get("idx"))
        if r and m.get("section_id") in rp.section_by_id:
            r.update(section_id=m["section_id"], method="ai", score=None)
