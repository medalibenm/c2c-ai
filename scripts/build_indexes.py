"""Build the shared indexes (reference library, legal texts, clauses) and load the demo tenant.

Usage: python scripts/build_indexes.py [--no-demo]
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ouvrage import config, rag  # noqa: E402
from ouvrage.rulepack import load_rulepack  # noqa: E402

DEMO = [  # (file, doc_type, title, version, date, status)
    ("politique_achats_v1_2019.txt", "policy", "Politique d'achats informatiques", "1", "2019-03-01", "superseded"),
    ("politique_achats_v2.txt", "policy", "Politique d'achats informatiques", "2", "2026-01-15", "current"),
    ("cdc_2025_erp_scolarite.txt", "cdc", "CDC 2025 – logiciel de scolarité", "1", "2025-04-10", "current"),
    ("cdc_2024_postes.txt", "cdc", "CDC 2024 – 40 postes de travail", "1", "2024-05-20", "current"),
]


def main():
    rp = load_rulepack()
    print("reference chunks:", rag.build_reference_index())
    print("legal chunks:", rag.build_legal_index(rp))
    print("clause chunks:", rag.build_clauses_index(rp))
    if "--no-demo" not in sys.argv:
        d = config.COMPANIES_DIR / "demo-univ" / "docs"
        idx = rag.get_index("tenant:demo-univ")
        idx.delete(lambda c: True)
        for fn, dt, title, ver, dd, st in DEMO:
            r = rag.ingest_company_doc("demo-univ", fn, (d / fn).read_bytes(), doc_type=dt, title=title, version=ver, doc_date=dd, status=st)
            print("tenant demo-univ:", fn, r["chunks"], "chunks", st)


if __name__ == "__main__":
    main()
