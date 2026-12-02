# Current Problems and Recommended Solutions

## 1. Natural-language plans are only partly executable

**Current state:** An execution compiler now exists (`execution/`). Approved plans are checked before any retrieval (operation approved, adapter exists, filter/ranking fields exist, required data is provided by an earlier step), compiled to an ordered tool-call list (`python -m execution PLAN.json --dry-run`), and run with typed output. Entity resolution and step-to-step data flow work. Adapters cover all 64 operations, and all 18 acceptance cases have every required operation implemented (a static check that adapters exist, not proof that the Planner produces a runnable plan). The Planner does not yet emit `inputs` references.

**Solution:** Add adapters by capability, only when the Planner proposes an operation that needs one (generic, not drug- or disease-specific), and update the Planner examples to emit `inputs` references.

**Done when:** Every acceptance case compiles to tool calls or is refused with a clear reason, and the adapter set covers the operations the Planner actually proposes.

## 2. Source support is uneven

**Current state:** Open Targets is the most developed source. ChEMBL is partial/legacy; Europe PMC and ClinicalTrials.gov do not yet have production-level adapters.

**Solution:** Use one adapter interface with source-native payloads and a common metadata envelope. Every adapter must implement validation, pagination, timeout, retry, truncation, provenance, and explicit completion status.

## 3. Collection limits are not scientifically finalized

**Current state:** Planned execution can stop at `collection_policy_not_configured`.

**Solution:** The research team defines record, page, byte, and time limits per source. Engineering encodes them as versioned policies.

**Important:** `no_records`, `partial_timeout`, and `partial_truncated` are different states. None automatically proves absence of evidence.

## 4. Real-model planning was slow and variable (P1, closed 2026-12-01)

**Was:** `plan-query`, where the model writes the whole `QueryManifestV2`, took minutes per question, timed out and wrote wrong dependencies. On question set v1.7 it took 3,871 s for the 18 questions (up to 451 s for one) and 12 of 18 plans could run (`plan_query_v17_once` + `_b`, 2026-11-27).

**Solution in use:** the slot planner (`plan-query-slots`, `slot_planner.py`). The model fills a small table: entities, paths between entity types, and the conditions the question states. Python assembles the Plan from `OPERATION_TABLE`, so steps, `depends_on`, inputs, sources and safeguards come from the table, not the model. Checks on the table and on its match with the question's wording go back to the model as fix-ups, up to three attempts. Every attempt is recorded in `outputs/plans/<run>/*.slots.report.json`.

**Done when:** three runs of all 18 questions of set v1.7, Plan only, NIM `nvidia/nemotron-3.5-super-vl-120b-a12b`, meet every row below. Measured on `slot_v17_labels_r1`–`r3` (2026-11-27), the runs recorded for the code in `8b4dea6`:

| Criterion | Threshold | Measured |
|---|---|---|
| Seconds per question | ≤ 60 | longest 45.6 |
| Seconds per run of 18 | ≤ 420 | 299 / 262 / 386 |
| Timeouts or crashes | 0 | 0 of 54 |
| Missing dependencies in scored plans | 0 | 0 of 45 |
| Correct (15 scored × 3) | ≥ 42 | 43 |
| Silently wrong (runs, but wrong) | ≤ 1 | 1 |
| Plans that cannot run | each has a recorded reason | 4 of 54, all with a reason |

All rows are met, so P1 is closed. The thresholds were set from these runs: they record the level reached, not a target fixed beforehand. They are the floor for later changes: a change to the slot planner meets them on three runs before it is kept.

**Known limits, carried forward (not P1):**

- **Reading errors.** About one plan in 45 reads the question wrongly and still runs (`pdac_drugs_other_cancers` without `cancer_only`), and about one ends with no valid table after three attempts (`compare_kras_cldn182_pdac`). The checks match words, and they were written while looking at these 18 questions, so these numbers do not measure new questions. This belongs to phase 2 (quality): for example, showing the assembled steps to the researcher before execution.
- **胰臟癌 lookup.** About three lookups in four resolve to one ID; the rest are ambiguous, and execution stops at the resolve step. Which node it reaches depends on the English name the model writes (MONDO_0005192 exocrine pancreatic carcinoma, or PDAC). The research team decides which node it should mean.
- **Unscored questions.** `pdac_clinical_mechanism_distribution` was refused at compile time because trial interventions carried drug names only. Since 2026-12-02 the names are resolved to drug IDs and the chain runs, but its answer does not yet follow the question set's rules: the executor still classifies by `mechanism_category_rules_v1` instead of `mechanism_priority_v1`, and the `clinical_development` rule (trial status, experimental arm only) is not applied (problem 1). `pdac_withdrawn_terminated_drugs` and `shp2_fak_safety_expression` are not scored.
- **NIM latency** varies from run to run. Part of any difference in seconds between two versions can come from NIM.

## 5. Planner acceptance is not scientific acceptance

**Current state:** Validators can prove schema, operation, dependency, filter, ranking, and safeguard compliance. They cannot prove biomedical adequacy.

**Solution:** Keep three gates: structural validation, execution validation, and domain-expert scientific review.

## 6. Output is still mostly standalone JSON

**Problem:** Cross-run analysis, deduplication, and selective agent queries are awkward.

**Solution:** Introduce Parquet plus DuckDB. Preserve immutable run snapshots, source-native schemas, run metadata, and a latest/deduplicated view. Store structured claims and review flags separately from raw evidence.

## 7. Dependencies are not fully reproducible

**Current state:** Most dependencies use minimum versions rather than exact versions. `pytest` is not in the runtime requirements.

**Solution:** Separate runtime and development dependencies, define supported Python versions, and generate a reviewed lock file. Record Ollama version and model digest for real-model results.

## 8. Some scripts and examples contain local absolute paths

**Problem:** Another computer may not use drive D or the same user directory.

**Solution:** Resolve paths relative to the repository or CLI arguments. Treat absolute-path examples as local examples, not required layout.

## 9. Public-repository data governance remains open

**Problem:** Raw records, model prompts, diagnostics, and external datasets may have source-specific licensing or privacy considerations.

**Solution:** The research team approves a publication policy before adding new raw datasets. Never commit API keys, `.env`, credentials, private prompts, or restricted records.