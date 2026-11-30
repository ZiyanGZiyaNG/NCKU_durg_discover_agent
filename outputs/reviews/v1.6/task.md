# Task: final whole-case review of the acceptance set (v1.5)

Repository: /Users/ziyangziyang/Dev/ncku-drug-discovery-agent1 (Python at .venv/bin/python).
Set file: tests/fixtures/planner_acceptance_cases.json (v1.5). 18 Chinese questions about pancreatic
cancer (PDAC) drug discovery; data snapshot Open Targets 26.09, query date 2026-11-23.

The owner wants this file to be correct. Human sign-off has been waived: the reviewers' and the
assistant's judgment is the acceptance. So this is the last check before the file is final.

Earlier rounds reviewed the answer sheets (`required_*`) against the question text. This round
reviews EVERYTHING in each case, as stored:
- `question`: clear, answerable, one reading; any number the answer depends on is written in it.
- `definitions`: correct facts, consistent with the question and the answer sheet, no contradiction
  with another case's definition.
- answer sheet (`required_*`): what a correct research plan must contain, no more, no less.
- `expected_slots` (the label / small table): must express what the question asks, no more, no less,
  and must agree with the answer sheet and the definitions. The brief shows the plan each label
  builds and whether it passes its own answer sheet.
- `research_intent`, `allowed_characteristics`, `scored` / `not_scored_reason`, `evaluation_set`:
  consistent with the rest; no stale text (for example text that still says human review is needed).
- top-level metadata (`version`, `data_snapshot`).
- facts written anywhere in the file (IDs, drug names, thresholds, counts, tissue numbers).

Read the BRIEF (path in your instructions). It has the producible vocabulary, the operation catalog,
the slot vocabulary, all 18 cases as stored, a mechanical check and a label check. The CHANGELOG
(tests/fixtures/planner_acceptance_cases.CHANGELOG.md) records every earlier decision and why.

## Stay independent
Do NOT read anything under `outputs/` (system outputs and earlier reviews). Judge from the question,
the definitions, the catalog and the facts.

## Rules (decided by the owner; do not overturn)
1. The question text decides. The owner's `definitions` are authoritative. `research_intent` is a note.
2. `internal_holdout` questions change only for an explicit fact or definition reason; never change
   their question text.
3. Every required name must be producible; labels may only use the slot vocabulary.
4. A numeric threshold must be written in the question.
5. Sources: Open Targets already holds Europe PMC literature and ChEMBL clinical records; require a
   separate source only if the question needs a step that reads it.
6. Safeguards: list only those the question's claims depend on, plus `missing_not_negative` wherever an
   absence is part of the answer. Contract safeguards are not copied (operation_rules already enforces
   them on every plan).
7. Dependency edges: main chain only (not every input of a multi-input step).
8. Rankings are required only when the question asks for an order. Rankings by association score use
   direct scores (a planner rule, not an answer-sheet item).
9. Decided definitions: genetic = germline; "Phase 2 or above" = the drug's highest ChEMBL stage in any
   indication; 胰臟癌 = PDAC; CLDN18.2 is resolved at gene level; approvals are per product
   (formulation_specific_approval) and database approvals need official confirmation; the
   evidence_type filter in compare_kras_cldn182_pdac stays; first-in-class threshold ≥ 0.5;
   kinase coverage uses all associated targets; "in clinical development" = active trials only;
   「現有藥物」 = any drug with a clinical-stage record for the target; the withdrawal/termination rule.
10. The three unscored questions stay unscored (the owner declined the planner vocabulary extension).
    Still review their text, definitions and answer sheets; their `not_scored_reason` must be accurate.
11. Severity: "defect" = would score a correct plan wrong, let a wrong plan pass, or states a wrong
    fact; "nit" = wording or unscored fields. Do not report a point the CHANGELOG already decided
    unless you show a fact that makes the decision wrong.

## Output
Write JSON to the OUTPUT path in your instructions and return it as your final message:
```json
{"reviewer": "<label>",
 "findings": [
  {"case_id": "... or 'top_level'", "field": "e.g. definitions.related_targets.rule",
   "severity": "defect|nit", "problem": "...",
   "fix": {"field": "...", "new_value": <full new value>},
   "holdout_ok": "n/a, or why a holdout change is a fact/definition fix",
   "evidence": "what you checked (code, API, the question text)", "confidence": "high|medium|low"}
 ],
 "cases_ok": ["case ids with nothing to report"],
 "notes": "anything else, short"}
```
Every one of the 18 case ids must appear either in a finding or in `cases_ok`. Keep reasoning short.
Give the full new value of every field you change.

## You may verify (reviewers that can run code)
- Build a label's plan and check it:
  `from slot_planner import assemble_plan, expected_slots, check_assembled_plan` and
  `from planner_acceptance import load_acceptance_cases`; then
  `plan, _ = assemble_plan(case.question, expected_slots(case)); check_assembled_plan(plan, case)`.
  Load a modified case with `PlannerAcceptanceCase.model_validate(dict)` to test a proposed fix.
- Check facts against the live sources: Open Targets GraphQL (https://api.platform.opentargets.org/api/v4/graphql),
  openFDA, ClinicalTrials.gov, GTEx, HPA. Say which release you saw.
- Do not edit repository files. Work in the scratch folder given in your instructions.
