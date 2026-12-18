# Ouvrage – CDC audit engine

Ouvrage audits a *cahier des charges* (CDC) for Algerian public IT procurement and returns a scored report. Each finding comes with the quoted passage, its severity, the legal basis and evidence level, the exact article (looked up, not searched) and a proposed fix clause. Company documents and requirements-writing guides are brought in by RAG.

> The law is checked by rules, and your company's know-how is brought in by RAG.

This is a drafting and audit aid, not legal advice. Items marked `to_verify` or `legal_review` in the rule pack need a procurement lawyer's check before the product calls a document "conforme".

## Quick start

```bash
pip install -r requirements-dev.txt
cp .env.example .env            # optional: add an LLM key (Claude or an OpenAI-compatible endpoint such as DeepSeek)
python scripts/build_indexes.py # reference library, legal texts, clauses, demo tenant "demo-univ"
uvicorn ouvrage.api:app --reload --port 8000
# open http://localhost:8000 and click "Utiliser le CDC de démo"
python -m pytest -q             # offline tests, no key needed
```

With no key set, the engine runs in **offline heuristic mode**. Code checks, regex candidates and heuristic extraction still work, so the demo runs end to end. Meaning-based rules are then listed under "à vérifier" instead of being judged. Set a key to get the full pipeline.

## Pipeline (SOP 1)

| Step | Module | What happens |
|---|---|---|
| 1. Upload | `ingest.py` | PDF (pdfplumber), DOCX, TXT. Text with page numbers. Fewer than 200 characters per page is flagged as a scan (low confidence, OCR needed). |
| 2. Sections and mapping | `sections.py`, `mapping.py` | Split on headings (Article N, Chapitre, numbered, UPPERCASE). Match to `06_cps_structure.yaml` by **aliases** (rapidfuzz), then **key terms** in the body, then an **LLM classifier**. AI-matched and unmatched headings come back as the alias backlog (SOP 2.2). |
| 3. Facts | `facts.py` | The light LLM proposes the ~20 dossier facts with evidence quotes, and the user confirms them on the demo page. Derived facts are computed in code. |
| 4. Rule selection | `rulepack.py` | Safe evaluator (AST whitelist, no `eval` of arbitrary code). A rule that is false only because a fact is null goes to **"à confirmer"**, never skipped silently. Severity drops to `severity_if_not_23_12` when the buyer is not subject to law 23-12. |
| 5. Field extraction | `extract.py` | The light LLM gets only the fields that the selected rules need (`08_fields.yaml`). It returns every occurrence as `{value, quote, article, page, lot}`, `[]` when absent, and `value: null` for a blank. Each quote is checked against the text. |
| 6. Join and code checks | `checks.py` | Missing, blank (also REQ-004), numeric limits (avance ≤ 15 %, paiement ≤ 30 j, caution 5–10 %, pénalités 10 %, sous-traitance ≤ 40 %), contradictions per lot (two values for one field), visas (23-12 / 15-247, repealed texts), grid sums (LEG-004), procedure vs amount (LEG-022), numbering (REQ-007), missing spec sections (REQ-012). |
| 7. LLM judgement | `judge.py` | The remaining field + rule pairs get `respected / not_respected / missing / not_applicable`, one call per rule family (chunks of 8), with the rule hints and corpus examples as few-shot. **No exact quote, no finding**: a quote that is not found in the document becomes "à vérifier" and does not count. |
| 8. Whole-text pass | `textpass.py` | Regex candidates for brands, norms without "ou équivalent", vague words, blanks, open scope, negotiation and manufacturer authorisation. The LLM confirms or dismisses each one in context. Blanks in bidder forms are ignored. |
| 9. Report | `report.py` | One finding per rule (occurrences grouped). Severity, basis, evidence level, legal articles from `09_legal_texts.yaml`, fix clause from `03_clause_library.yaml` (picked by embeddings when a rule lists several), the company's own past clause for the same section, the company policy passage for CMP rules, and a reference-library explanation for REQ rules. Score = 100 − Σ weights (25/10/3/0), once per rule, and any BLOQUANT gives NON CONFORME. "Missing" findings carry `needs_confirmation`, and the page lets the operator dismiss them, which re-scores the report. |

## Rule pack (`rulepack/`, v0.2)

The YAML is the single source of truth. v0.2 adds:

- `08_fields.yaml`: 48 extractable fields with French extractor descriptions, aliases, section, `rules[]` (the join) and `check` (`required`, `required_if`, `max`, `min`, `equals`, `single_value`, `must_include_any`, `forbidden_any`, `lte_field`).
- `06_cps_structure.yaml`: section `id`, `aliases`, `key_terms` and `reference_topics`, plus three new CPT sections (stakeholders, assumptions and constraints, acceptance criteria).
- `02_rules.yaml`: **REQ-009** (requirement not atomic), **REQ-010** (no acceptance criterion), **REQ-011** (no ID or priority) and **REQ-012** (expected section missing). These are method rules, MINEUR or MAJEUR, with evidence `inferred`. Every rule that cites a text now has `legal_refs`.
- `09_legal_texts.yaml`: 43 entries (law 23-12, decree 15-247, law 18-07, ARPT, DP 26-07, plus references). **The `text` field is empty on purpose.** The official text was not reachable from the build environment, so each entry carries the confirmed short `quote` where the pack had one, plus a summary labelled "résumé non officiel". The legal reviewer should paste the official articles from the JORADP.
- `07_sources.yaml`: the ctrlf5 SRS guide (`vendor_guide`) and our own ISO 29148 summary (`guide`).

## RAG

| Index | Content | Used for |
|---|---|---|
| `tenant:<company>` | Policy, past CDCs, contracts, standards, inventory. One chunk per article, using the audit's own splitter. Tags: company, doc_type, title, date, version, status, article and standard section. | CMP rule source quotes, "your own clause" next to a fix, company Q&A. Retrieval **always** filters `status: current`, and each tenant is a separate index directory. |
| `reference` | ctrlf5 SRS guide (10 steps, CRM example kept in each chunk) and the ISO 29148 summary. Tags: topic, authority, language. | Explanations and examples next to REQ findings. Never decides a finding. Higher authority wins ties. |
| `legal` | `09_legal_texts.yaml` | Free-form questions about the law only ("Questions" tab). Findings use direct lookup. |
| `clauses` | `03_clause_library.yaml` | Choosing between fix clauses (for example PRIX-FERME or PRIX-REVISION). |

Embeddings: Voyage AI if `VOYAGE_API_KEY` is set, otherwise any OpenAI-compatible embeddings endpoint, otherwise local hashed character n-grams (no network). The store is a small file-based index (`vectorstore.py`). For production, move it to Postgres + pgvector with one schema per tenant.

**Company rules** (`companies/<tenant>/rules.yaml`, family CMP) are stricter than the law, never looser. A rule that would loosen a legal or practice limit is refused at load time and reported under `company_rule_conflicts`. The demo tenant includes one such case on purpose (CMP-004).

## LLM providers

Set through environment variables (see `.env.example`):

- `anthropic`: Claude through the official SDK with structured outputs. `claude-haiku-5-5` handles extraction, facts and mapping. `claude-opus-5-5` handles judgement, regex confirmation and Q&A (effort `medium`, server-side refusal fallback on).
- `openai_compat`: any OpenAI-compatible endpoint (DeepSeek, OpenCode, …) in JSON mode, with the schema in the prompt.
- `offline`: heuristics only.

## API

| Method | Path | |
|---|---|---|
| GET | `/api/health` | provider, model, counts |
| POST | `/api/documents` (file) | steps 1–3: sections, mapping, proposed facts |
| POST | `/api/demo` | same, on the bundled demo CDC |
| POST | `/api/documents/{id}/audit` `{facts, tenant}` | steps 4–9: report |
| GET | `/api/rules`, `/api/structure`, `/api/legal/{id}` | rule pack |
| POST/GET | `/api/tenants/{t}/documents` | add (doc_type, title, version, date, status) / list company documents |
| POST | `/api/tenants/{t}/supersede` `{doc_id or title}` | mark the old version superseded |
| GET | `/api/tenants/{t}/search?q=` | company search (current versions only) |
| GET | `/api/reference/search?q=&topic=` | reference library |
| POST | `/api/ask` `{question, scope: legal or reference or tenant}` | Q&A with citations |

## Deploy (hosted demo)

`Dockerfile` (port `$PORT`, default 8000) runs on Render (`render.yaml`), Railway, Fly.io, Cloud Run or Azure Container Apps. Set the LLM key as a secret on the host, never in the repo. The image builds the shared indexes and the demo tenant at build time.

## Eval (SOP 3)

```bash
python scripts/eval.py download        # 13 corpus documents into eval/docs/ (keep them)
python scripts/eval.py run             # confirmed facts from eval/facts/*.yaml
python scripts/eval.py run --llm-facts # end-to-end drop with LLM-proposed facts
python scripts/eval.py extraction      # against eval/labels/<doc-id>.yaml
```

A corpus finding counts as caught when the report has a finding on one of its rules. Quote overlap is reported when the corpus text has a «quoted» excerpt. Good-practice findings (STD-014, CERIST-03) must not produce a defect. Results are appended to `eval/results.md`. **The `eval/facts/*.yaml` files are drafts written from the corpus notes: confirm them against the PDFs.**

## Maintaining (SOP 2, 4, 5)

- **New rule:** add it to `02_rules.yaml` with `legal_refs`, link it from the fields (`08_fields.yaml` `rules[]`) and the section (`06` `rules`), then run the tests and the eval. `RulePack._validate()` fails on dangling links.
- **New alias:** add the normalised heading to the section's `aliases`. The alias backlog comes from `alias_backlog` in the upload response.
- **New company:** create `companies/<tenant>/rules.yaml` and upload the documents with version and status.
- **New reference:** add a file to `library/references/` and a source in `07_sources.yaml`, then extend `rag.build_reference_index()`.

## Status and limits

- Tested offline only: 9 tests pass, and the demo CDC (fictitious, with planted defects) is audited end to end. **The LLM paths (Claude and DeepSeek) have not been run against a live API yet.** The judge parsing and quote verification are covered by a test with a mocked model.
- The offline heuristic extraction is much weaker than the LLM. Use it for demos without a key, not for real audits.
- The eval has not been run yet, because the corpus sites were not reachable from the build environment.
- The thresholds (12 M / 6 M DA) and the secondary-source limits (10 %, 15 %, 30 days) are configurable or flagged in the pack. Read the Journal officiel before quoting them on stage.
