"""Audit pipeline: upload → sections → mapping → facts (confirmed by user) → rules → extraction →
join → code checks → LLM judgement → whole-text pass → report."""
import json
import logging
import time
from datetime import datetime, timezone

from . import config, llm, rag
from .checks import computed_rules, drop_subsumed, grid_check, missing_sections, run_field_checks
from .companies import check_company_rules, load_company_rules
from .extract import extract_fields, fields_for_rules, heuristic_extract
from .facts import propose_facts
from .ingest import Document, load_bytes
from .judge import judge_rules, run_judge
from .mapping import map_sections
from .report import build, merge
from .rulepack import load_rulepack
from .sections import split_sections
from .textpass import candidates, confirm

log = logging.getLogger("ouvrage.pipeline")


def _docs_dir():
    d = config.DATA_DIR / "docs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def save_doc(state):
    (_docs_dir() / f"{state['doc']['doc_id']}.json").write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")


def load_doc(doc_id):
    if not doc_id.isalnum():
        raise ValueError("bad doc id")
    p = _docs_dir() / f"{doc_id}.json"
    if not p.exists():
        raise FileNotFoundError(doc_id)
    return json.loads(p.read_text(encoding="utf-8"))


def analyze(filename, data):
    """Step 1-3: ingest, split, map, propose facts. The user confirms facts before the audit."""
    rp = load_rulepack()
    doc = load_bytes(filename, data)
    sections = split_sections(doc)
    mapping = map_sections(sections, rp)
    proposal = propose_facts(doc, rp)
    state = {"doc": doc.to_dict(), "mapping": mapping, "facts_proposal": proposal,
             "created": datetime.now(timezone.utc).isoformat()}
    save_doc(state)
    return summary(state, sections)


def summary(state, sections=None):
    rp = load_rulepack()
    doc = Document.from_dict(state["doc"])
    sections = sections or split_sections(doc)
    m = state["mapping"]
    return {
        "doc_id": doc.doc_id, "filename": doc.filename, "pages": len(doc.pages), "chars": len(doc.text),
        "low_confidence": doc.low_confidence, "warnings": doc.warnings,
        "sections": [{**x, "standard_title": rp.section_by_id[x["section_id"]]["title"] if x["section_id"] else None} for x in m],
        "mapping_stats": {k: sum(1 for x in m if x["method"] == k) for k in ("alias", "key_terms", "ai", "unmatched", "part_heading")},
        "alias_backlog": [x for x in m if x["method"] in ("ai", "unmatched")],
        "facts_proposal": state["facts_proposal"],
        "facts_schema": rp.schema["facts"], "llm": llm.describe(),
    }


def audit(doc_id, facts, tenant=None):
    t0 = time.time()
    rp = load_rulepack()
    rag.ensure_shared_indexes(rp)
    state = load_doc(doc_id)
    doc = Document.from_dict(state["doc"])
    sections = split_sections(doc)
    mapping = state["mapping"]
    f = rp.derive(facts or {})
    company_rules, conflicts = load_company_rules(rp, tenant)
    applicable, to_confirm = rp.applicable_rules(f, company_rules)
    app_ids = {r["id"] for r in applicable}

    # extraction: fields needed by the selected rules (+ company rule fields)
    fids = fields_for_rules(rp, app_ids)
    for r in company_rules:
        if r["id"] in app_ids:
            fids += [x for x in r.get("_fields", []) if x not in fids]
    fids += [x for x in ("mode_passation", "montant_estime_dzd", "total_points_annonce", "sous_criteres_points") if x not in fids]
    fields = extract_fields(doc, sections, rp, fids)

    findings, decided = run_field_checks(rp, f, fields, app_ids)
    findings += grid_check(rp, fields, app_ids)
    findings += computed_rules(rp, f, fields, sections, app_ids)
    findings += check_company_rules(company_rules, fields, app_ids)
    decided |= {x["rule_id"] for x in findings}

    # whole-text pass
    cands = candidates(rp, doc, sections, mapping, app_ids)
    findings += confirm(rp, cands, f)

    # LLM judgement of the remaining meaning-based rules
    to_judge = [r for r in judge_rules(rp, applicable) if r["id"] not in decided]
    jf, to_review = run_judge(rp, to_judge, f, fields, sections, mapping, doc.text, doc.text)
    findings += jf

    fired = {x["rule_id"] for x in findings if x["status"] != "positive"}
    if "SEC-001" in fired:
        findings = [x for x in findings if x["rule_id"] != "STD-010"]
    findings += missing_sections(rp, f, mapping, fired, app_ids)

    findings = drop_subsumed(findings)
    merged = merge(findings)
    report = build(rp, f, merged, company_rules, tenant, to_confirm, to_review, meta={
        "doc_id": doc.doc_id, "filename": doc.filename, "tenant": tenant,
        "generated": datetime.now(timezone.utc).isoformat(), "llm": llm.describe(),
        "low_confidence": doc.low_confidence, "warnings": doc.warnings,
        "rules_applicable": len(applicable), "company_rule_conflicts": conflicts,
        "facts": {k: v for k, v in f.items()},
        "fields": fields, "seconds": None,
    })
    report["seconds"] = round(time.time() - t0, 1)
    rdir = config.DATA_DIR / "reports"
    rdir.mkdir(parents=True, exist_ok=True)
    (rdir / f"{doc.doc_id}-{int(time.time())}.json").write_text(json.dumps(report, ensure_ascii=False, default=str), encoding="utf-8")
    return report
