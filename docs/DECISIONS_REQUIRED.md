# Decisions Required from the Research Team

Engineering contributors must not silently decide these items.

## Evidence collection

- Record, page, byte, and time limits per source.
- Required first-round versus supplemental evidence.
- Maximum Agent 2 supplemental requests.
- Source priorities and partial-failure behavior.
- Scientific sufficiency for Stage 1 completion.

## Interpretation

- Approved claim and review-flag taxonomy.
- Taxonomy versioning.
- Evidence-quality weights.
- Whether numerical confidence is needed and its calculation.
- Rules for conflicts, missing evidence, negative findings, and expert escalation.

## Target and drug analysis

- Selection thresholds beyond the initial top 10.
- How association and translational/drug support are combined.
- Definitions of tractability, clinical maturity, selectivity, and acceptable ADMET evidence.
- Sources required for approval claims.
- Approve or replace the provisional `provisional_v0` translation layers
  (`execution/analysis.py`): `translational_support` means at least one known-drug
  record or at least one tractability assessment with value true; `undetermined`
  means a required evidence source is missing for the target; otherwise
  `disease_association_only`. No thresholds or scores are applied.
- Whether `retrieve_target_drugs` must also query ChEMBL. The planner lists
  `chembl` as a source, but the adapter currently queries Open Targets only.
  - `tractability_score` (registered ranking metric): define it, or map it to `tractable_bucket_count`. Until then rank_targets refuses it.

## Raised by the P1 question set (2026-12-11)

- **Which disease node a question means.** The lookup now picks a node by
  data: when 胰臟癌 is asked, the choice is among malignant pancreatic neoplasm,
  exocrine pancreatic carcinoma and PDAC. The node changes some answers. For
  the mechanism question, chemotherapy comes first on one node and targeted
  small molecules on the other. Confirm or override the data-based choice.
- **Approval on a broader term.** Whether an approval recorded on a broader
  term (e.g. "neoplasm") counts for the asked disease is decided only inside a
  reviewed scope. `APPROVAL_SCOPES` (`execution/analysis.py`) has one, for
  PDAC. A general rule is needed.
- **The unit for chemotherapy combinations.** `mechanism_priority_v1` counts
  drugs, one category per drug. A regimen count was tried and removed. Drug
  and regimen counts disagree on which class leads, so the unit needs
  deciding.
- **Withdrawn versus terminated.** The withdrawn/terminated question is
  answered from stopped trials. Decide whether market withdrawals must be
  included, and from which source.

## Data governance

- Required source release/API/schema metadata.
- Snapshot retention and deduplication.
- Redistribution and licensing rules.
- Public-repository policy for raw records and model diagnostics.
- Retention of prompts, model output, and expert annotations.

## Recommended defaults pending approval

- Partition evidence by datasource and run.
- Preserve immutable snapshots plus a latest/deduplicated view.
- Keep nulls in stable schemas.
- Preserve source-native records under common metadata.
- Use structured claims without numerical confidence in v1.
- Treat live exploration as informal until Agent 1 validation promotes it.