# Planner acceptance set: change log

File: `tests/fixtures/planner_acceptance_cases.json`. Its top-level `version`,
`changelog` and `data_snapshot` fields hold the set's information, and
`load_acceptance_set_info` reads them.

Rule for changes: fix facts and definitions only. Never change a standard
answer to match what the system produced. This matters most for the
`internal_holdout` questions.

## v1.0

- 18 questions with their answer sheets (`required_*` fields), from the project
  baseline (2026-09-15).
- Later additions before v1.1:
  - `expected_slots` (the standard small table) for 16 questions, written
    during the slot-planner work (P1). Written by the assistant; not
    reviewed by a person before the review below.
  - The user's own edit to the answer sheet of `pdac_known_targets`.

## v1.1 (2026-11-22)

Made after two rounds of an external review of the set's medical and
biological premises, on the same day.

Data snapshot in the file:
- query date: 2026-11-22;
- Open Targets data release 26.09 (API 26.9.0);
- ChEMBL version: not reported by the Open Targets API; take it from the 26.09
  release notes.

The set stores plan requirements, not retrieved answers.

### Changed in the set

| Question | Set | Change | Why |
|---|---|---|---|
| `pdac_known_targets` | development | Question 「…目前有哪些已知的治療標的？」 → 「…有哪些相關聯的標的？」 | The question asked for known treatment targets, but its intent and safeguards are about associated targets. The text now matches the intent; the labels and answer sheet are unchanged. "Targets with drugs" would be a separate question. |
| `pdac_clinical_mechanism_distribution` | development | Question now lists 標靶小分子、抗體類（單株抗體、ADC、雙特異性抗體）、細胞療法（CAR-T）、免疫檢查點抑制劑、化療組合 | It filed ADC under immunotherapy. An ADC kills with its cytotoxic payload and does not engage the immune system; CAR-T is a cell therapy. The categories still overlap; see Open. |
| `pdac_phase2_not_approved` | internal_holdout | `required_safeguards` adds `database_approval_requires_official_confirmation` | See the holdout note below. |
| `pdac_score_tractability_filter` | development | `required_filters` `["overall_association_score_gt", "small_molecule_tractability"]` → `["overall_association_score", "small_molecule_pocket"]` | The question asks for a known small-molecule binding pocket. `small_molecule_tractability` meant every small-molecule tractability category, which is a different scope, not just another name. The score filter's name now matches the filter the plan uses; its threshold (`gt` 0.7) is checked by `expected_slots`. |
| `pdac_score_tractability_filter` | development | `expected_slots` filter `small_molecule_tractable` → `small_molecule_pocket` | The old filter counted every SM tractability bucket (approved or clinical drugs, ligands, druggable family). That was an error in the operation table; the corrected filter counts only High- and Med-Quality Pocket buckets. |
| `pdac_drug_repurposing` (holdout), `pdac_score_tractability_filter`, `pdac_genetic_supported_without_clinical_drug`, `pdac_phase2_not_approved` (holdout), `pdac_first_in_class_opportunity` | both | Removed the ranking the question does not ask for: `required_ranking` in all five, plus the rank step and its dependency in `pdac_drug_repurposing` (`rank_candidates`) and `pdac_score_tractability_filter` (`rank_targets`). `pdac_first_in_class_opportunity` keeps `rank_opportunities`, the step that reports the opportunities with their tractability. | Decision: the question text decides. None of the five questions asks for an order, and the answer sheets named orders ("target_association_and_drug_maturity", "clinical_maturity", ...) that no question states. See the effect on scores below. |
| `cldn182_pdac_evidence_types`, `compare_kras_cldn182_pdac` | development | `required_safeguards` adds `isoform_resolved_to_gene_level` | CLDN18.2 is splice isoform 2 of CLDN18. Open Targets works by gene and cannot tell CLDN18.1 (lung) from CLDN18.2 (stomach, pancreas). |

Holdout note: `pdac_phase2_not_approved` is the only `internal_holdout`
question changed. The change came from the fact review: a database's approval
status can lag the official one, as daraxonrasib shows (below). It was not made
after looking at the system's output for this question.

A first version of v1.1 matched the answer sheet's filter names to the plan's
through scoring-side aliases. The second review round pointed out that this
quietly narrowed `small_molecule_tractability` to pockets inside the scoring
code. The aliases were removed, and the answer sheet was corrected instead.
This was allowed because the question is in the development set.

### Changed around the set (planner, not the questions)

- Reviewed disease names, `REVIEWED_NAMES` in `slot_planner.py`:
  - 胰臟癌 and PDAC → MONDO_0005184 (pancreatic ductal adenocarcinoma). The
    plan states the scope: about 90–95% of pancreatic cancers are
    adenocarcinomas, and other pancreatic cancers are out of scope.
  - 肺癌 → MONDO_0008903 (lung cancer).
  - 非小細胞肺癌 → MONDO_0005233 (non-small cell lung carcinoma).

  肺癌 and 非小細胞肺癌 keep their own levels, because the questions ask about
  different levels.
- The planner adds `isoform_resolved_to_gene_level` to the resolve step of any
  target written as `SYMBOL.N`. It reads only the mention, so no name lookup
  is needed.

### Decided, not yet in the set or the executor

Status at v1.2: the executor now supports the Phase 2 definition, direct
scores, pan-RAS groups (three, not two), germline and direction of effect, and
the four-state approval check (see v1.2 below).

Still open:
- Biomarker conditions come from the reviewed label table, which covers PDAC
  only.
- Answer-level data versions (last row) are not built.

| Question | Decision | Where it would go |
|---|---|---|
| `pdac_phase2_not_approved` | "Phase 2 or above" means the drug's highest ChEMBL phase in any indication is ≥ 2. Phase 1/2 is flagged separately. | a value for `minimum_phase`, and executor support |
| `kras_associated_diseases` (holdout) | Ranking and comparison questions use direct scores. List questions may use indirect scores and must say so. | a scope field on `expected_slots.ranking`; executor support for direct scores |
| `kras_variant_drugs` | pan-RAS drugs (e.g. daraxonrasib) are not variant-specific. They form a third group and are kept. | a "not variant-specific" group in `group_by_variant` |
| `olaparib_targets_indications` | `check_indication` answers one of four states: approved, approved with conditions (biomarker), not approved, unknown. Biomarker limits come from the official label, since ChEMBL has none. Olaparib in PDAC is gBRCAm maintenance only. | the `approved_indication` check |
| `pdac_genetic_supported_without_clinical_drug`, `pdac_first_in_class_opportunity` | "Genetic" means germline (`genetic_association`); somatic evidence is counted separately. Direction of effect comes from Open Targets' direction-on-target and direction-on-trait fields. For a loss-of-function tumour suppressor, "no drug" is not an opportunity. | filters and a safeguard; executor support |
| all | Every retrieved answer records the Open Targets release, ChEMBL version and query date. Evidence type names are checked against that release ("Clinical Precedence" is now listed). | answer-level checks |
| `shp2_fak_safety_expression` | KRAS pathway entity type: deferred, because context entities are not looked up. | — |

### Time-sensitive facts (reported by the review, not checked here)

The reviewer checked the FDA site: daraxonrasib (RASONQUE) was approved in
August 2026. The indication is metastatic pancreatic adenocarcinoma in adults
after at least one prior line of systemic therapy, or who cannot take
multi-agent therapy. It has no restriction by RAS mutation, and the pivotal
trial is RASolute 302 (NCT06625320).

Questions whose retrieved answers it changes:
- `kras_variant_drugs`
- `pdac_phase2_not_approved`
- `pdac_drugs_other_cancers`
- `pdac_drug_repurposing`
- `pdac_known_targets`, if it is ever asked as "targets with drugs"

### Audit against Open Targets 26.09 (2026-11-22)

**The PDAC node and the data.** With 胰臟癌 → PDAC (MONDO_0005184), Open
Targets records several things on broader terms than PDAC. The decision is
to keep PDAC and read the ontology around it.

**`pdac_score_tractability_filter`: kept as written; the empty result shows its
work.**
- The highest PDAC score is 0.529 (KRAS). That is already the indirect score,
  which is the default; direct scores reach only 0.487 (POLE).
- Parent nodes score higher (pancreatic neoplasm 0.825) because they pool
  their subtypes' evidence. That reflects node width, not weaker PDAC
  evidence.
- The threshold stays at 0.7 and the node stays PDAC. An empty answer is a
  good answer to a threshold a user picks ("none; the highest is 0.529"), and
  it tests `missing_not_negative`.
- So that an empty answer can be told apart from a step that never ran,
  `filter_targets` now returns a `threshold_report`: rows scanned, the observed
  range, the rows nearest the threshold, and the source's fetched and total
  rows. Association scores come sorted, so it also gives
  `threshold_covered_by_fetch`. On live data: 10 of 7,656 rows fetched,
  maximum 0.529, covered.
- The plan's structure (a filter with `gt` 0.7) is unaffected, so the
  question scores as before.
- A separate development question with a threshold that returns rows (such
  as 0.5) would test a non-empty filter. It has not been added.

**Approvals across the ontology.** ChEMBL records most pancreatic-cancer
approvals on broader terms, and some on salt forms.
- `classify_indication` reports approvals on the exact disease, on broader
  terms, and on narrower subtypes (`approved_on_narrower_term`).
- `APPROVAL_SCOPES` (`execution/analysis.py`) is a reviewed list. For PDAC it
  splits the pancreatic-neoplasm branch:
  - **Specific terms**, whose approvals count as approval for PDAC: pancreatic
    adenocarcinoma, exocrine pancreatic carcinoma, malignant exocrine pancreas
    neoplasm, pancreatic exocrine neoplasm.
  - **Mixed terms**, whose approvals are reported as
    `approved_on_mixed_term` and need official confirmation: pancreatic
    neoplasm and malignant pancreatic neoplasm. These also cover pancreatic
    neuroendocrine tumours. In 26.09, "pancreatic neoplasm" carries the
    approvals of PDAC drugs (olaparib, erlotinib, paclitaxel, irinotecan,
    fluorouracil, oxaliplatin) together with pNET drugs (everolimus,
    streptozocin) and non-treatments (bentiromide, uridine triacetate).
  - Approvals on other ancestors, such as "neoplasm", are listed as
    `generic_approvals` and do not count.
- `check_indication` and the Phase 2 filter both use the scope. The Phase 2
  filter used to compare the exact disease ID only.
  - It excludes a pair approved on the exact disease, a specific term or a
    narrower subtype.
  - It keeps a pair approved only on a mixed term, flagged with the matched
    terms.
- Salt forms are merged into the parent drug (`via_molecule`). Gemcitabine's
  pancreatic approval sits on GEMCITABINE HYDROCHLORIDE, on exocrine
  pancreatic carcinoma.
- The list is drafted by the assistant. The approach was endorsed in the
  review, but a named person still has to review it, the same as for
  `REVIEWED_NAMES`.

Live check with PDAC's real lineage:

| Drug | Result | Note |
|---|---|---|
| gemcitabine | `approved_on_broader_term` (exocrine pancreatic carcinoma, via the hydrochloride) | Right |
| olaparib, erlotinib | `approved_on_mixed_term` (pancreatic neoplasm) | Approved in reality; flagged for confirmation |
| paclitaxel | `approved_on_mixed_term` | Only nab-paclitaxel (Abraxane, 2013, with gemcitabine) is approved; Taxol has no pancreatic indication |
| irinotecan | `approved_on_mixed_term` (via the hydrochloride salts) | Only liposomal irinotecan (Onivyde, 2015; first line as NALIRIFOX, 2024) is approved; Camptosar's label covers colorectal cancer only |
| fluorouracil | `approved_on_mixed_term` | — |
| everolimus | `approved_on_mixed_term` | pNET only; no longer counted as approved for PDAC |
| adagrasib | `studied_not_approved` | Right; its approval is on "neoplasm" only |

An earlier note in this audit said gemcitabine's approval was missing from the
database. It was there, on the salt form.

**Formulation.** Approvals are recorded per molecule, not per product.
- `formulation_specific_approval` is now required by the `check_indication`
  and Phase 2 filter contracts, and by the answer sheets of
  `olaparib_targets_indications` and `pdac_phase2_not_approved`.
- For the holdout question, the reason is the fact review (nab-paclitaxel and
  liposomal irinotecan). It was not set after looking at system output.
- An official label source must match at product level, by brand name and
  formulation, not by molecule.

**Evidence type names cannot be confirmed.** `associationDatasources` returns
an empty list in 26.09. Datasource ids now include `clinical_precedence`. The
`evidence_type` values (`somatic_mutation`, `rna_expression`, `literature`, and
`known_drug` in the table) may be outdated, and the executor's
datasource → datatype map is empty.

**Answer sheet and label disagree within a question: resolved, the question
decides.**
- Five answer sheets required a ranking the question does not ask for. Those
  rankings were removed (see the table above).
- An earlier note listed `pdac_first_in_class_opportunity` as having no
  ranking in its label. That was wrong: its analysis is `rank_opportunities`,
  so only the named order was removed and the step stays.
- Effect on scores: the plans that pass the whole answer sheet went from 7 to
  9, both for the label tables and for the model's tables in
  `outputs/plans/slot_v11_all18_v1`. The two added questions are
  `pdac_drug_repurposing` (holdout) and `pdac_score_tractability_filter`.
- The change follows the question text, not the system's output. It still
  raised the system's score on one holdout question, so any results table
  must say which set version it used.
- Not changed: `compare_kras_cldn182_pdac` requires an `evidence_type` filter
  though the question names no types. By the same rule it would be removed,
  but it is kept for now (decision of 2026-11-22).

**A label may be incomplete.** In `shp2_fak_safety_expression` (holdout),
「在哪些正常組織高表現」 asks which tissues are high. By the question-decides rule,
the answer sheet's `expression_by_tissue` ranking stands, and the label, which
has the expression evidence but no ranking, is the side that falls short. It
is not changed yet: the table has no reviewed expression metric to rank by.

**Minor.** In `kras_variant_drugs`, the required entity "KRAS G12D" is not
written that way in the question, which says 「G12C／G12D」.

**Checked and consistent.**
- All 29 named entities resolve to the intended IDs.
- Erlotinib and olaparib are in the PDAC drug list (240 drugs).
- The KRAS–PDAC pair exists (0.529).
- CLDN18–PDAC has only literature (0.42) and expression (0.06) evidence, so
  the question is answerable, with "literature" as the answer.
- KRAS's top diseases are RASopathies (Noonan 0.834) and NSCLC (0.804), not
  PDAC.
- PTPN11 has 1 safety event and PTK2 has 13.
- Daraxonrasib is not in the PDAC drug list. This confirms that the database
  lags the official approval.

## v1.2 (2026-11-23)

Made after a fourth review round. Query date in the file: 2026-11-23 (Open
Targets 26.09 unchanged).

### Changed in the set

| Question | Set | Change | Why |
|---|---|---|---|
| `pdac_drugs_other_cancers` | development | 「目前用於」 → 「已核准用於」; `required_filters` adds `approved_for_index_disease`; `required_safeguards` adds `database_approval_requires_official_confirmation` and `formulation_specific_approval`; `expected_slots` adds the filter on drugs | The system has no prescription or guideline data, so 「目前用於」 cannot be measured. 「已核准」 maps to the approval check plus official confirmation. The drug step also returns nab-paclitaxel and liposomal irinotecan, so the formulation issue applies here too. |
| `pdac_clinical_mechanism_distribution` | development | New `definitions.mechanism_category_rule`: one category per drug, priority cell therapy > immune mechanism (checkpoint inhibitors, CD3 bispecifics) > ADC > other antibody > targeted small molecule > chemotherapy; modality kept in its own field; 「化療組合」 means a regimen of cytotoxic drugs only | The question wants one "majority" answer, so each drug sits in one category. The modality field keeps a two-axis analysis possible later. |
| `shp2_fak_safety_expression` | holdout | `scored: false`, with the reason; `definitions.expression_metric` added | The answer sheet asks for `expression_by_tissue`, and the label has no ranking for it. The question stays out of scores until the label is completed and reviewed. Papers must state how many questions were excluded and why. |

Where the definitions live: `expected_slots` is the model's table
(`QuerySlots`), so it cannot hold a rule. Each question now has an optional
`definitions` field, and `scored` / `not_scored_reason` fields. The mechanism
question still has no `expected_slots`: the slot table cannot express its
clinical-trial chain (those operations have no path role).

Facts checked for the SHP2/FAK metric (2026-11-23):
- HPA: PTPN11 and PTK2 are both "Low tissue specificity, detected in all".
- GTEx v8 top median TPM, excluding cell lines:
  - PTPN11: spinal cord 108.7, tibial artery 90.4, substantia nigra 83.1.
  - PTK2: tibial artery 51.7, coronary artery 32.4, tibial nerve 31.1.
- So the standard answer is "no tissue stands out" plus the top tissues, which
  fits `expression_not_toxicity`.

### Executor changes, one at a time, with the effect of each

After each change, the same 18 saved plans of `outputs/plans/slot_v11_all18_v1`
were run again. From change 3 on, the saved model tables were re-assembled by
the current code, without calling the model, because change 3 is applied at
assembly. Traces are in `outputs/executions/`:
`v11_baseline`, `v11_e1_…` through `v11_e5_…`. That run has no plan for
`pdac_first_in_class_opportunity`.

In every run, some differences are only the order of equal scores returned by
the API (`kinase_drug_coverage_pdac_vs_lung`, `kras_associated_diseases`).
They are not counted below.

| # | Change | Questions whose results changed |
|---|---|---|
| 1 | Approval answers in four states (approved, approved with conditions, not approved, unknown), matched at product level through a reviewed label table (`execution/reviewed_labels.py`, from openFDA). Salt forms use the parent's row. New `approved_for_index_disease` filter on `retrieve_disease_drugs`. | `olaparib_targets_indications`: approved with conditions (gBRCAm), from the label. `pdac_phase2_not_approved`: 112 → 109 kept pairs; irinotecan and its two salts are now excluded, because the label approves liposomal irinotecan. Same 7 targets. |
| 2 | "Phase 2 or above" uses the drug's highest stage in any indication (`maximumClinicalStage`); drugs whose highest stage is Phase 1/2 are listed apart and not counted. | `pdac_phase2_not_approved`: 109 → 115 kept pairs. Five drugs approved elsewhere (e.g. clofarabine, topotecan) were wrongly read as below Phase 2 from their per-target stage; 3 Phase-1/2-only drugs moved out. Same 7 targets. |
| 3 | Association scope is explicit. Rankings by association score (and a named disease's place in one) use direct scores; lists keep the source default and say which. Open Targets' defaults differ: a disease's targets are indirect, a target's diseases are direct. | No answer changed. `kras_associated_diseases` was already direct by default and is now marked so. The threshold question states that its scores are indirect. |
| 4 | Genetic means germline (`genetic_association`); direction of effect from `directionOnTarget` / `directionOnTrait` on germline and somatic evidence; a tumour-suppressor-like target is not a first-in-class inhibitor opportunity. | No answer changed. `pdac_genetic_supported_without_clinical_drug` now has a direction for each target (KRAS consistent with inhibition; CDKN2A, SMAD4, POLE inconsistent). Its answer stays empty: only KRAS has germline evidence, and it has drugs. |
| 5 | Drugs on a variant-named target in three groups from ChEMBL mechanism records: variant-specific, source-confirmed multi-variant or pan-RAS, unannotated (unknown). | `kras_variant_drugs`: sotorasib and adagrasib are G12C-specific; salirasib acts on the RAS family (HRAS, KRAS, NRAS); no G12D drug and no daraxonrasib in Open Targets 26.09. |

A tried and dropped version of change 3 also used direct scores for the
shared-target question (`compare_association_evidence`). With direct scores,
KRAS and TP53 drop out of PDAC's top targets, because their PDAC evidence is
filed on subtypes, and the shared set went from {KRAS, TP53} to {POLD1}. That
question lists set members, not an order, so it is a list question.

Facts found while building these changes (Open Targets 26.09 unless stated):
- In PDAC's top 500 targets, only one has germline (`genetic_association`)
  evidence.
- The `variantEffect` field is now `directionOnTarget`.
- Datasources per datatype, from association scores:
  - germline: gwas_credible_sets, gene_burden, eva, genomics_england,
    gene2phenotype, uniprot_literature, uniprot_variants, orphanet, clingen;
  - somatic: cancer_gene_census, intogen, eva_somatic, cancer_biomarkers.
- openFDA confirms these labels:
  - daraxonrasib (RASONQUE, 2026-08-27);
  - capecitabine adjuvant PDAC (XELODA, 2026-02-05), which Open Targets still
    records as not approved;
  - zenocutuzumab (BIZENGRI), for NRG1 fusion-positive pancreatic
    adenocarcinoma.
- Oxaliplatin's and leucovorin's own labels have no pancreatic indication.

Live run of the new `pdac_drugs_other_cancers` label plan: it passes the answer
sheet and runs end to end. Erlotinib is approved and olaparib approved with
conditions, both from the label table. On the full PDAC drug list (240), the
filter keeps 8 and lists daraxonrasib as approved on the label only.

### Model run on v1.2 (2026-11-23)

Run: `outputs/plans/slot_v12_all18_v1` (NIM
`nvidia/nemotron-3.5-super-vl-120b-a12b`, 642 s for 18 questions). Its plans
were then executed: `outputs/executions/v12_run`.

Both the v1.1 run and the v1.2 run were scored against the v1.2 set. The
summary of the v1.1 run was scored when it ran, so its own numbers are not
comparable. 17 questions are scored.

| | v1.1 run | v1.2 run |
|---|---|---|
| Model table matches the label | 11 | 12 |
| Plan meets the whole answer sheet | 7 | 8 |

What moved:
- `olaparib_targets_indications` now passes. Its plan carries
  `formulation_specific_approval`; the v1.1 plan predates that contract.
- `cldn182_pdac_evidence_types` and `compare_kras_cldn182_pdac`: the model's
  tables now match the labels. Both still fail the answer sheet on the
  `europe_pmc` source, a known gap that the label plans share.
- `pdac_drugs_other_cancers` fails. The model put `approved_for_index_disease`
  on `association` rows. The validator said only that no path reaches those
  rows, and the fix-up dropped the filter instead of moving it to drug rows.
- `pdac_first_in_class_opportunity` has no plan in either run. The question
  states no threshold, so its label cannot be assembled either.
- Unchanged misreads:
  - Phase 2: the path stops at targets;
  - SHP2/FAK (not scored): the context entity 正常組織 is missing.

Execution: the step statuses match the baseline run. Two step errors were in
the baseline too and are not from v1.2:
- `rank_datasource_contributions` asks for a `datasource_score` metric its
  input does not carry (`kras_pdac_datasource_contribution`).
- `retrieve_mechanisms` cannot read drugs from a disease's drug list
  (`pdac_clinical_mechanism_distribution`).

### Human review

`planner_acceptance_review_packet_v1.5.md` (next to this file) lists, one row
each:
- the reviewed names, with their ontology definitions;
- the six PDAC approval-scope nodes, with the approvals filed directly on each;
- the 13 label rows;
- the new definitions.

It ends with the sign-off table and a record of disagreements. Until it is
signed, every reviewed table is a draft.

## v1.3 (2026-11-23): consistency review by four LLM reviewers

Starting point: in nine questions the two halves disagreed. Either the plan
assembled from the label failed its own answer sheet, or a label could not be
written.

How the review ran:
- Four reviewers worked independently:
  - A: Claude Opus 5.5 (`claude-opus-5-5`).
  - B: Claude Sonnet 5.5 (`claude-sonnet-5-5`).
  - C: Claude Haiku 5.5 (`claude-haiku-5-5`). C was first tried as Claude
    Fable 5.2 (`claude-fable-5-2`), which failed for lack of usage credits.
  - D: NVIDIA Nemotron 3.5 Super (`nvidia/nemotron-3.5-super-vl-120b-a12b`),
    the project's NIM model, temperature 0, without code execution.
- A, B and C verified their proposals with a read-only check
  (`assemble_plan` + `check_assembled_plan`).
- A second round put the disputed points to all four. Each reviewer read the
  others' reviews and gave a final position.
- The owner decided the points that are theirs to decide.
- Records: `outputs/reviews/v1.3/`, which holds:
  - the brief (`brief.md`) and the rules (`task.md`);
  - each reviewer's round-1 review and round-2 positions;
  - Nemotron's raw replies.

What the review found: most failures were in the answer sheets, not the
labels.
- Sources were required that no step reads; Open Targets already holds the
  Europe PMC literature datasource and the ChEMBL clinical records.
- Filter names were required that no operation can carry.
- One requirement contradicted a decided definition.

### Changes

| Question | Set | Change | Agreement |
|---|---|---|---|
| `cldn182_pdac_evidence_types`, `compare_kras_cldn182_pdac` | development | `required_sources` → `["open_targets"]` | 4/4 |
| `pdac_genetic_supported_without_clinical_drug` | development | `required_sources` → `["open_targets", "chembl"]`; `required_filters` → `[]` (`genetic_evidence`, `clinical_stage` are not filters); `definitions.genetic_and_clinical_rule` | 4/4 |
| `pdac_phase2_not_approved` | holdout | `retrieve_clinical_trials` → `retrieve_clinical_stage` in operations and dependencies; sources → `["open_targets", "chembl"]`; `required_filters` → `[]` (`minimum_phase`, `exclude_pdac_approval` are not filters); `definitions.phase2_rule` | 4/4 after round 2 |
| `kinase_drug_coverage_pdac_vs_lung` | holdout | `required_filters` → `[]` (`target_family_kinase` is not a filter; the two kinase steps carry the scope); `definitions.related_targets` (owner) | 4/4; definition by owner |
| `shp2_fak_safety_expression` | holdout | `required_sources` → `["open_targets"]`; `required_filters` → `[]`; ranking kept; stays unscored | 4/4 |
| `pdac_first_in_class_opportunity` | development | Question states the threshold and asks for tractability: 「…證據分數 ≥ 0.5、但目前沒有任何藥物作用在上面的標的，並回報可成藥性（tractability）。」; `research_intent` matches; `required_filters` → `["max_genetic_somatic_score"]`; label gets the filter `{"gte": 0.5}`; `definitions.evidence_rule` | 4/4 on the threshold; the number (0.5) and the tractability wording by owner |
| `pdac_clinical_mechanism_distribution` | development | `required_filters` → `[]`; `scored: false` with reason; `definitions.clinical_development` (owner: active trials only) | 4/4 |
| `pdac_withdrawn_terminated_drugs` | development | Drops `retrieve_negative_publications` and `europe_pmc` (a paper reporting a failure is not a withdrawal or termination record); `required_ranking` → `[]` (the question asks for no order); `required_filters` → `[]`; `scored: false` with reason; `definitions.withdrawal_termination_rule` (4/4 consensus, waiting for owner confirmation) | 4/4 after round 2 |

The holdout changes are fact or definition fixes. They are:
- for Phase 2, the decided definition reads ChEMBL's highest stage, and the
  filter operation requires clinical-stage evidence;
- for all three, filter names that no plan can carry;
- for SHP2/FAK, sources that no step reads.

None was made after looking at system output. They raise the label's and the
model's scores on these holdout questions, so results tables must state the
set version (v1.3).

Owner decisions (2026-11-23):
- first-in-class threshold ≥ 0.5 (about 85 PDAC targets pass; at ≥ 0.7 only
  KRAS, TP53 and CDKN2A pass, and all three have drugs);
- tractability written into the question;
- 「胰臟癌相關標的」 = every associated target, no top-N;
- 「臨床開發中」 = active trials only.

Points of the discussion that were not adopted:
- Requiring the direction-of-effect safeguard (D). No operation contract
  carries such a safeguard name, so no plan could pass. The rule is recorded
  in `definitions.evidence_rule.direction`; add a safeguard name to the
  contract first.
- Removing tractability from the first-in-class question (D). The owner chose
  to write it into the question instead.
- Extending the planner vocabulary now (A's simulated design). All four
  recommend doing it as a separate, reviewed change. Reviewers B and C found
  flaws:
  - the SHP2 ranking also needs an assembler change;
  - changing contracts affects every question, so all 18 must be rerun;
  - the executor still runs the old mechanism rule and has no
    drug-withdrawal retrieval.

Result:
- All 18 questions are consistent: the 15 scored ones assemble from their
  labels and pass their own answer sheets; the 3 unscored ones state why.
- A new test checks that every required filter is one a plan can carry.
- 480 tests passed.

## v1.4 (2026-11-23): all 18 answer sheets reviewed against their questions

v1.3 checked answer sheets against the labels. In 9 questions they already
agreed, but agreement does not show the answer sheet is right: the labels were
written by the assistant from the same operation table.

How the review ran:
- Four new reviewers reviewed all 18 answer sheets:
  - A: Claude Opus 5.5 (`claude-opus-5-5`);
  - B: Claude Sonnet 5.5 (`claude-sonnet-5-5`);
  - C: Claude Haiku 5.5 (`claude-haiku-5-5`);
  - D: NVIDIA Nemotron 3.5 Super (`nvidia/nemotron-3.5-super-vl-120b-a12b`,
    the project's NIM model, temperature 0).
- They saw only the question text, the owner's `definitions` and the
  operation catalog. They were told not to read `expected_slots` or anything
  under `outputs/`.
- A mechanical check listed every required name that no operation can
  produce. All of these were in the three unscored questions.
- Round 2 put five disputed points to all four. The owner decided the one
  point that stayed split.
- Records: `outputs/reviews/v1.4/`.

Round 1:
- A, B and C found the 15 scored sheets mostly right. A wrote its own small
  tables without reading the labels, and they pass all 15 sheets.
- D asked every sheet to list all safeguards its operations carry, and every
  input of a multi-input step as a direct edge. Both were taken to round 2.

### Changes (round 2 results)

| Point | Decision | Agreement | Sheets changed |
|---|---|---|---|
| P1: a check on a named disease needs that disease resolved | `olaparib_targets_indications` adds `resolve_disease` and `resolve_disease → check_indication`. 胰臟癌 = PDAC and the ID-based approval scope apply only after resolution. | 4/4 | olaparib (development). `kras_associated_diseases` has the same gap; it is a holdout, so flagged only. |
| P2: 「共享哪些標的」 asks only for the shared targets | `pdac_nsclc_shared_targets` drops `compare_association_evidence`, its edge, `report_scores_per_disease` and `score_not_comparable_without_context`, and adds `missing_not_negative`. A correct intersect-only plan failed the old sheet; plans built from the label still pass, because extra steps never fail a plan. | 4/4 | shared targets (development) |
| P3: which safeguards a sheet lists | Only those the question's claims depend on, plus `missing_not_negative` wherever an absence is part of the answer (an empty filter result, a rank position, an intersection, an approval or no-drug claim). Contract safeguards are not copied: `operation_rules` (`capability_requires_safeguards`) already requires them of every plan. | 4/4 | `missing_not_negative` added to `pdac_drugs_other_cancers` and `pdac_score_tractability_filter`; `association_score_not_probability` removed from `pdac_genetic_supported_without_clinical_drug`, which uses no score |
| P4: dependency edges of multi-input steps | Main chain only. Every input must already be upstream (`operation_rules`: `analysis_requires_upstream_data`), and the executor reads a shared board. Requiring a direct edge from every input would score correct plans wrong. | 2–2 (A, B vs C, D); owner decided | none |
| P5: the SHP2/FAK ranking name | Keep `expression_by_tissue`, and keep the question unscored. Renaming it to an accepted metric now would let a plan that ranks SHP2 against FAK pass. When a tissue-level ranking exists, reuse the reviewed name `normal_tissue_expression`. | 4/4 | none |

No holdout sheet changed in v1.4. Two holdout gaps are flagged:
- `kras_associated_diseases` does not require resolving 胰臟癌 before the rank
  check, nor `missing_not_negative`.
- `pdac_drug_repurposing` has no owner definition of 「現有藥物」.

Notes for the vocabulary extension (the three unscored questions):
- Several operations declare no source: retrieve_clinical_trials,
  retrieve_interventions, retrieve_trial_status_and_stop_reasons,
  retrieve_negative_publications and retrieve_mechanisms_and_modalities.
- The executors accept a `trial_status` filter that no contract lists. The
  active-trials rule and the TERMINATED/SUSPENDED rule both need it.
- In `pdac_withdrawn_terminated_drugs`, `termination_reason_required` and
  `separate_fact_interpretation` are carried only by operations outside the
  sheet. Alternatively, `retrieve_trial_terminations` already carries the
  first and reads why_stopped in any indication.
- `combination_therapy_multi_label_policy` reads as giving one drug several
  labels, against the one-category-per-drug rule; consider renaming it.

Scorer issue (not the set): entities match by two-way substring with no
aliases. A plan mention "KRAS" satisfies both "KRAS G12C" and "KRAS G12D",
while a plan that names the disease "PDAC" fails a sheet that requires
「胰臟癌」.

Result: the 15 scored questions pass their own answer sheets from their labels,
and 480 tests passed.

## v1.5 (2026-11-23): the owner's last decisions on the set

The owner decided not to extend the planner vocabulary. The three unscored
questions stay unscored with their reasons, and their answer sheets are left
as reviewed.

| Question | Set | Change | Why |
|---|---|---|---|
| `kras_associated_diseases` | holdout | Adds `resolve_disease`, the edge `resolve_disease → compare_disease_rank`, and `missing_not_negative` | Definition fix, the same as olaparib in v1.4. 胰臟癌 = PDAC applies only once the named disease is resolved, and a rank position includes "not in the fetched list". The label already had these steps. Flagged by the v1.4 review and decided by the owner; not made after looking at system output. It raises this holdout question's score. |
| `pdac_drug_repurposing` | holdout | `definitions.existing_drugs`: 「現有藥物」 = any drug with a clinical-stage record for the target in Open Targets/ChEMBL, approved drugs included | Owner decision; definitions only. The question and the answer sheet are unchanged. |
| `pdac_withdrawn_terminated_drugs` | development | `definitions.withdrawal_termination_rule` marked as confirmed by the owner | The four reviewers' wording, unchanged. |

Result: the 15 scored questions pass their own answer sheets from their labels,
and 480 tests passed. Every point the reviews raised about the set is now
decided. What remains is outside the JSON: signing the human review, the
vocabulary extension (declined for now), executor gaps and the scorer's
substring entity matching.

## v1.6 (2026-11-24): whole-case review; human sign-off waived

The owner waived human sign-off: the assistant decides, after its own live
checks and a review by several LLMs.

What the assistant checked live (Open Targets 26.09, openFDA):
- The 13 label rows match their openFDA labels, set id by set id.
- The four disease IDs and the six approval-scope nodes have the stated names,
  and the six nodes are ancestors of MONDO_0005184.

How the review (r4) ran:
- Reviewers (model ids as run). The Claude models ran as Claude Code
  subagents and could read the repository and run code. The NIM models ran
  through `model_factory.get_chat_model()` (NVIDIA NIM, temperature 0) with no
  tools; their prompt was the task, the brief and this changelog.

| Label | Model | Model id | Platform | Live data | Round 1 | Round 2 |
|---|---|---|---|---|---|---|
| A | Claude Opus 5.5 | `claude-opus-5-5` | Claude Code subagent | yes | 6 defects, 8 nits | took part |
| B | Claude Sonnet 5.5 | `claude-sonnet-5-5` | Claude Code subagent | yes | 4 nits | took part |
| C | Claude Haiku 5.5 | `claude-haiku-5-5` | Claude Code subagent | no (its sandbox could not reach the APIs) | 1 defect, 15 nits | took part |
| D | NVIDIA Nemotron 3.5 Super | `nvidia/nemotron-3.5-super-vl-120b-a12b` | NIM | no | 3 nits | — |
| E | Moonshot Kimi K3.1 Pro | `moonshotai/kimi-k3.1-pro` | NIM | no | 3 nits (after a timeout and a re-run) | — |
| F | Mistral Large 4 | `mistralai/mistral-large-4-1t-a52b` | NIM | no | no result: gateway timeout, then stopped after 43 minutes | — |
| G | Z.ai GLM 5.3 Flash | `z-ai/glm-5.3-flash` | NIM | no | no result: gateway timeout, then three empty replies | — |
| H | NVIDIA Nemotron 3 Ultra | `nvidia/nemotron-3-ultra-550b-a55b` | NIM | no | 1 defect, 6 nits | took part |

- The decisions were made by the assistant: Claude Opus 5.5
  (`claude-opus-5-5`), the main Claude Code session. The live checks before
  the review were run in that session too.
- They reviewed every field of every case, including the labels. The brief
  showed the plan each label builds.
- A and B checked facts against the live APIs (Open Targets, GTEx, HPA,
  openFDA).
- Round 2 put six points to A, B, C and H.
- Records: `outputs/reviews/v1.6/`.

Facts confirmed:
- PDAC has 7,656 associated targets.
- 85 targets reach ≥ 0.5 on the indirect score (74 on the direct score), all
  through somatic_mutation.
- The SHP2/FAK GTEx v8 and HPA values are exact.
- ChEMBL 37 is the version listed for 26.09.

### Facts the set had wrong

- **Open Targets 26.09 has no `known_drug` datatype.**
  - Clinical evidence is now `clinical` (datasource clinical_precedence).
  - Germline literature sources such as genomics_england are now in
    `genetic_literature`.
  - The eight datatype ids are: genetic_association, genetic_literature,
    somatic_mutation, clinical, affected_pathway, rna_expression, literature,
    animal_model.
  - Effect: the planner's evidence-type list still had `known_drug`, so the
    KRAS/CLDN18.2 comparison plan dropped KRAS's clinical evidence (0.091).
  - Fixed in `planner_acceptance.py`: `FILTER_VALUES` and the fixed filter of
    `retrieve_evidence_by_type`. This corrects a stale name; it is not the
    declined vocabulary extension.
- **A raw datasource score is not a contribution.**
  - Open Targets weights datasource scores before the harmonic sum: europepmc
    and expression_atlas 0.2, others 1. These weights reproduce KRAS–PDAC
    0.5292 exactly.
  - By raw score, europepmc (0.996) looks largest. Weighted, cancer_gene_census
    (0.811) contributes most and europepmc 0.199.
- **Since 26.03, Open Targets clinical records are multi-source, not
  ChEMBL-only.** This covers Drugs and Clinical Candidates, which replaced
  known drugs, and `drug.maximumClinicalStage`. The sources are
  ClinicalTrials.gov/AACT, ChEMBL indications, TTD, EMA, PMDA and FDA.
  - Olaparib's pancreatic approval in 26.09 comes from EMA only.
- **No PDAC target is above 0.7.** The top indirect score is KRAS at 0.529, so
  the score-and-pocket question's answer is empty.
- **No PDAC target has any germline score**, in either germline datatype, so
  the genetic-supported question's answer is empty.

### Changes

| Question | Set | Change | Agreement |
|---|---|---|---|
| `pdac_drugs_other_cancers` | development | The question names the two drugs: 「已核准用於治療胰臟癌的 erlotinib 和 olaparib，…」. 「如」 read as "for example" asked about every approved drug, but the label covers only these two, and no operation can take targets from a disease's drug list. Also: `research_intent`, `definitions.named_drugs`. | 4/4 (A changed its round-1 view) |
| `kras_pdac_datasource_contribution` | holdout | `definitions.contribution_rule`: 「貢獻最大」 = weight × datasource score. The association score is reported as indirect (0.529), with direct (0.406) beside it. The answer changes from europepmc to cancer_gene_census. The question, answer sheet and label are unchanged. | 4/4 |
| `cldn182_pdac_evidence_types` | development | The same weighted rule. The answer stays literature. CLDN18–PDAC has no clinical or somatic evidence, which closes the open item from v1.5. | 4/4 |
| `compare_kras_cldn182_pdac` | development | `definitions.evidence_types`: the eight 26.09 datatypes, with the checked values | 4/4 |
| `pdac_first_in_class_opportunity` | development | Drops the edge `discover_targets → retrieve_tractability`: reporting tractability for the candidates only is a correct plan, and it failed on this edge alone. Germline = genetic_association + genetic_literature. The no-drug source name is corrected. The threshold note gives indirect 85 / direct 74. | 4/4 |
| `pdac_genetic_supported_without_clinical_drug` | development | Germline = both datatypes. The clinical-record source name is corrected. The empty 26.09 answer is recorded. `research_intent` wording fixed. | 4/4 |
| `pdac_phase2_not_approved` | holdout | The stage source name is corrected: Open Targets `maximumClinicalStage`, not ChEMBL max_phase. A target qualifies with at least one Phase 2+ drug not confirmed approved for PDAC. The question text is unchanged. | 4/4 |
| `pdac_nsclc_shared_targets` | development | `definitions.related_targets`: every associated target, no top-N, partial when truncated. About 6,400 targets are shared, so the answer reports the count and both scores per target. | 4/4 |
| `pdac_score_tractability_filter` | development | `definitions.association_score`: indirect (the source default); the 26.09 answer is empty. `research_intent` now names the binding pocket. Drops the edge `discover_targets → retrieve_tractability`, for the same reason as first-in-class: filtering by score, then fetching tractability for the survivors, then filtering by pocket is a correct plan. | 4/4 (edge: owner, after the review) |
| `olaparib_targets_indications` | development | `definitions.approval_rule`: approval records are multi-source; 「胰臟癌是其中之一嗎」 is decided against the US FDA label (openFDA label table). This replaces adding 「美國 FDA」 to the question. | 4/4 |
| three unscored questions | — | `not_scored_reason`: drops 「經人工審核後」, states the decision not to extend the vocabulary, and names the safeguards the future vocabulary must add | 8/8 flagged |
| `pdac_clinical_mechanism_distribution` | development, unscored | Wording: one category per drug, no "multi-label". 「佔多數」 = the largest category. A reporting map onto the question's five options: CD3 bispecifics go to 抗體類, flagged, because they are not checkpoint inhibitors (A). | 4/4 |
| top level | — | `version` 1.6; `chembl_version` "37"; the multi-source note | — |

Not adopted:
- H: rename `expression_by_tissue`. Decided in v1.4.
- H: add `missing_not_negative` to two holdouts. Neither answer states an
  absence.
- H: drop unproducible safeguard names from the unscored questions. They are
  kept and named in the reasons instead.
- C: reword the CLDN18.2 question. Its three options are listed, and the
  answer does not change.
- C: map the six mechanism categories back to the question's five options.
  That was an owner decision; a reporting map was added instead.

Result: the 15 scored questions pass their own answer sheets from their labels,
and 482 tests passed.

### Outside the set (recorded, not fixed)

Executor:
- `rank_datasource_contributions` ranks raw scores, not weighted ones.
- The genetic adapters read `genetic_association` only, not
  `genetic_literature`. PDAC answers are unaffected.
- `SOMATIC_DATASOURCES` in `query_opentargets.py` lists cancer_biomarkers. In
  26.09 its rows score under `affected_pathway` (inferred from scores, A).
- Mechanism classification still uses rule v1.

Scorer:
- Fixed in v1.6 (owner's go-ahead): the dependency check took only the first
  step of each operation. A correct "score filter, then tractability, then
  pocket filter" plan failed two edges (A, tested). A required edge is now met
  by any step of that operation (`planner_acceptance.evaluate_plan`). With the
  sheet's extra edge dropped, that plan passes. Tests:
  `test_a_score_filter_before_tractability_passes_the_sheet` and
  `test_first_in_class_may_fetch_tractability_for_candidates_only`.
- Filter values, thresholds and ranking direction are not checked.
- Entities match by substring.

### Open (needs a decision)

- `pdac_clinical_mechanism_distribution`, `pdac_withdrawn_terminated_drugs` and
  the SHP2/FAK ranking: labels need a planner vocabulary extension (designs in
  `outputs/reviews/v1.3/review_A.json` and `round2_A.json`). They are
  unscored until then. The owner declined the extension for now.
- Zolbetuximab (GLEAM, phase 2) missed its endpoints in pancreatic cancer.
  That is not the same as "terminated" (written into
  `definitions.withdrawal_termination_rule`).
- Closed in v1.6:
  - the CLDN18.2 clinical-evidence question: CLDN18–PDAC has no clinical
    evidence in 26.09;
  - human sign-off: waived by the owner.

## v1.6 corrections (2026-11-25): datasource weights; executor gaps closed

The version stays 1.6. No answer sheet, label or question changed; only
definition text did.

### Facts corrected

- **Datasource weights.** The 26.09 weights are europepmc, expression_atlas
  and impc 0.2; cancer_biomarkers 0.5; three partner-only sources 0.5; all
  others 1. The set had listed only europepmc and expression_atlas.
  - Source: platform-api `conf/application.conf` (dataRelease 26.09) and the
    platform docs' weight table.
  - Check: the harmonic sum with these weights reproduces the API score exactly
    for 110 associations of BRAF, KRAS, TP53 and EGFR that carry impc or
    cancer_biomarkers. With the set's two weights it was off by up to 0.29.
  - Changed in `cldn182_pdac_evidence_types.definitions.main_evidence_rule`
    and `kras_pdac_datasource_contribution.definitions.contribution_rule`.
    Neither answer changes.
- **Datasource → evidence type.** In 26.09 `associationDatasources` returns
  an empty list. The executor therefore put every datasource under "unknown"
  and could not weigh evidence types. The mapping now comes from evidence rows
  (20 datasources, one type each). It confirms that cancer_biomarkers is
  `affected_pathway`.

### Executor (outside the set), fixed

- `rank_datasource_contributions` ranks by weight × datasource score, with
  the raw score and the weight on every row.
  - Before this fix the step failed at execution: the plan's metric
    `datasource_score` was not a field of the rows (trace `v12_run`).
  - Live KRAS–PDAC: cancer_gene_census 0.811 first, then europepmc
    0.996 × 0.2 = 0.199.
- `compare_evidence_types` ranks each evidence type by its share of the
  association score: the sum of its datasources' weight × score / rank²
  terms. The shares add up to the score.
  - It uses the input with the narrowest evidence_type filter, so CLDN18.2
    compares only the three named types.
  - Live: CLDN18.2 gives literature 0.0507 and rna_expression 0.0019
    (answer: literature, unchanged).
  - The same plan run for KRAS gives somatic_mutation 0.493, then literature
    0.030. Raw datatype scores would have put literature first.
- `SOMATIC_DATASOURCES` no longer lists cancer_biomarkers.

Traces: `outputs/executions/v16_weighted_contribution/`.

### Still open (executor)

- The direct association score is not reported next to the indirect one
  (`contribution_rule.score_scope`).
- The genetic adapters read `genetic_association` only, not
  `genetic_literature`.
- Mechanism classification still uses rule v1.
- `discover_targets_per_disease` takes the top 10 per disease (partial
  answers for the kinase and shared-target questions).

## v1.7 (2026-11-27): one name rule; the reviewed disease names are gone

The owner's decision: no exceptions for particular names. The reviewed
disease-name table (`REVIEWED_NAMES` in `slot_planner.py`, from v1.1) is
removed. Every disease, target and drug is now resolved by one rule, in the
planner's lookup and at execution (`resolve_entity`):
- a search hit whose name is the searched English name; if none, a hit that
  lists it as an exact synonym (diseases: ontology exact synonyms only;
  targets: symbol and name synonyms; drugs: synonyms and trade names);
- taken only when exactly one hit matches.

Effect on the names the 18 questions use (live, Open Targets 26.09):

| Question writes | English name the model writes | Node |
|---|---|---|
| PDAC | PDAC / pancreatic ductal adenocarcinoma | MONDO_0005184, as before |
| 非小細胞肺癌 | non-small cell lung cancer | MONDO_0005233, as before |
| 肺癌 | lung carcinoma | MONDO_0005138 (was lung cancer, MONDO_0008903) |
| 胰臟癌 | pancreatic carcinoma (32 of 40 earlier tables) | MONDO_0005192 exocrine pancreatic carcinoma (was PDAC) |
| 胰臟癌 | pancreatic cancer (8 of 40) | none: three hits share the synonym, so it stays unresolved |
| SHP2, FAK | (none or the gene symbol) | PTPN11, PTK2: now also through symbol synonyms |

So 「胰臟癌 = PDAC」 no longer holds. The answer sheets (`required_*`) and
labels do not depend on node IDs and are unchanged. Changed in the set:
- `version` 1.7; `data_snapshot.note` records the rule.
- `research_intent` of the nine questions that write 胰臟癌 but not PDAC:
  PDAC → 胰臟癌.
- `pdac_nsclc_shared_targets` and `kinase_drug_coverage_pdac_vs_lung`,
  `related_targets.rule`: the node comes from the name rule (26.09:
  MONDO_0005192; MONDO_0005233; MONDO_0005138), not a fixed mapping.
- Facts rechecked on MONDO_0005192 (`checked_2026_11_27`; the 11-24 facts
  are kept and marked as the PDAC node):
  - `cldn182_pdac_evidence_types`: CLDN18 association 0.098; weighted shares
    clinical 0.083, literature 0.013, rna_expression 0.002. Of the three
    named types, literature is still the answer.
  - `compare_kras_cldn182_pdac`: KRAS 0.807 (somatic_mutation 0.894,
    genetic_association 0.856 …); CLDN18 0.098.
  - `pdac_genetic_supported_without_clinical_drug`: 180 targets have
    germline scores, so the answer is no longer empty. The executor reads
    `genetic_association` only, so it misses targets with only
    `genetic_literature` on this node.
  - `pdac_score_tractability_filter`: 8 targets above 0.7 (KRAS, TP53, PALB2,
    SMAD4, BRCA2, STK11, CDKN2A, POLD1); 4 with a High/Med-Quality pocket:
    TP53, PALB2, SMAD4, STK11. The answer is no longer empty.
- `pdac_clinical_mechanism_distribution` (unscored): the trial condition
  follows the node the name rule gives, not "PDAC scope".

Still specific to PDAC (outside the set): the executor's approval scope
(`APPROVAL_SCOPES` in `execution/analysis.py`) is written for MONDO_0005184
only. When 胰臟癌 resolves to MONDO_0005192, approval checks use the default
(every ancestor counts).

## Definition change (2026-12-12)

- `pdac_score_tractability_filter`: "已知小分子結合口袋" now counts every
  small-molecule tractability bucket that shows a known binding site on the
  target, not only the predicted High- and Med-Quality Pocket buckets:
  - also counted: Structure with Ligand, High-Quality Ligand, Approved Drug,
    Advanced Clinical, Phase 1 Clinical;
  - still left out: Druggable Family, because membership in a family shows no
    binding site on this target.
- Why: KRAS has an approved small-molecule drug that binds its switch-II
  pocket (sotorasib), but Open Targets gives KRAS no pocket bucket. Blind
  judges in rounds 26–28 called its exclusion wrong.
- The user approved the change on 2026-12-12 ("照你想的修").
- Changed `research_intent`, the planner's filter text
  (`FILTER_MEANINGS`) and `SM_POCKET_LABELS`. The answer sheet's filter
  names did not change.
