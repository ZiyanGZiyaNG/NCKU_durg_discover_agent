# Current Problems and Recommended Solutions

## 1. Natural-language plans are only partly executable

**Current state:** An execution compiler now exists (`execution/`). Approved plans are checked before any retrieval (operation approved, adapter exists, filter/ranking fields exist, required data is provided by an earlier step), compiled to an ordered tool-call list (`python -m execution PLAN.json --dry-run`), and run with typed output. Entity resolution and step-to-step data flow work. Adapters cover all 64 operations, and all 18 acceptance cases have every required operation implemented. The slot planner assembles `inputs` and `depends_on` from `OPERATION_TABLE`, so its plans compile. On the advisor's 18 questions (2026-12-11), all 54 lookup runs planned and executed. In recent rounds, 0–2 runs of 54 end with no plan because the model filled the table wrongly (see problem 4). `plan-query`, where the model writes the whole manifest, still does not emit `inputs` references.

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

**Known limits, carried forward.** Updated 2026-12-11 after the name-lookup work; the details are in `PROJECT_STATUS.md`, "Names looked up first".

- **Reading errors.** In 0–2 runs of 54 per round, the model still fills the table wrongly: either no valid table after three attempts, or a path stopped short (disease → target, where disease → target → drug was asked). The question it happens on changes from round to round. The checks match words, and they were written while looking at these 18 questions, so these numbers do not measure new questions.
- **胰臟癌 lookup.** This is solved with the name lookup on (the default): 0 of 54 runs stopped at the resolve step, against 5 of 54 without it. The disease node is chosen by data, not by a fixed table. The rules: a name the question writes (PDAC) wins; terms outside "cancer" are left out; a term with less of the asked data is left out; the model picks among what is left. Which node is right for which question stays a research-team decision. Approval scope for broader terms is reviewed only for PDAC (`APPROVAL_SCOPES`).
- **Formerly unscored questions.**
  - `pdac_clinical_mechanism_distribution` now runs `mechanism_priority_v1` (one category per drug) and the `clinical_development` rule: active trial statuses, and experimental-arm drugs on the trial path. Judges call its answer complete. Chemotherapy combinations are still counted drug by drug.
  - `pdac_withdrawn_terminated_drugs` fetches the stopped trials the question names and sorts them by reason. It still covers trials only, not market withdrawals.
  - `shp2_fak_safety_expression` puts safety and expression side by side only when the model adds the integrating analysis, about 1 run in 3.
- **Quality is judged by AI comparison.** Two versions (lookup and no lookup) run the 18 questions 3 times each, and a blind Opus judge compares the pairs. Outages are counted first. On 2026-12-11, lookup won 12 pairs (11 clear) and lost 1 slight. Judged "answers the question": 33 of 36 against 23 of 36.
- **External outages.** ChEMBL returned HTTP 500 for mechanism and molecule calls on several days. Runs hit by an outage are re-executed or held out before a comparison.
- **Wall time.** With the lookup, the 18 questions take 204–300 s to plan and execute, against 86–269 s without. NIM latency varies from run to run, and stages after P1 will add to the 10-minute budget.

## 5. Planner acceptance is not scientific acceptance

**Current state:** Validators can prove schema, operation, dependency, filter, ranking, and safeguard compliance. They cannot prove biomedical adequacy.

**Solution:** Keep three gates: structural validation, execution validation, and domain-expert scientific review.

**Progress (2026-12-17):** Correctness is measured against reference answers from sources a question does not read (`reference_check.py`, `tests/fixtures/reference_answers_v1.json`: FDA labels, the TCGA PDAC study). Data coverage is flagged separately (`scientific_check.py`), and items with no reference are left to experts. The reference check found two interpretation errors in the runs of 2026-12-07 (olaparib's pancreatic approval with no BRCA condition, and KRAS drugs with no G12C mechanism). Both are fixed in the runs of 2026-12-13/15. Across the 18-question set, 9 questions have 13 assertions; after the therapeutic-target rule of 2026-12-17 all 13 agree in 3 of 3 runs (before it, `pdac_known_targets` missed EGFR and PARP1). The other 9 questions have no independent reference and wait for expert definitions. See PROJECT_STATUS.md, "P2: scientific acceptance".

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