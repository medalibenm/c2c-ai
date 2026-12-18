"""LLM judgement of meaning-based rules: field + rule (+ mapped section excerpts) →
respected | not_respected | missing | not_applicable, one call per rule family (chunked)."""
import logging
from concurrent.futures import ThreadPoolExecutor

from . import config, llm
from .checks import finding
from .textutil import quote_in_text

log = logging.getLogger("ouvrage.judge")
CHUNK_RULES = 8
SECTION_EXCERPT = 3500


def judge_rules(rp, rules):
    """Rules the LLM must judge, after code and the text pass."""
    out = []
    from .textpass import TEXTPASS_RULES
    for r in rules:
        t = (r.get("detect") or {}).get("type", "")
        if r["id"] in TEXTPASS_RULES or r["id"] in ("REQ-012", "REQ-007", "LEG-022", "LEG-006"):
            continue
        if t in ("llm", "computed+llm", "regex+llm", "llm+regex") or (t == "structural" and (r.get("detect") or {}).get("hints")) \
                or r["id"] in ("REQ-011",) or r.get("family") == "CMP" and t == "llm":
            out.append(r)
        elif t == "regex" and not rp.fields_by_rule.get(r["id"]):
            out.append(r)
    return out


def _evidence(rp, rule, fields, sections, mapping, extra_fields=()):
    parts = []
    for fid in list(rule.get("_fields") or rp.fields_by_rule.get(rule["id"], [])) + list(extra_fields):
        occs = fields.get(fid, [])
        if occs:
            for o in occs[:4]:
                parts.append(f"- champ {fid} = {o.get('value')!r} | art. {o.get('article')} p.{o.get('page')} | « {o.get('quote')} »")
        else:
            parts.append(f"- champ {fid} : non trouvé par l'extraction")
    sec_ids = set(rp.sections_by_rule.get(rule["id"], []))
    if rule.get("family") == "REQ" and rule["id"] in ("REQ-009", "REQ-010", "REQ-011", "REQ-005"):
        sec_ids |= {"C.besoin", "C.acceptation", "B.recette"}
    if rule["id"] == "REQ-003":
        sec_ids |= {"C.caracteristiques", "C.besoin", "D.bpu", "D.dqe"}
    if rule["id"] == "REQ-006":
        sec_ids |= {"B.pieces"}
    used = 0
    for m in mapping:
        if m["section_id"] in sec_ids and used < 4:
            s = sections[m["idx"]]
            parts.append(f"[section {m['section_id']} – {s['heading']} – p.{s['page']}]\n{s['text'][:SECTION_EXCERPT]}")
            used += 1
    return "\n".join(parts)


def _examples(rp, rid):
    ex = rp.findings_by_rule.get(rid, [])[:2]
    return "; ".join(f"{e['id']}: {e['text']}" for e in ex)


VERDICT_SCHEMA = llm.obj({"results": llm.arr(llm.obj({
    "rule_id": llm.STR,
    "verdict": llm.enum(["respected", "not_respected", "missing", "not_applicable"]),
    "quote": llm.nullable(llm.STR),
    "article": llm.nullable(llm.STR),
    "match": llm.nullable(llm.STR),
    "reason": llm.STR,
}))})

SYSTEM = (
    "Tu es l'auditeur d'Ouvrage : tu vérifies un cahier des charges (marché public informatique, Algérie) règle par règle. "
    "Pour chaque règle : verdict = respected (le document satisfait la règle), not_respected (le document contient un passage "
    "qui viole la règle : donne la citation EXACTE copiée du document), missing (l'élément exigé n'existe pas dans le document), "
    "not_applicable (la règle ne concerne pas ce dossier). Utilise les indications (hints) de la règle. "
    "Règle d'or : pas de citation exacte, pas de not_respected. `match` = le mot ou la courte expression fautive. "
    "reason : une phrase en français, factuelle. Pour STD-014 (bon exemple), verdict = respected seulement si le document cite "
    "correctement une norme d'interopérabilité (c'est un point positif)."
)


def run_judge(rp, rules, facts, fields, sections, mapping, doc_text, full_text_fallback):
    if not rules:
        return [], []
    if llm.is_offline():
        return [], [r["id"] for r in rules]  # "to review": needs an LLM
    fam = {}
    for r in rules:
        fam.setdefault(r.get("family"), []).append(r)
    batches = []
    for f, rs in fam.items():
        for i in range(0, len(rs), CHUNK_RULES):
            batches.append(rs[i:i + CHUNK_RULES])
    facts_txt = ", ".join(f"{k}={v}" for k, v in facts.items() if v not in (None, [], ""))

    def run(batch):
        blocks = []
        for r in batch:
            hints = (r.get("detect") or {}).get("hints") or r.get("hints") or ""
            ev = _evidence(rp, r, fields, sections, mapping)
            blocks.append(f"### {r['id']} – {r['title']}\nIndications : {hints}\nMessage type : {r['message']}\n"
                          f"Exemples réels : {_examples(rp, r['id'])}\nÉléments du document :\n{ev or '(aucun élément ciblé)'}")
        user = f"Faits du dossier : {facts_txt}\n\n" + "\n\n".join(blocks)
        if sum(len(b) for b in blocks) < 2000:  # little targeted evidence: give the model the document
            user += "\n\n### Document complet (extrait)\n" + full_text_fallback[:60000]
        return llm.json_call(SYSTEM, user, VERDICT_SCHEMA, tier="judge", max_tokens=8000)

    findings, review = [], []
    with ThreadPoolExecutor(max_workers=config.MAX_PARALLEL_LLM) as ex:
        futs = [(b, ex.submit(run, b)) for b in batches]
        for batch, fut in futs:
            try:
                res = fut.result()
            except llm.LLMError as e:
                log.warning("judge batch failed: %s", e)
                review += [r["id"] for r in batch]
                continue
            ids = {r["id"] for r in batch}
            for item in res.get("results", []):
                rid = item.get("rule_id")
                if rid not in ids:
                    continue
                v = item.get("verdict")
                if rid == "STD-014":
                    if v == "respected" and item.get("quote") and quote_in_text(item["quote"], doc_text):
                        findings.append(finding(rid, "positive", [{"quote": item["quote"], "article": item.get("article")}],
                                                method="llm", reason=item.get("reason", "")))
                    continue
                if v == "not_respected":
                    q = item.get("quote")
                    ok = quote_in_text(q, doc_text)
                    findings.append(finding(rid, "not_respected" if ok else "unverified",
                                            [{"quote": q, "article": item.get("article")}], method="llm",
                                            reason=item.get("reason", ""), placeholders={"match": item.get("match") or (q or "")[:80]},
                                            needs_confirmation=not ok))
                elif v == "missing":
                    findings.append(finding(rid, "missing", [], method="llm", reason=item.get("reason", ""),
                                            placeholders={"match": item.get("match") or ""}, needs_confirmation=True))
    return findings, review
