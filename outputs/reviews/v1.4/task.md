# Task: review all 18 answer sheets against their questions

Repository: /Users/ziyangziyang/Dev/ncku-drug-discovery-agent1 (Python at .venv/bin/python).
Set file: tests/fixtures/planner_acceptance_cases.json (v1.3). 18 Chinese questions about pancreatic
cancer (PDAC) drug discovery, data snapshot Open Targets 26.09.

Each question has an **answer sheet**: the `required_*` fields. It lists what a correct research
*plan* for the question must contain (entities, operations, dependencies, sources, safeguards,
filters, ranking, aggregation). A planner's plan is scored against it. The set stores plan
requirements, not retrieved answers.

Your job: for every one of the 18 questions, decide whether its answer sheet is correct for the
question, and if not, give the exact fix.
- Each required item must be something the question actually needs.
- Everything the question needs (that the operation catalog can express) must be required.
- Names must be producible.

Read the BRIEF (path in your instructions). It has the producible vocabulary, the operation catalog,
and all 18 questions with their answer sheets and a mechanical check. You may read the code to
understand an operation (planner_acceptance.py, operation_rules.py, execution/*.py, query_*.py) and
tests/fixtures/planner_acceptance_cases.CHANGELOG.md for decisions.

## Stay independent
Do NOT read: the questions' `expected_slots` (the standard small tables), anything under `outputs/`
(system outputs and earlier reviews), or tests that encode expected plans. Judge the answer sheet
from the question text, the owner's definitions and the operation catalog only.

## Rules (decided by the owner; do not overturn)
1. The question text decides. A requirement the question does not ask for is wrong (over-asking);
   something the question asks for that no requirement captures is missing (under-asking).
   The owner's `definitions` are authoritative too. `research_intent` is the author's note only.
2. Fix facts and definitions only. `internal_holdout` questions may change only for an explicit
   fact or definition reason; prefer flagging over rewriting them, and never change their text.
3. Every required name must be producible (see the producible vocabulary). A name nothing can
   produce makes the sheet impossible to pass.
4. Sources: Open Targets already holds Europe PMC literature (datasource europepmc) and ChEMBL
   clinical records; require a separate source only if the question needs a step that reads it.
5. A numeric threshold must be written in the question.
6. Decisions already made, keep them:
   - rankings are required only when the question asks for an order;
   - the evidence_type filter in compare_kras_cldn182_pdac stays;
   - "Phase 2 or above" = the drug's highest ChEMBL stage in any indication;
   - genetic = germline;
   - rankings by association score use direct scores (that is a planner rule, not an answer-sheet
     item);
   - CLDN18.2 is resolved at gene level (isoform_resolved_to_gene_level);
   - approvals are per molecule (formulation_specific_approval);
   - database approvals need official confirmation;
   - 胰臟癌 means PDAC;
   - the three unscored questions stay unscored until the planner vocabulary is extended. Still
     review their answer sheets.
7. Severity: "defect" = would score a correct plan wrong, or let a wrong plan pass; "nit" = wording,
   unscored fields (allowed_characteristics), or style.

## Output
Write JSON to the OUTPUT path in your instructions and return it as your final message:
```json
{"reviewer": "<label>",
 "cases": [
  {"case_id": "...", "verdict": "correct" | "needs_change",
   "changes": [{"field": "required_safeguards", "new_value": [...], "severity": "defect|nit",
                "why": "...", "confidence": "high|medium|low"}],
   "holdout_ok": "n/a, or why a holdout change is a fact/definition fix",
   "notes": "one or two sentences"}
 ],
 "cross_cutting": ["problems that span questions"]}
```
Give every changed field's full new value. Keep reasoning short. All 18 questions must appear.
