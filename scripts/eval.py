"""SOP 3 – evaluate the audit on the real corpus (05_corpus_findings.yaml).

  python scripts/eval.py download          # fetch each document once into eval/docs/ (keep them: sites move files)
  python scripts/eval.py run [--llm-facts] # audit every document, write eval/runs/<date>/, append eval/results.md
  python scripts/eval.py extraction        # compare extracted fields with eval/labels/<doc-id>.yaml (if present)

Facts: eval/facts/<doc-id>.yaml holds the CONFIRMED facts, so the eval tests detection, not fact guessing.
--llm-facts runs a second pass with the LLM-proposed facts to measure the end-to-end drop.

Match rule: a corpus finding is CAUGHT if the report has a finding (not "positive", not "unverified") whose rule id is one
of the finding's listed rules. If the corpus text has a «quoted» excerpt and the report quotes something, the overlap is
also checked and reported (quote_overlap) – SOP: "the quote overlaps the defect".
Good-practice findings (STD-014, CERIST-03 DAT-004 "Bon exemple") must NOT produce a defect; they are scored separately.
"""
import json
import re
import sys
import urllib.request
from collections import defaultdict
from datetime import date
from pathlib import Path

import yaml
from rapidfuzz import fuzz

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ouvrage import llm, pipeline  # noqa: E402
from ouvrage.rulepack import load_rulepack  # noqa: E402
from ouvrage.textutil import strip_accents  # noqa: E402

EVAL = ROOT / "eval"
DOCS = EVAL / "docs"


def corpus():
    return load_rulepack().corpus


def doc_path(doc):
    ext = ".pdf" if doc["url"].lower().endswith(".pdf") else ".bin"
    return DOCS / f"{doc['id']}{ext}"


def download():
    DOCS.mkdir(parents=True, exist_ok=True)
    for d in corpus()["documents"]:
        p = doc_path(d)
        if p.exists():
            print("have", p.name)
            continue
        try:
            req = urllib.request.Request(d["url"], headers={"User-Agent": "ouvrage-eval/0.2"})
            with urllib.request.urlopen(req, timeout=60) as r:
                p.write_bytes(r.read())
            print("got ", p.name)
        except Exception as e:  # sites move or delete files: record and continue
            print("FAIL", d["id"], e)


def is_good_practice(f):
    return f["text"].lower().startswith(("bon exemple", "bon contre-exemple")) or f["rule"] == ["STD-014"]


def quoted(text):
    return re.findall(r"«\s*([^»]{4,120}?)\s*»", text)


def run(llm_facts=False):
    rp = load_rulepack()
    c = corpus()
    out_dir = EVAL / "runs" / date.today().isoformat()
    out_dir.mkdir(parents=True, exist_ok=True)
    per_rule = defaultdict(lambda: {"total": 0, "caught": 0})
    rows, good = [], []
    docs_run = 0
    for d in c["documents"]:
        p = doc_path(d)
        if not p.exists():
            print("missing doc (run download first):", d["id"])
            continue
        s = pipeline.analyze(p.name, p.read_bytes())
        fp = EVAL / "facts" / f"{d['id']}.yaml"
        if llm_facts or not fp.exists():
            facts = s["facts_proposal"]["facts"]
            src = "proposed"
        else:
            facts = yaml.safe_load(fp.read_text(encoding="utf-8"))
            src = "confirmed"
        rep = pipeline.audit(s["doc_id"], facts, tenant=None)
        (out_dir / f"{d['id']}{'-llmfacts' if llm_facts else ''}.json").write_text(json.dumps(rep, ensure_ascii=False, default=str), encoding="utf-8")
        docs_run += 1
        fired = {f["rule_id"]: f for f in rep["findings"] if f["status"] not in ("unverified", "positive")}
        positives = {f["rule_id"] for f in rep.get("positives", [])}
        for fnd in [x for x in c["findings"] if x["doc"] == d["id"]]:
            if is_good_practice(fnd):
                defect = [r for r in fnd["rule"] if r in fired]
                good.append({"id": fnd["id"], "ok": not defect, "positive_note": bool(set(fnd["rule"]) & positives), "wrongly_fired": defect})
                continue
            hit = [r for r in fnd["rule"] if r in fired]
            overlap = None
            q = quoted(fnd["text"])
            if hit and q:
                quotes = " ".join((o.get("quote") or "") for r in hit for o in fired[r]["occurrences"])
                overlap = max((fuzz.partial_ratio(strip_accents(x), strip_accents(quotes)) for x in q), default=0) >= 80
            for r in fnd["rule"]:
                per_rule[r]["total"] += 1
                per_rule[r]["caught"] += int(r in fired)
            sev = max((rp.effective_severity(rp.rule_by_id[r], rep["facts"]) for r in fnd["rule"] if r in rp.rule_by_id),
                      key=["SUGGESTION", "MINEUR", "MAJEUR", "BLOQUANT"].index, default="MINEUR")
            rows.append({"id": fnd["id"], "doc": d["id"], "rules": fnd["rule"], "caught": bool(hit), "by": hit,
                         "quote_overlap": overlap, "severity": sev, "facts": src})
    n = len(rows)
    caught = sum(r["caught"] for r in rows)
    bl = [r for r in rows if r["severity"] == "BLOQUANT"]
    summary = {
        "date": date.today().isoformat(), "llm": llm.describe(), "pack_version": "0.2", "docs": docs_run,
        "findings": n, "recall": round(caught / n, 3) if n else None,
        "recall_bloquant": round(sum(r["caught"] for r in bl) / len(bl), 3) if bl else None,
        "good_practice_ok": f"{sum(g['ok'] for g in good)}/{len(good)}", "facts": "llm-proposed" if llm_facts else "confirmed where available",
    }
    (out_dir / f"summary{'-llmfacts' if llm_facts else ''}.json").write_text(json.dumps(
        {"summary": summary, "rows": rows, "good_practice": good, "per_rule": per_rule}, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = [f"\n## {summary['date']} – {summary['llm'].get('provider')} {summary['llm'].get('judge_model', '')} – pack v0.2",
             f"- docs {docs_run}, findings {n}, **recall {summary['recall']}**, recall BLOQUANT {summary['recall_bloquant']}, "
             f"good practice OK {summary['good_practice_ok']}, facts: {summary['facts']}",
             "- per rule: " + ", ".join(f"{r} {v['caught']}/{v['total']}" for r, v in sorted(per_rule.items())),
             "- misses: " + ", ".join(f"{r['id']} ({'/'.join(r['rules'])})" for r in rows if not r["caught"])]
    with open(EVAL / "results.md", "a", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


def extraction():
    rp = load_rulepack()
    tot = ok = 0
    for lp in sorted((EVAL / "labels").glob("*.yaml")):
        labels = yaml.safe_load(lp.read_text(encoding="utf-8")) or {}
        d = next((x for x in corpus()["documents"] if x["id"] == lp.stem), None)
        if not d or not doc_path(d).exists():
            continue
        s = pipeline.analyze(doc_path(d).name, doc_path(d).read_bytes())
        from ouvrage.extract import extract_fields
        from ouvrage.ingest import Document
        from ouvrage.sections import split_sections
        st = pipeline.load_doc(s["doc_id"])
        doc = Document.from_dict(st["doc"])
        fields = extract_fields(doc, split_sections(doc), rp, list(labels))
        for fid, expected in labels.items():
            got = [o.get("value") for o in fields.get(fid, []) if o.get("value") is not None]
            good = (expected is None and not got) or (expected is not None and any(strip_accents(str(expected)) in strip_accents(str(g)) for g in got))
            tot += 1
            ok += int(good)
            if not good:
                print(f"{lp.stem} {fid}: expected {expected!r}, got {got!r}")
    print(f"extraction accuracy: {ok}/{tot}" + (f" = {ok / tot:.0%}" if tot else ""))


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "run"
    {"download": download, "run": lambda: run("--llm-facts" in sys.argv), "extraction": extraction}[cmd]()
