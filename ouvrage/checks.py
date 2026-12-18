"""Deterministic checks (no LLM): missing, blank, legal/practice limits, contradictions, grid sums,
procedure vs amount, numbering, missing spec sections."""
from .rulepack import Unknown, safe_eval
from .sections import article_numbering_issues
from .textutil import parse_number, strip_accents


def finding(rule_id, status, occurrences=None, method="code", reason="", placeholders=None, needs_confirmation=False):
    return {"rule_id": rule_id, "status": status, "occurrences": occurrences or [], "method": method,
            "reason": reason, "placeholders": placeholders or {}, "needs_confirmation": needs_confirmation}


def _occ(o):
    return {"quote": o.get("quote"), "article": o.get("article"), "page": o.get("page"), "lot": o.get("lot")}


def _values(occs):
    return [o for o in occs if o.get("value") not in (None, "", "null")]


def _norm_val(v, typ):
    if typ in ("number", "percent", "duration_days", "duration_months"):
        n = parse_number(v)
        return n
    return strip_accents(str(v)).strip(" .")


def field_value(fields, fid):
    vals = _values(fields.get(fid, []))
    return vals[0]["value"] if vals else None


def run_field_checks(rp, facts, fields, applicable_ids):
    """Returns (findings, decided) where decided = set of rule ids settled by code."""
    out, decided = [], set()
    app = set(applicable_ids)
    fx = dict(facts)

    def field_fn(fid):
        return field_value(fields, fid)

    for fdef in rp.fields:
        fid = fdef["id"]
        rules = [r for r in fdef.get("rules", []) if r in app]
        if not rules:
            continue
        chk = fdef.get("check") or {}
        occs = fields.get(fid, [])
        vals = _values(occs)
        blanks = [o for o in occs if o.get("value") in (None, "", "null") and o.get("quote")]
        typ = fdef["type"]
        miss_rule = fdef.get("missing_rule") or rules[0]
        limit_rule = fdef.get("limit_rule") or rules[0]

        required = bool(chk.get("required"))
        if "required_if" in chk:
            try:
                required = safe_eval(chk["required_if"], fx, {"field": field_fn})
            except Unknown:
                required = False
        if required and not vals:
            if blanks:
                if miss_rule in app:
                    out.append(finding(miss_rule, "blank", [_occ(o) for o in blanks],
                                       reason=f"Champ « {fid} » laissé en blanc.", placeholders={"missing_parts": fid}))
                    decided.add(miss_rule)
                if "REQ-004" in app:
                    out.append(finding("REQ-004", "blank", [_occ(o) for o in blanks],
                                       reason=f"Blanc dans « {fid} ».", placeholders={"context": (blanks[0].get("quote") or "")[:120]}))
            elif miss_rule in app:
                out.append(finding(miss_rule, "missing", [], reason=f"Aucune occurrence de « {fid} » trouvée "
                                   f"(mots recherchés : {', '.join(fdef.get('aliases', [])[:5])}).",
                                   placeholders={"missing_parts": fdef["description"].split(' (')[0].lower()},
                                   needs_confirmation=True))
                decided.add(miss_rule)
            continue

        nums = [(parse_number(o["value"]), o) for o in vals] if typ in ("number", "percent", "duration_days", "duration_months") else []
        nums = [(n, o) for n, o in nums if n is not None]
        for n, o in nums:
            bad = None
            if "max" in chk and n > chk["max"]:
                bad = f"{n:g} > maximum {chk['max']}"
            elif "min" in chk and n < chk["min"]:
                bad = f"{n:g} < minimum {chk['min']}"
            elif "equals" in chk and n != chk["equals"]:
                bad = f"{n:g} ≠ {chk['equals']}"
            if bad and limit_rule in app:
                out.append(finding(limit_rule, "limit", [_occ(o)], reason=f"{fid} : {bad}", placeholders={"value": f"{n:g}"}))
                decided.add(limit_rule)

        if chk.get("must_include_any") is not None and vals:
            joined = " ".join(str(o["value"]) + " " + (o.get("quote") or "") for o in vals)
            if not any(x in joined for x in chk["must_include_any"]):
                out.append(finding(rules[0], "not_respected", [_occ(o) for o in vals[:3]],
                                   reason=f"Ne cite aucun de : {', '.join(chk['must_include_any'])}.",
                                   placeholders={"match": ", ".join(str(o['value']) for o in vals[:4])}))
                decided.add(rules[0])
        if chk.get("forbidden_any") and vals:
            bad = [o for o in vals if any(x in (str(o["value"]) + " " + (o.get("quote") or "")) for x in chk["forbidden_any"])]
            if bad:
                out.append(finding(rules[0], "not_respected", [_occ(o) for o in bad[:3]],
                                   reason="Cite un texte abrogé ou un numéro erroné.",
                                   placeholders={"match": ", ".join(str(o['value']) for o in bad[:4])}))
                decided.add(rules[0])

        if chk.get("single_value") and len(vals) > 1:
            by_lot = {}
            for o in vals:
                by_lot.setdefault(o.get("lot"), []).append(o)
            for lot, group in by_lot.items():
                distinct = {}
                for o in group:
                    distinct.setdefault(_norm_val(o["value"], typ), o)
                distinct.pop(None, None)
                if len(distinct) > 1:
                    occ = list(distinct.values())
                    rid = "REQ-006" if "REQ-006" in app else rules[0]
                    if fid == "service_contractant" and "LEG-025" in app:
                        rid = "LEG-025"
                    a, b = occ[0], occ[1]
                    out.append(finding(rid, "contradiction", [_occ(o) for o in occ],
                                       reason=f"« {fid} » a {len(occ)} valeurs différentes" + (f" (lot {lot})" if lot else "") + ".",
                                       placeholders={"a": a.get("article") or "?", "b": b.get("article") or "?",
                                                     "detail": f"{a['value']} contre {b['value']}", "match": f"{a['value']} / {b['value']}"}))
                    decided.add(rid)

        if chk.get("lte_field") and nums:
            other = field_value(fields, chk["lte_field"])
            on = parse_number(other)
            if on is not None and nums[0][0] > on and limit_rule in app:
                out.append(finding(limit_rule, "limit", [_occ(nums[0][1])],
                                   reason=f"{fid} ({nums[0][0]:g}) supérieur à {chk['lte_field']} ({on:g}) : seuil impossible à atteindre."))
                decided.add(limit_rule)
    return out, decided


def grid_check(rp, fields, app):
    """LEG-004: announced total vs sum of sub-criteria; financial vs technical split."""
    out = []
    if "LEG-004" not in app:
        return out
    total = parse_number(field_value(fields, "total_points_annonce"))
    subs = [(parse_number(o["value"]), o) for o in _values(fields.get("sous_criteres_points", []))]
    subs = [(n, o) for n, o in subs if n is not None]
    if total is None or not subs:
        return out
    # sub-criteria of the announced block: those quoted in the same article, excluding the financial offer
    tech = [(n, o) for n, o in subs if not ("financ" in strip_accents(o.get("quote") or ""))]
    s = sum(n for n, _ in tech)
    if tech and abs(s - total) > 0.01 and s != 100:
        out.append(finding("LEG-004", "limit", [_occ(o) for _, o in tech] + [_occ(_values(fields['total_points_annonce'])[0])],
                           reason=f"Total annoncé {total:g}, somme des sous-critères {s:g}.",
                           placeholders={"announced": f"{total:g}", "computed": f"{s:g}"}))
    return out


def computed_rules(rp, facts, fields, sections, app):
    out = []
    # LEG-022 procedure vs amount
    if "LEG-022" in app and facts.get("procedure") == "consultation" and facts.get("above_threshold"):
        occ = [_occ(o) for o in fields.get("mode_passation", [])[:1]] + [_occ(o) for o in fields.get("montant_estime_dzd", [])[:1]]
        out.append(finding("LEG-022", "not_respected", occ, reason="Consultation au-dessus du seuil.",
                           placeholders={"amount": f"{facts.get('amount_ttc_dzd'):,.0f}".replace(",", " "),
                                         "threshold": f"{facts.get('threshold_dzd'):,.0f}".replace(",", " ")}))
    # LEG-006 revision forbidden (rule `when` already encodes the condition)
    if "LEG-006" in app:
        occ = [_occ(o) for o in fields.get("nature_prix", [])[:1]]
        out.append(finding("LEG-006", "not_respected", occ, reason="Prix révisable alors que la révision est exclue."))
    # REQ-007 numbering
    if "REQ-007" in app:
        for iss in article_numbering_issues(sections):
            out.append(finding("REQ-007", "not_respected", [{"quote": iss["quote"], "article": iss["article"], "page": iss["page"]}],
                               reason=f"Article {iss['article']} numéroté deux fois.", placeholders={"n": iss["article"]}))
    return out


def missing_sections(rp, facts, mapping, fired_rule_ids, app):
    """REQ-012: required sections (for these facts) that were not found and that no other finding already covers."""
    if "REQ-012" not in app:
        return []
    found = {m["section_id"] for m in mapping if m["section_id"]}
    missing = []
    for s in rp.sections:
        if s["id"] in found or s["part"] == "D" and s["id"] == "D.formulaires":
            continue
        if rp.section_required(s, facts) is not True:
            continue
        if set(s.get("rules", []) or []) & set(fired_rule_ids):
            continue  # already reported by its own rule
        missing.append(s)
    if not missing:
        return []
    names = ", ".join(s["title"] for s in missing)
    return [finding("REQ-012", "missing", [], reason=f"{len(missing)} section(s) attendue(s) non trouvée(s).",
                    placeholders={"missing_sections": names, "section_ids": [s["id"] for s in missing]}, needs_confirmation=True)]


# a missing parent makes these children redundant (only when the child is itself "missing")
SUBSUMES = {"LEG-007": ["LEG-008"], "IT-001": ["IT-002"], "SEC-001": ["SEC-002", "SEC-003", "SEC-004", "STD-010"],
            "DAT-001": ["DAT-003"], "LEG-017": [], "IT-005": ["DAT-005"]}


def drop_subsumed(findings):
    missing_parents = {f["rule_id"] for f in findings if f["status"] in ("missing", "blank") and f["rule_id"] in SUBSUMES}
    drop = {c for p in missing_parents for c in SUBSUMES[p]}
    return [f for f in findings if not (f["rule_id"] in drop and f["status"] == "missing")]
