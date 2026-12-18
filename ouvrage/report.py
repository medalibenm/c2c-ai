"""Assemble the report: one finding per rule, severity / basis / evidence / legal article / fix from the rule pack."""
import logging
from collections import defaultdict

from . import rag
from .rulepack import WEIGHTS

log = logging.getLogger("ouvrage.report")
STATUS_PRIORITY = ["positive", "unverified", "missing", "blank", "not_respected", "limit", "contradiction"]
STATUS_LABEL = {"missing": "Absent", "blank": "Laissé en blanc", "not_respected": "Non conforme", "limit": "Hors limite",
                "contradiction": "Contradiction", "unverified": "À vérifier (citation non retrouvée)", "positive": "Bon point"}


class _Default(dict):
    def __missing__(self, k):
        return "…"


def fill(template, ph):
    try:
        return (template or "").format_map(_Default({k: v for k, v in (ph or {}).items() if not isinstance(v, (list, dict))}))
    except (ValueError, IndexError):
        return template


def merge(findings):
    by = {}
    for f in findings:
        g = by.get(f["rule_id"])
        if not g:
            by[f["rule_id"]] = {**f, "occurrences": list(f["occurrences"]), "reasons": [f["reason"]] if f["reason"] else []}
            continue
        if STATUS_PRIORITY.index(f["status"]) > STATUS_PRIORITY.index(g["status"]):
            g["status"], g["method"] = f["status"], f["method"]
            g["placeholders"] = {**g["placeholders"], **f["placeholders"]}
            g["needs_confirmation"] = f["needs_confirmation"]
        else:
            g["placeholders"] = {**f["placeholders"], **g["placeholders"]}
        seen = {(o.get("quote") or "")[:80] for o in g["occurrences"]}
        g["occurrences"] += [o for o in f["occurrences"] if (o.get("quote") or "")[:80] not in seen]
        if f["reason"] and f["reason"] not in g["reasons"]:
            g["reasons"].append(f["reason"])
    return list(by.values())


def _fix(rp, rule, finding, tenant):
    fix = rule.get("fix")
    out = {"hint": None, "clause": None, "company_example": None}
    ids = rp.clause_ids_in_fix(fix)
    if ids:
        cid = ids[0]
        if len(ids) > 1:
            q = " ".join((o.get("quote") or "") for o in finding["occurrences"][:2]) + " " + rule["title"]
            hits = rag.get_index("clauses").search(q, k=len(rp.clauses), filters={"clause_id": ids})
            if hits:
                cid = hits[0]["clause_id"]
        c = rp.clauses[cid]
        out["clause"] = {"id": cid, "text": c.get("text"), "provenance": c.get("provenance"), "legal_review": bool(c.get("legal_review")),
                         "alternatives": [i for i in ids if i != cid]}
    elif fix:
        out["hint"] = fix
    if tenant and finding["status"] != "positive":
        try:
            secs = rp.sections_by_rule.get(rule["id"], [])
            hits = rag.search_company(tenant, rule["title"], k=1, doc_types=["cdc", "contract"], section_ids=secs) if secs else []
            if hits:
                h = hits[0]
                out["company_example"] = {"title": h["title"], "version": h["version"], "article": h.get("article"),
                                          "text": h["text"][:900], "score": round(h["score"], 3)}
        except Exception as e:  # retrieval is an aid; never break the report
            log.warning("company example retrieval failed: %s", e)
    return out


def build(rp, facts, merged, extra_rules, tenant, to_confirm, to_review, meta):
    rules = {**rp.rule_by_id, **{r["id"]: r for r in extra_rules}}
    items, positives = [], []
    for f in merged:
        rule = rules.get(f["rule_id"])
        if not rule:
            continue
        sev = rp.effective_severity(rule, facts)
        ph = dict(f["placeholders"])
        ph.setdefault("integrations", ", ".join(facts.get("integrations") or []) or "les systèmes existants")
        ph.setdefault("nature", facts.get("nature") or "…")
        if facts.get("amount_ttc_dzd"):
            ph.setdefault("amount", f"{facts['amount_ttc_dzd']:,.0f}".replace(",", " "))
        legal = [{"id": rid, **{k: rp.legal[rid].get(k) for k in ("instrument", "article", "title", "text", "quote", "summary", "status")}}
                 for rid in rule.get("legal_refs", []) or [] if rid in rp.legal]
        item = {
            "rule_id": rule["id"], "family": rule.get("family"), "title": rule["title"],
            "severity": sev, "severity_base": rule["severity"], "weight": WEIGHTS[sev],
            "status": f["status"], "status_label": STATUS_LABEL.get(f["status"], f["status"]),
            "message": fill(rule.get("message"), ph), "reasons": f.get("reasons", []),
            "occurrences": f["occurrences"][:8], "method": f["method"],
            "needs_confirmation": f.get("needs_confirmation", False),
            "counts_in_score": f["status"] not in ("unverified", "positive"),
            "basis": rule.get("basis"), "evidence": rule.get("evidence"), "legal": legal,
            "never_say_law": rule.get("evidence") in ("inferred", "foreign_reference", "company_policy"),
            "fix": _fix(rp, rule, f, tenant),
            "missing_sections": ph.get("section_ids") if rule["id"] == "REQ-012" else None,
        }
        if rule.get("family") == "CMP" and tenant:
            src = rule.get("source") or {}
            try:
                q = f"{src.get('title', '')} {rule['title']}"
                hits = rag.search_company(tenant, q, k=10, doc_types=["policy"])
                exact = [h for h in hits if src.get("article") and str(h.get("article")) == str(src["article"])]
                hits = exact or hits
                if hits:
                    item["company_source"] = {k: hits[0].get(k) for k in ("title", "version", "status", "article", "date")} | {"text": hits[0]["text"][:900]}
            except Exception as e:
                log.warning("company source retrieval failed: %s", e)
        topics = rule.get("reference_topics")
        if not topics and rule.get("family") in ("REQ", "STD"):
            topics = None
        if rule.get("family") in ("REQ",) or topics:
            try:
                refs = rag.search_reference(rule["title"] + " " + (rule.get("message") or ""), topics=topics, k=1)
                item["reference"] = [{"title": r["title"], "authority": r["authority"], "source_id": r["source_id"],
                                      "text": r["text"][:700]} for r in refs]
            except Exception as e:
                log.warning("reference retrieval failed: %s", e)
        (positives if f["status"] == "positive" else items).append(item)

    sev_rank = {"BLOQUANT": 0, "MAJEUR": 1, "MINEUR": 2, "SUGGESTION": 3}
    items.sort(key=lambda x: (not x["counts_in_score"], sev_rank[x["severity"]], x["rule_id"]))
    counted = [i for i in items if i["counts_in_score"]]
    score = max(0, 100 - sum(i["weight"] for i in counted))
    blocked = any(i["severity"] == "BLOQUANT" for i in counted)
    verdict = "NON CONFORME" if blocked else ("CONFORME AVEC RÉSERVES" if score < 85 else "CONFORME")
    counts = defaultdict(int)
    for i in counted:
        counts[i["severity"]] += 1
    return {
        **meta,
        "score": score, "verdict": verdict, "counts": dict(counts),
        "findings": items, "positives": positives,
        "to_confirm": [{"rule_id": r, "title": rules[r]["title"]} for r in to_confirm if r in rules],
        "to_review": [{"rule_id": r, "title": rules[r]["title"]} for r in to_review if r in rules],
        "scoring": "100 − Σ poids (BLOQUANT 25, MAJEUR 10, MINEUR 3, SUGGESTION 0), une fois par règle ; "
                   "tout BLOQUANT ⇒ NON CONFORME. Les règles « à confirmer » / « à vérifier » ne comptent pas.",
        "disclaimer": "Aide à la rédaction et à l'audit, pas un avis juridique. Les éléments « to_verify » / « legal_review » "
                      "doivent être confirmés par un juriste avant de qualifier un document de « conforme ».",
    }
