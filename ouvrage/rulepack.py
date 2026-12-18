"""Load the YAML rule pack, evaluate `when` safely, derive facts, select rules."""
import ast
import re
from functools import lru_cache
from pathlib import Path

import yaml

from . import config

WEIGHTS = {"BLOQUANT": 25, "MAJEUR": 10, "MINEUR": 3, "SUGGESTION": 0}
SEV_ORDER = ["SUGGESTION", "MINEUR", "MAJEUR", "BLOQUANT"]

_ALLOWED = (ast.Expression, ast.BoolOp, ast.And, ast.Or, ast.UnaryOp, ast.Not, ast.USub,
            ast.Compare, ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE,
            ast.In, ast.NotIn, ast.Is, ast.IsNot, ast.Name, ast.Load, ast.Constant,
            ast.List, ast.Tuple, ast.Set, ast.Call, ast.IfExp, ast.BinOp,
            ast.Add, ast.Sub, ast.Mult, ast.Div, ast.GeneratorExp, ast.comprehension,
            ast.Store)
_FUNCS = {"len": len, "any": any, "all": all, "set": set}


class Unknown(Exception):
    """A fact needed by the expression is null → rule is 'to confirm'."""


def safe_eval(expr, facts, extra_funcs=None):
    if expr is True or expr in ("true", "True"):
        return True
    if expr is False or expr in ("false", "False"):
        return False
    tree = ast.parse(" ".join(str(expr).split()), mode="eval")
    funcs = dict(_FUNCS, **(extra_funcs or {}))
    for node in ast.walk(tree):
        if not isinstance(node, _ALLOWED):
            raise ValueError(f"forbidden syntax in rule: {type(node).__name__}")
        if isinstance(node, ast.Call) and not (isinstance(node.func, ast.Name) and node.func.id in funcs):
            raise ValueError("only whitelisted calls allowed")
    names = expr_names(expr)
    env = dict(funcs)
    env.update(facts)
    for n in names:
        if n not in env:
            raise Unknown(f"unknown fact {n}")
    try:
        return bool(eval(compile(tree, "<rule>", "eval"), {"__builtins__": {}, **env}))  # AST whitelisted above
    except TypeError as e:  # None > 3, 'x' in None …
        raise Unknown(str(e))


def expr_names(expr):
    if expr in (True, False, "true", "false", None):
        return set()
    try:
        tree = ast.parse(" ".join(str(expr).split()), mode="eval")
    except SyntaxError:
        return set()
    bound = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
    return {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)} - bound


class RulePack:
    def __init__(self, directory: Path):
        d = Path(directory)
        self.dir = d
        self.schema = yaml.safe_load((d / "01_context_schema.yaml").read_text(encoding="utf-8"))
        rules_doc = yaml.safe_load((d / "02_rules.yaml").read_text(encoding="utf-8"))
        self.rules = rules_doc["rules"]
        self.clauses = {c["id"]: c for c in yaml.safe_load((d / "03_clause_library.yaml").read_text(encoding="utf-8"))["clauses"]}
        self.questions = yaml.safe_load((d / "04_questions.yaml").read_text(encoding="utf-8")).get("questions", [])
        self.corpus = yaml.safe_load((d / "05_corpus_findings.yaml").read_text(encoding="utf-8"))
        self.structure = yaml.safe_load((d / "06_cps_structure.yaml").read_text(encoding="utf-8"))["document"]
        self.sources = yaml.safe_load((d / "07_sources.yaml").read_text(encoding="utf-8"))
        self.fields = yaml.safe_load((d / "08_fields.yaml").read_text(encoding="utf-8"))["fields"]
        self.legal = {a["id"]: a for a in yaml.safe_load((d / "09_legal_texts.yaml").read_text(encoding="utf-8"))["articles"]}
        self.rule_by_id = {r["id"]: r for r in self.rules}
        self.field_by_id = {f["id"]: f for f in self.fields}
        self.sections = []
        for part in self.structure:
            for s in part["sections"]:
                self.sections.append({**s, "part": part["part"], "part_title": part["title"]})
        self.section_by_id = {s["id"]: s for s in self.sections}
        # rule → fields (join)
        self.fields_by_rule = {}
        for f in self.fields:
            for rid in f.get("rules", []):
                self.fields_by_rule.setdefault(rid, []).append(f["id"])
        # rule → sections
        self.sections_by_rule = {}
        for s in self.sections:
            for rid in s.get("rules", []) or []:
                self.sections_by_rule.setdefault(rid, []).append(s["id"])
        self.findings_by_rule = {}
        for fnd in self.corpus.get("findings", []):
            for rid in fnd["rule"]:
                self.findings_by_rule.setdefault(rid, []).append(fnd)
        self._validate()

    def _validate(self):
        for f in self.fields:
            for rid in f.get("rules", []):
                assert rid in self.rule_by_id, f"field {f['id']} links unknown rule {rid}"
            assert f.get("section") in self.section_by_id, f"field {f['id']} has unknown section {f.get('section')}"
        for r in self.rules:
            for ref in r.get("legal_refs", []) or []:
                assert ref in self.legal, f"rule {r['id']} links unknown legal text {ref}"

    # ---------------- facts ----------------
    def derive(self, facts):
        f = {k: facts.get(k) for k in self.schema["facts"]}
        f.update({k: v for k, v in facts.items() if k not in f})
        if f.get("it_categories") is None:
            f["it_categories"] = []
        if f.get("integrations") is None:
            f["integrations"] = []
        f["threshold_dzd"] = config.THRESHOLD_FOURNITURES if f.get("nature") == "fournitures" else config.THRESHOLD_SERVICES
        for key, expr in self.schema["derived"].items():
            if key == "threshold_dzd":
                continue
            try:
                f[key] = safe_eval(expr, f)
            except Unknown:
                f[key] = None
        return f

    def effective_severity(self, rule, facts):
        sev = rule["severity"]
        if facts.get("subject_to_23_12") is False and rule.get("severity_if_not_23_12"):
            sev = rule["severity_if_not_23_12"]
        return sev

    def applicable_rules(self, facts, extra_rules=()):
        applies, to_confirm = [], []
        for r in list(self.rules) + list(extra_rules):
            try:
                ok = safe_eval(r.get("when", "true"), facts)
            except Unknown:
                to_confirm.append(r["id"])
                continue
            if ok:
                applies.append({**r, "effective_severity": self.effective_severity(r, facts)})
            elif any(facts.get(n) is None for n in expr_names(r.get("when", "true")) if n not in _FUNCS):
                # False only because a fact is unknown → never skipped silently
                to_confirm.append(r["id"])
        return applies, to_confirm

    def section_required(self, section, facts):
        req = section.get("required", "optional")
        if req == "always":
            return True
        if req == "optional" or req is None:
            return False
        if isinstance(req, str) and req.startswith("if:"):
            try:
                return safe_eval(req[3:].strip(), facts)
            except Unknown:
                return None
        return False

    def clause_ids_in_fix(self, fix):
        if not fix:
            return []
        return [c for c in re.split(r"[\s/,;]+", str(fix)) if c in self.clauses] or \
               [c for c in self.clauses if re.search(r"\b" + re.escape(c) + r"\b", str(fix))]


@lru_cache(maxsize=1)
def load_rulepack():
    return RulePack(config.RULEPACK_DIR)
