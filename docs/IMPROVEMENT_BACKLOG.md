# Agent 1 Improvement Backlog

## P0 — Collaboration baseline

- Keep this repository and `D:\NCKU_Drug_Discovery` as the canonical source.
- Never commit `.env`, `.venv`, installers, caches, or build dependencies.
- Remove user-specific absolute paths from reusable scripts.
- Split runtime and development dependencies and add a lock.
- Add CI for offline tests.

## P1 — Close the Plan-to-evidence loop

- Done (2026-10-31): the QueryManifestV2 execution compiler (`execution/`) with adapters for all 64 operations.
- Extend operation contracts with executor, schemas, prerequisites, limits, retry, timeout, and cache metadata.
- Implement one adapter interface for all four sources.
- Define bounded collection and completion statuses.
- Finalize `Stage1EvidencePackage`.
- Implement bounded Agent 2 supplemental requests.

### P1 open items after the name lookup (2026-12-11)

Each fix is one general rule, measured with 3 runs per side against no lookup.

- **Table-filling failures.** In 0–2 runs of 54 per round, there is no plan after three attempts, or a path stops short. Lower this rate without per-question rules.
- **The KRAS rank check** says a disease is not in the fetched top 10, but does not give that disease's own score and rank.
- **Withdrawn/terminated drugs.** Only stopped trials are covered, not market withdrawals. The answer ends with counts, not named drugs.
- **The tractability filter** reads small-molecule pockets only, so KRAS, which has approved small-molecule drugs, is dropped.
- **Integrating safety and expression** for named targets depends on the model adding the analysis, about 1 run in 3. An automatic rule was tried on 2026-12-11 and removed: no gain over noise.

## P2 — Evidence persistence

- Add Parquet and DuckDB.
- Preserve per-run snapshots.
- Provide a latest/deduplicated view without deleting history.
- Keep stable fields nullable; do not remove fields per row.
- Preserve source-native schemas linked by shared identifiers.
- Add versioned claim and review-flag taxonomies after approval.

## P3 — Planner reliability

- Route fixed patterns to deterministic manifests.
- Keep model calls bounded by Python.
- Repair upstream structure, then filtering, then ranking.
- Run a representative real-model test of the revised dependency prompt.
- Measure model digest, latency, attempts, tokens, timeouts, and regressions.

## P4 — Scientific validation

- Test known, low-ranked, missing, ambiguous, truncated, and partial-failure cases.
- Test multi-disease, drug-absence, trial-without-results, literature ambiguity, and ChEMBL mapping.
- Separate structural, execution, and scientific acceptance.
- Benchmark volume, storage, query latency, and reruns.