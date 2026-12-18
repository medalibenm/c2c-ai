# Ouvrage – IT rule pack (Algerian public procurement) – v0.1

*18 December 2026. Drafting and audit aid, not legal advice. Have a procurement lawyer check the items marked `to_verify` and `legal_review` before the product calls anything "conforme".*

## 1. What's in the folder

| File | What it is | Who uses it |
|---|---|---|
| `01_context_schema.yaml` | The **dossier profile**: about 20 facts (buyer type, amount, IT categories, personal data, hosting…) plus derived facts | Engine, guide mode, audit mode |
| `02_rules.yaml` | **71 rules**. Each has its conditions (`when`), what to detect, severity, legal basis, evidence level, user message, fix and a real example | Audit engine + LLM prompt |
| `03_clause_library.yaml` | **30 model clauses in French** (each with a `provenance` field: 18 rest on Algerian law or Algerian CDC practice, 3 on the French CCAG-TIC where Algeria has no equivalent, 9 on generic IT practice) (penalties, SLA, IP, reversibility, personal data, security, evaluation grid…) | Guide mode (generation) and Fix mode (rewrites) |
| `04_questions.yaml` | **23 plain-language questions** that fill the facts, plus "probes" that turn vague words into measurable requirements | Guide mode |
| `05_corpus_findings.yaml` | **13 real Algerian IT tender documents** (9 full CDCs, 4 notices, 2020–2026) and **72 real defects**, each mapped to the rule that should catch it | Eval set, few-shot examples, pitch material |
| `06_cps_structure.yaml` | Standard skeleton of an IT CDC (Instructions / CPS / CPT / BPU-DQE), with each section conditional on the facts | Generation template, structural audit |
| `07_sources.yaml` | Every source, its URL and verification status, plus open questions | Citations in the UI, legal review |
| `engine_example.py` | About 100 lines of Python showing how the files plug together (safe evaluator, rule selection, severity, score) | CTO |

## 2. The core idea: a rule is "condition → check → severity → source"

A CDC is never judged against a flat checklist. Each rule first asks **"does this apply to this dossier?"** using the facts. Only then does it ask **"is it in the document?"**

```yaml
- id: IT-001
  title: Propriété intellectuelle des développements spécifiques non réglée
  when: "'custom_dev' in it_categories or 'integration' in it_categories"
  severity: MAJEUR
  basis: "CCAG-TIC France (reference) ; Ordonnance 03-05"
  evidence: foreign_reference
```

A laptop purchase never gets flagged for a missing source-code clause. A custom application always does.

## 3. Severity: how hard a rule penalises

| Level | Meaning | When we use it | Score weight |
|---|---|---|---|
| **BLOQUANT** | Breaks or omits a legal requirement | Only when an Algerian text (law 23-12, decree 15-247, law 18-07) requires it **in this situation** | −25, and the verdict becomes "non conforme" |
| **MAJEUR** | Legal, but a real risk for this need | Best practice that the facts make important (SLA on a SaaS, IP on custom code, testable requirements) | −10 |
| **MINEUR** | Quality or clarity issue | Numbering, missing appeal mention, training not detailed | −3 |
| **SUGGESTION** | Improvement | Optional standards, accessibility, ISO as proof | 0 (never lowers the score) |

Two adjustments:
- **The buyer isn't subject to law 23-12** (a public economic company, the Bank of Algeria, a private firm, or a donor-funded project): legal rules drop to `severity_if_not_23_12`, because they become best practice.
- **Evidence level** is shown next to every finding: `verified_primary` (we read the article), `verified_secondary` (a law firm, course or OECD source), `inferred` (our reasoning), `foreign_reference` (French CCAG-TIC). The UI should never present an `inferred` rule as "the law says".

## 4. Your question: when do you penalise a CDC for not having a certain ISO?

**Short answer: almost never for the ISO itself.** No Algerian text we found requires a CDC to cite an ISO standard. We check the **need** behind it, and an ISO is only one way to prove it.

Decision logic, applied to every standard or certification:

1. **Does a law or regulation require the underlying need in this situation?**
   Example: the provider will host personal data → law 18-07 requires security guarantees from the processor, and decree 26-07 (2026) asks institutions to put security requirements in IT contracts.
   → If **no security requirement at all** is written: `SEC-001` / `DAT-001` fire (MAJEUR / BLOQUANT). The defect is "no security", not "no ISO 27001".
2. **Is the need covered by some other means?** (a list of security measures, an audit report, a security assurance plan)
   → If yes, the missing ISO is at most a `SUGGESTION` (`STD-010`: "you can ask for ISO 27001 **or an equivalent audit** as proof").
3. **Is the ISO demanded in a way that restricts competition?** This is the case where the product **does** penalise, in the other direction:
   - demanded **without "ou équivalent"** → `STD-001` MAJEUR (law 23-12 art. 16: specs must not be oriented toward a product or operator; the OECD recommends "ou équivalent")
   - **disproportionate** (ISO 27001 for buying 15 laptops, Tier III for a small website) → `STD-002` MAJEUR
   - a company certification **scored as an award criterion** → `STD-003` MAJEUR (decree 15-247 art. 78: bidder capacities aren't award criteria)
4. **A product or interoperability standard** (RFID ISO 15693, electrical safety IEC 62368-1) is the right way to avoid naming a brand. Citing one is a **good point** (`STD-014`), and suggesting one is a `SUGGESTION` (`STD-012`).

| Situation | Missing ISO 27001 → | Demanding ISO 27001 → |
|---|---|---|
| Buying 15 laptops | nothing | STD-002 disproportionate (MAJEUR) |
| SaaS with student data, security measures listed | SUGGESTION (proof option) | OK if "ou équivalent", else STD-001 |
| SaaS with student data, **no security clause** | SEC-001 + DAT-001 fire (no security). ISO is one possible fix | – |
| Ministry hosting confidential data at a provider | SUGGESTION + SEC rules | OK, proportionate, with "ou équivalent" |

The same logic applies to ISO 9001, ITIL/20000, ISO 25010 and ISO/IEC/IEEE 29148: they guide our checks and suggestions, but they're never legal requirements.

## 5. How to plug it into the AI system

**Audit mode (upload a CDC)**
1. Extract text and split it into sections. Map the sections to `06_cps_structure.yaml` (an LLM classifier plus headings).
2. The LLM proposes the **facts** (01) from the document. Show them to the user to confirm ("Services, 9 M DA, SaaS, student data, hosted abroad: correct?"). A fact that stays null makes a rule "to confirm", so it isn't silently skipped.
3. `applicable_rules(facts)` keeps the rules whose `when` is true.
4. Detection per rule type:
   - `structural`: is the required section present and complete? (LLM with the rule's `hints`)
   - `regex`: run `patterns`. A hit is a **candidate**, and the LLM confirms it in context (for example, a brand followed by "ou équivalent" plus characteristics isn't a defect).
   - `computed`: code checks (score sums, thresholds, quantities between BPU, DQE and specs)
   - `llm`: send the section, the rule `hints`, the `message` template and 1–2 `example` findings from 05 as few-shot.
5. Output per finding: rule id, severity, quoted excerpt, message, source plus evidence level, and the proposed fix (clause from 03 adapted to the facts).
6. Score: 100 − Σ weights. Any BLOQUANT makes the verdict "non conforme".

**Guide mode (describe the need)**
1. Q00 free text. The LLM pre-fills facts, then asks the remaining questions in 04 (skip those whose `ask_if` is false).
2. Run the `probes` on vague words ("performant", "sécurisé", "sur mesure", brand names).
3. Build the document from `06_cps_structure.yaml`, keeping the sections whose `required` is true, and fill them with the 03 clauses.
4. **Run the audit on your own output** before showing it. It's a good demo moment: "0 bloquant".

**Recommended storage**: keep the YAML in git as the source of truth and load it into a table for the UI. Put `rules[].message`, `hints` and `examples` into the LLM system prompt per family, rather than all 71 at once.

## 6. What's verified and what isn't

**Verified in the official text (law 23-12, decree 15-247):** non-oriented specs (art. 16 / art. 27), criteria and weights in the CDC (art. 53 / art. 78), mandatory contract mentions (decree art. 95: penalties, delay, payment, reception, termination, disputes, confidentiality, price revision), price rules (art. 74–75), subcontracting 40% / 30% (art. 82), national preference 25% (art. 62 / art. 83), reserved share 20% for SMEs and start-ups (art. 58), no negotiation in a tender (art. 54), decree 15-247 still applies until the new decrees (art. 112).

**From secondary sources (read the JO before quoting on stage):** penalty cap 10%, performance bond 5–10%, advance ≤15%, payment within 30 days (art. 122), law 25-11 articles on data (breach notification within 5 days, transfers), ARPCE cloud localisation decision, decree 26-07 details.

**Not found / open:**
- **No Algerian CCAG for services or IT** was found (only the 1964 works CCAG). So every IT clause (IP, SLA, reversibility, acceptance testing) is best practice, capped at MAJEUR. If a services or IT CCAG exists, those rules can go up to BLOQUANT.
- **Thresholds** (12 M DA supplies / 6 M DA services) come from decree 15-247. We didn't confirm that no later text changed them, so keep them configurable.
- New 2026 texts to watch: the e-procurement portal order (Feb 2026), the exclusion text (Dec 2026), and the HCN agencies (ANDSISN reference architecture, ANDCD data centres).

## 7. Next steps to make it stronger

1. Run `05_corpus_findings.yaml` as an eval: the audit must catch each of the 72 findings. Track recall per rule.
2. Collect 10–20 more IT CDCs (BOMOP, the CEO's network) and add findings. Recalibrate severities where commissions actually reject documents.
3. Get a procurement officer or lawyer to confirm the `to_verify` items in 07 (about one hour of work).
4. Copy this structure for the Achat light pack. Most LEG, REQ and STD rules carry over unchanged, and only the IT family is specific.

## 8. v0.2 (18 December 2026): files added for the audit engine

- `08_fields.yaml`: field catalogue for extraction and the field → rule join, with code checks (limits, required, contradictions).
- `09_legal_texts.yaml`: one entry per cited article. Rules link to it with `legal_refs`, so a finding shows the article by lookup. The official `text` still has to be pasted by the legal reviewer.
- `06_cps_structure.yaml`: section ids, `aliases`, `key_terms` and `reference_topics` for section matching, plus three CPT sections.
- `02_rules.yaml`: REQ-009 to REQ-012 (requirements-engineering method rules; MINEUR or MAJEUR, evidence `inferred`).
- `07_sources.yaml`: requirements-writing references (ctrlf5 SRS guide as `vendor_guide`, internal ISO 29148 summary).
