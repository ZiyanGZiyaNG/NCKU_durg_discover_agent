# Agent 1 Handoff

## Purpose

Agent 1 is the project's evidence-acquisition boundary. It plans research, resolves biomedical entities, retrieves evidence through approved sources, validates provenance and completeness, and prepares a Stage 1 package for Agent 2. Agent 2 must not query external sources directly.

## Current status

### Implemented and tested

- Disease-only target discovery and top-N Open Targets ranking.
- Exact disease-target pair lookup using verified IDs.
- Overall and per-datasource association scores.
- Partial underlying Open Targets evidence retrieval.
- Provenance, pagination, truncation, limitations, and expert-review views.
- Query Manifest v1 and plan-first Query Manifest V2.
- Tool-free Natural-language Planner with hidden semantic acceptance.
- Operation contracts, dependency and metric validation, bounded repairs, timeouts, checkpoints, and diagnostic reports.
- Historical Planner regression catalog.
- Slot planner (`plan-query-slots`): the model fills a small table and Python assembles the plan from `OPERATION_TABLE`. This is the route used for the question set.
- Name lookup before the table: named entities are searched in Open Targets. A disease name several diseases share is chosen by data: cancer terms only when the question names a cancer, and terms with less of the asked data left out.
- Execution of the advisor's 18 questions end to end (`run_full_set.py --questions advisor`), with blind AI comparison of two versions (`compare_outputs.py`).

Offline baseline on 2026-12-11: **653 tests passed** (150 on 2026-09-15).

### Experimental

- Real-model Qwen/Ollama planning and local repair. Slot-planner runs use NVIDIA NIM `nvidia/nemotron-3.5-super-vl-120b-a12b` (see `docs/MODEL_CONFIGURATION.md`).
- `plan-query-staged`.
- Resume-from-report repair.

### Designed but incomplete

- `plan-query` support for the execution compiler: the slot planner's plans carry their inputs and compile, but `plan-query`, where the model writes the whole manifest, does not yet emit `inputs` references.
- Offline tests for the Europe PMC and ClinicalTrials.gov query modules, and a production-ready ChEMBL adapter (`query_chembl.py` is partial/legacy).
- Per-source bounded collection policies.
- Final `Stage1EvidencePackage`.
- Agent 2 `EvidenceRequest` supplemental retrieval.
- Parquet/DuckDB persistence and structured claims/review flags.

## Non-negotiable boundaries

- The LLM cannot verify or invent entity IDs.
- Open Targets scores are not probabilities of causality, efficacy, or success.
- Missing or incomplete retrieval is not negative evidence.
- Raw facts, deterministic derivations, and model interpretation remain separate.
- Preserve identifiers, sources, time, pagination, truncation, and failures.
- Do not add numerical confidence before team approval.
- Unknown operations remain blocked until human approval.
- Do not add case-specific rules merely to pass one acceptance example.

## Contributor workflow

1. Install dependencies and copy `.env.example` to `.env`.
2. Run `python -m pytest -q -p no:cacheprovider`.
3. Read `PROJECT_STATUS.md` and all files in `docs/`.
4. Select one backlog item with explicit acceptance criteria.
5. Add offline regression tests before costly model runs.
6. Record runtime, attempts, tool calls, timeouts, record counts, and artifacts without committing credentials.