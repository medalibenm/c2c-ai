"""Offline tests (no API key needed): python -m pytest -q"""
import pytest

from ouvrage import config, llm, rag
from ouvrage.rulepack import Unknown, load_rulepack, safe_eval

DEMO = config.ROOT / "demo" / "cdc_demo_faulty.txt"
FACTS = {"buyer_type": "epst_universite", "funding": "budget_national", "nature": "mixte",
         "it_categories": ["hardware", "saas", "training"], "amount_ttc_dzd": 9_500_000, "procedure": "consultation",
         "price_type": "revisable", "personal_data": "ordinary", "provider_processes_data": True,
         "hosting": "provider_abroad", "connected_to_network": True, "training_needed": True}


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "LLM_PROVIDER", "offline")
    monkeypatch.setattr(config, "EMBEDDINGS_PROVIDER", "local")
    rag._indexes.clear()
    yield
    rag._indexes.clear()


def test_rulepack_integrity():
    rp = load_rulepack()
    assert len(rp.rules) == 75
    assert {"REQ-009", "REQ-010", "REQ-011", "REQ-012"} <= set(rp.rule_by_id)
    assert all(ref in rp.legal for r in rp.rules for ref in r.get("legal_refs", []) or [])
    assert all(s.get("aliases") for s in rp.sections)


def test_safe_eval():
    assert safe_eval("any(c in it_categories for c in ['saas'])", {"it_categories": ["saas"]})
    with pytest.raises(ValueError):
        safe_eval("__import__('os')", {})
    with pytest.raises(Unknown):
        safe_eval("amount > 3", {"amount": None})


def test_null_fact_is_to_confirm_not_skipped():
    rp = load_rulepack()
    f = rp.derive({"buyer_type": "epa", "it_categories": ["hardware"]})
    _, to_confirm = rp.applicable_rules(f)
    assert "LEG-018" in to_confirm  # foreign_bidders_allowed unknown


def test_severity_downgrade_not_23_12():
    rp = load_rulepack()
    f = rp.derive({"buyer_type": "banque_algerie", "it_categories": ["hardware"]})
    assert rp.effective_severity(rp.rule_by_id["LEG-001"], f) == "MAJEUR"


def _audit(tenant=None):
    from ouvrage import pipeline
    s = pipeline.analyze(DEMO.name, DEMO.read_bytes())
    return pipeline.audit(s["doc_id"], FACTS, tenant=tenant)


def test_demo_audit_offline_catches_planted_defects():
    r = _audit()
    fired = {f["rule_id"] for f in r["findings"]}
    expected = {"LEG-001", "LEG-004", "LEG-005", "LEG-007", "LEG-009", "LEG-010", "LEG-011", "LEG-022",
                "LEG-024", "LEG-025", "REQ-001", "REQ-004", "REQ-006", "REQ-007", "STD-001"}
    assert expected <= fired, expected - fired
    assert r["verdict"] == "NON CONFORME"
    f = next(x for x in r["findings"] if x["rule_id"] == "LEG-011")
    assert "20" in f["message"] and f["legal"] and f["fix"]["clause"]["id"] == "PAIEMENT"
    assert all(x["occurrences"] or x["status"] == "missing" for x in r["findings"])  # no quote, no finding (except "absent")


def test_company_rules_and_conflict():
    r = _audit("demo-univ")
    fired = {f["rule_id"] for f in r["findings"]}
    assert {"CMP-001", "CMP-002"} <= fired
    assert any(c["rule"] == "CMP-004" for c in r["company_rule_conflicts"])  # looser than the law: refused


def test_tenant_isolation_and_superseded():
    rag.ingest_company_doc("alpha", "p.txt", "Article 7 : Avances\nL'avance est plafonnée à 10 %.".encode(), status="current")
    rag.ingest_company_doc("alpha", "old.txt", "Article 7 : Avances\nL'avance peut atteindre 15 %.".encode(), title="old", status="superseded")
    rag.ingest_company_doc("beta", "b.txt", "Article 1 : Secret\nDonnée confidentielle de beta sur les avances.".encode())
    hits = rag.search_company("alpha", "avance", k=10)
    assert hits and all(h["company"] == "alpha" and h["status"] == "current" for h in hits)
    assert not any("15 %" in h["text"] for h in hits)
    with pytest.raises(ValueError):
        rag.search_company("../beta", "x")


def test_llm_judge_quote_must_exist(monkeypatch):
    """With an LLM, a not_respected verdict whose quote is not in the document is downgraded to 'unverified'."""
    from ouvrage import judge
    monkeypatch.setattr(llm, "is_offline", lambda: False)

    def fake(system, user, schema, tier="extract", max_tokens=0):
        return {"results": [{"rule_id": "LEG-003", "verdict": "not_respected", "quote": "Chiffre d'affaires du soumissionnaire : 15 points",
                             "article": "5", "match": "Chiffre d'affaires", "reason": "capacité notée"},
                            {"rule_id": "STD-003", "verdict": "not_respected", "quote": "phrase inventée absente du document",
                             "article": None, "match": None, "reason": "?"}]}
    monkeypatch.setattr(llm, "json_call", fake)
    rp = load_rulepack()
    from ouvrage.ingest import load_path
    from ouvrage.mapping import map_sections
    from ouvrage.sections import split_sections
    doc = load_path(DEMO)
    secs = split_sections(doc)
    rules = [rp.rule_by_id["LEG-003"], rp.rule_by_id["STD-003"]]
    out, review = judge.run_judge(rp, rules, rp.derive(FACTS), {}, secs, map_sections(secs, rp, use_llm=False), doc.text, doc.text)
    st = {f["rule_id"]: f["status"] for f in out}
    assert st == {"LEG-003": "not_respected", "STD-003": "unverified"}


def test_legal_lookup_and_ask_offline():
    rp = load_rulepack()
    rag.build_legal_index(rp)
    out = rag.ask("plafond de la sous-traitance", scope="legal")
    assert out["passages"][0]["id"] == "LOI-23-12-ART-82"
