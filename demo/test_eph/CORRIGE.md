# Corrigé – CDC de test « EPH de Oued Sebt » (fictif)

Two versions of the same fictional tender (hospital information system plus network equipment, 18 MDA TTC, open national tender):

- `cdc_eph_defauts.docx` contains planted defects (listed below).
- `cdc_eph_propre.docx` is the corrected version and should come out CONFORME.
- `facts.yaml` holds the context answers for the form. For the clean version, set `hosting: national_data_center`.

Offline results (no LLM key): défauts **0/100, NON CONFORME, 28 findings**; propre **97/100, CONFORME**. The one remaining finding, REQ-012, is a correct note that some optional standard sections are missing.

✓ = found by code (offline too). LLM = needs the LLM judge (shows up as "à revoir" offline).

| # | Où | Défaut planté | Règle attendue | Offline |
|---|----|---------------|----------------|---------|
| 1 | Visas | Décret 12-23 (abrogé) cité | LEG-024 | ✓ |
| 2 | Art. 3 | CA moyen ≥ 500 MDA pour un marché de 18 MDA | REQ-008 | LLM |
| 3 | Art. 5 | Grille annoncée sur 50, sous-critères = 55 | LEG-004 | ✓ |
| 4 | Art. 5 | « Nombre de références » noté (capacité ≠ critère d'attribution) | LEG-003 | LLM |
| 5 | Art. 5 | Certification ISO 27001 notée | STD-003 | LLM |
| 6 | Art. 6 | Négociation dans un appel d'offres | LEG-023 | ✓ |
| 7 | Art. 1 vs 7 | « Oued Sebt » vs « Ain Sebt » | LEG-025 | ✓ |
| 8 | Art. 9 | Délai d'exécution laissé en blanc | LEG-009, REQ-004 | ✓ |
| 9 | Art. 10 | Avance forfaitaire 18 % (> 15 %) | LEG-011 | ✓ |
| 10 | Art. 11 | Paiement à 60 jours (> 30) | LEG-010 | ✓ |
| 11 | Art. 12 | Caution de bonne exécution 15 % (hors 5–10 %) | LEG-016 | ✓ |
| 12 | Art. 13 | Plafond des pénalités 20 %, pas de formule | LEG-008, LEG-007 | ✓ |
| 13 | Art. 14 | Sous-traitance jusqu'à 60 % (> 40 %), non encadrée | LEG-017 (+ DAT-001 LLM) | ✓ |
| 14 | Art. 15 | Données de santé hébergées dans un cloud international | DAT-002, DAT-004 | LLM / faits |
| 15 | Art. 16 vs 2e Art. 18 | Garantie équipements 12 mois vs 24 mois | REQ-006 | ✓ |
| 16 | Art. 18 | Numéro d'article en double | REQ-007 | ✓ |
| 17 | Art. 19 | « moderne, intuitif et performant » | REQ-001 | ✓ |
| 18 | Art. 19 | « Toute fonctionnalité supplémentaire … sera développée » | IT-016 | LLM |
| 19 | Art. 19–20 | Exigences non atomiques, sans ID, priorité ni critère d'acceptation | REQ-009, REQ-010, REQ-011 | LLM |
| 20 | Art. 21 | Marques imposées (Cisco, Fortinet, Ubiquiti) sans « ou équivalent » | LEG-001 | ✓ |
| 21 | Art. 21 | Autorisation constructeur exigée pour chaque marque | IT-017 | LLM |
| 22 | Art. 22 | ISO 27001 exigée sans « ou équivalent » | STD-001 | ✓ |
| 23 | Art. 23 | « doit être sécurisé » (non vérifiable) | SEC-002 | LLM |
| 24 | Art. 24 | Formation non spécifiée | IT-011 | LLM |
| 25 | — | Clauses absentes : confidentialité, litiges/droit applicable, propriété intellectuelle, recette, reprise des données, notification de violation, restitution des données, livrables, recours, contrôle des coûts | LEG-015, LEG-014, IT-001, IT-007, IT-014, DAT-003, DAT-005, IT-012, LEG-021, LEG-027 | ✓ |
| 26 | — | Clauses absentes : réversibilité, SLA, notification d'incident | IT-005, IT-006, SEC-003 | LLM |

With the LLM on, expect most of the "LLM" rows as well. A planted defect that doesn't show up in LLM mode is a miss worth noting for the eval.
