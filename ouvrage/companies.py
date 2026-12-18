"""Company (tenant) rules: companies/<tenant>/rules.yaml, family CMP. Stricter than the law, never looser."""
import re
from pathlib import Path

import yaml

from . import config
from .checks import finding
from .textutil import parse_number

SAFE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


def company_dir(tenant):
    if not SAFE.match(tenant or ""):
        raise ValueError("invalid tenant id")
    return config.COMPANIES_DIR / tenant


def load_company_rules(rp, tenant):
    """Returns (rules, conflicts). A rule looser than a legal limit is not loaded: it is reported as a conflict."""
    if not tenant:
        return [], []
    p = company_dir(tenant) / "rules.yaml"
    if not p.exists():
        return [], []
    doc = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    rules, conflicts = [], []
    for r in doc.get("rules", []):
        r = {**r, "family": "CMP", "company": tenant}
        r.setdefault("evidence", "company_policy")
        r.setdefault("when", "true")
        fc = r.get("field_check") or {}
        fid = fc.get("field")
        if fid:
            if fid not in rp.field_by_id:
                conflicts.append({"rule": r["id"], "issue": f"champ inconnu {fid}"})
                continue
            legal = rp.field_by_id[fid].get("check") or {}
            if "max" in fc and "max" in legal and fc["max"] > legal["max"]:
                conflicts.append({"rule": r["id"], "issue": f"plafond {fc['max']} plus permissif que la limite légale/pratique {legal['max']} "
                                                            f"({', '.join(rp.field_by_id[fid]['rules'])}) – à signaler au client, non encodé"})
                continue
            if "min" in fc and "min" in legal and fc["min"] < legal["min"]:
                conflicts.append({"rule": r["id"], "issue": f"minimum {fc['min']} plus permissif que {legal['min']} – non encodé"})
                continue
            r["_fields"] = [fid]
        elif r.get("fields"):
            r["_fields"] = list(r["fields"])
        rules.append(r)
    return rules, conflicts


def check_company_rules(rules, fields, app):
    out = []
    for r in rules:
        if r["id"] not in app:
            continue
        fc = r.get("field_check") or {}
        fid = fc.get("field")
        if not fid:
            continue
        occs = [o for o in fields.get(fid, []) if o.get("value") not in (None, "")]
        if not occs:
            if fc.get("required"):
                out.append(finding(r["id"], "missing", [], reason=f"« {fid} » absent.", needs_confirmation=True))
            continue
        for o in occs:
            n = parse_number(o["value"])
            if n is None:
                continue
            if ("max" in fc and n > fc["max"]) or ("min" in fc and n < fc["min"]):
                out.append(finding(r["id"], "limit", [{"quote": o.get("quote"), "article": o.get("article"), "page": o.get("page")}],
                                   reason=f"{fid} = {n:g} (politique : {'max ' + str(fc['max']) if 'max' in fc else 'min ' + str(fc['min'])})",
                                   placeholders={"value": f"{n:g}"}))
                break
    return out
