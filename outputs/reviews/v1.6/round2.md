# Round 2: the points that need a decision

Reviewers in round 1: A (Claude Opus), B (Claude Sonnet), C (Claude Haiku), H (Nemotron Ultra) and
the NIM reviewers whose reviews are in this folder (review_*.json). The owner waived human sign-off;
the assistant decides after this round. For each point, say agree or disagree with the PROPOSAL and
why, in one or two sentences. Change your mind if convinced. Rules in task.md still apply.

Facts the assistant re-checked live (Open Targets API 26.9.0, data 26.09, 2026-11-24):
- KRAS–PDAC: indirect 0.529, direct 0.406. Datasource scores europepmc 0.996, cancer_gene_census
  0.811, clinical_precedence 0.091, eva 0. With weights europepmc 0.2 / expression_atlas 0.2 / others 1,
  the harmonic sum gives 0.5292, the same as the API.
- 26.09 datatype ids (union over EGFR, KRAS, TP53, BRCA2, PTK2 diseases): affected_pathway,
  animal_model, clinical, genetic_association, genetic_literature, literature, rna_expression,
  somatic_mutation. There is no known_drug. genetic_literature holds germline sources such as
  genomics_england. No PDAC target has genetic_association > 0 or genetic_literature > 0.
- PDAC top scores: indirect KRAS 0.529, TP53 0.499 …; direct POLE 0.487 … No target is above 0.7.
- The 13 reviewed label rows match their openFDA labels; the six approval-scope nodes are ancestors of
  MONDO_0005184 with the stated names; ChEMBL 37 is the version listed for 26.09.
- `pdac_drugs_other_cancers`: with `via`, retrieve_disease_drugs keeps only the named drugs. A label
  without `via` (all approved drugs) does not compile: retrieve_drug_targets needs resolved drugs.

## Points

R1. `pdac_drugs_other_cancers` (development). 「已核准用於治療胰臟癌的藥物（如 erlotinib、olaparib）」
reads 「如」 as "for example", so it asks about every approved PDAC drug; the label and answer sheet
ask about the two named drugs only (C). The all-drugs reading cannot be executed with the current
operations (see facts). PROPOSAL: change the question to
「已核准用於治療胰臟癌的 erlotinib 和 olaparib，它們的標的還牽涉哪些其他癌別？」, update
research_intent, keep the answer sheet and label, and add `definitions.named_drugs`
("the question asks about these two drugs; 已核准用於 is checked by approved_for_index_disease;
olaparib is approved with conditions (gBRCAm)").

R2. Weighted contribution (A). PROPOSAL: `kras_pdac_datasource_contribution` (holdout) adds
`definitions.contribution_rule`: 「貢獻最大」 = weight × datasource score (26.09 weights), raw scores
and weights listed; the association score is reported as the indirect default with the direct score
beside it (A and C both raised the scope). `cldn182_pdac_evidence_types` adds the same rule (its
answer, literature, does not change). Answer sheets unchanged: `datasource_score` and
`datasource_contribution` stay as ranking names. The executor still ranks raw scores; that is
recorded as an executor gap, not fixed in the set.

R3. `pdac_first_in_class_opportunity`: drop the edge `discover_targets → retrieve_tractability`
(A). Reporting tractability for the candidates only is a correct plan and fails today on this edge
alone; rule 7 is main chain only.

R4. Evidence types (A, plus the assistant's check). PROPOSAL: (a) fix the planner vocabulary
(`FILTER_VALUES["evidence_type"]` and the fixed filter of `retrieve_evidence_by_type` in
planner_acceptance.py) to the eight 26.09 ids, so `compare_kras_cldn182_pdac`'s plan keeps KRAS's
clinical evidence; (b) change the genetic definitions in `pdac_genetic_supported_without_clinical_drug`
and `pdac_first_in_class_opportunity` to "germline = genetic_association + genetic_literature"
(26.09 split them; PDAC answers do not change). The executor still reads genetic_association only:
recorded as an executor gap.

R5. Clarifying definitions:
- `pdac_phase2_not_approved` (holdout): a target qualifies when at least one of its Phase 2+ drugs is
  not confirmed approved for PDAC; a target that also has an approved PDAC drug (EGFR/erlotinib) is
  still listed and flagged (A and C).
- `pdac_nsclc_shared_targets`: both target sets = every associated target, no top-N, partial when
  truncated (same rule as the kinase question) (C).
- `pdac_score_tractability_filter`: 「關聯分數」 = the overall association score as Open Targets
  lists a disease's targets (indirect, the source default); in 26.09 no PDAC target is above 0.7,
  so the correct answer is empty (C, plus the check).
- `olaparib_targets_indications`: instead of adding 「美國 FDA」 to the question (C), a definition:
  approved indications come from the Open Targets/ChEMBL approval records; whether PDAC is one of
  them is decided at product level against the official label (US FDA labels only for now).
- Three definitions and `data_snapshot`: Open Targets 26.09 clinical records (Drugs and Clinical
  Candidates, drug.maximumClinicalStage) are multi-source since 26.03, not ChEMBL-only (A).
  `chembl_version` = "37".

R6. Not adopted (say if you disagree):
- H: rename `expression_by_tissue` (decided in v1.4: renaming lets a SHP2-vs-FAK ranking pass).
- H: add `missing_not_negative` to `pdac_drug_repurposing` and `kras_pdac_datasource_contribution`
  (holdouts; neither answer states an absence).
- H: drop unproducible safeguard names from the unscored questions (they name the future vocabulary;
  unscored).
- C: reword the CLDN18.2 question (it already lists the three options; CLDN18–PDAC has only
  literature and rna_expression evidence).
- C: put the six mechanism categories back into the question's five options (owner decision of
  2026-11-23). Instead a reporting map is added: adc + other_antibody → 抗體類; immune_mechanism →
  免疫檢查點抑制劑 (CD3 bispecifics flagged); and 「佔多數」 = the largest category, not more than half.

Applied without dispute: stale `not_scored_reason` text (three cases), `research_intent` wording
(three cases), the chemotherapy-combination wording (one category per drug), the first-in-class
threshold note (85 indirect / 74 direct), the no-drug wording.

## Output
JSON: {"reviewer": "...", "round": 2, "positions": {"R1": {"agree": true|false, "why": "..."},
"R2": {...}, "R3": {...}, "R4": {...}, "R5": {...}, "R6": {...}}, "anything_else": "..."}.
Short. Do not edit repository files.
