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
- **The KRAS rank check** — done 2026-12-11: a disease outside the fetched top list gets its own score, its rank among all the target's diseases and its gap to the top (`own_position`).
- **Withdrawn/terminated drugs.** Only stopped trials are covered, not market withdrawals. Since 2026-12-11 the answer names the drugs under each stop reason (`drugs_by_category`).
- **The tractability filter** — decided 2026-12-12: "known small-molecule binding pocket" counts every SM bucket that shows a known binding site (pockets, ligand structures, high-quality ligands, clinical or approved SM drugs), not Druggable Family. KRAS is kept. Each judged target shows its buckets (`judged`).
- **Approval on a broader term** — done 2026-12-12: an approving reviewed label row on a subtype of the asked disease gives approved_with_conditions with the subtype named (olaparib, erlotinib on "pancreatic cancer").
- **first_in_class, repurposing, market withdrawals** — done 2026-12-12: with no number stated first_in_class keeps every target with evidence and no drug; repurposing is ordered and splits new-use drugs from `already_tested_here` (including drugs recorded on broader terms of the same name); withdrawn drugs now include Open Targets `drugWarnings` of type Withdrawn (`market_withdrawals`).
- **Salt forms** — done 2026-12-15: a salt asked for directly (afatinib dimaleate) reads its parent's indications, so the salt and the parent get one approval answer (5 of 288 phase-2 rows changed). Still open: the lists show a salt and its parent as two drugs (29 pairs in 174 drugs on the phase-2 question).
- **Approval "unknown" on a generic "neoplasm" row** — open, not fixable by data alone: ChEMBL records a generic "neoplasm" approval for drugs such as sotorasib and afatinib (an artifact), and for tumor-agnostic drugs (a real approval). Both look the same, so the check stays "unknown" unless a reviewed label decides. 243 of 255 drugs on the phase-2 question are in this state.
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