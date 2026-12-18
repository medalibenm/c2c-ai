Hand-labelled fields for the extraction check (SOP 3 step 5). One file per document: `<doc-id>.yaml`,
`field_id: expected value` (use `null` when the CDC does not contain it). Aim for 25 fields per CDC.

Example `DOC-ENP-2022.yaml`:

    penalites_plafond_pct: 10
    caution_bonne_execution_pct: 5
    delai_paiement_jours: 30
    garantie_mois: null      # left blank in the CDC
