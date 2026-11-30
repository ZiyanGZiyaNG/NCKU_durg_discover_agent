# Task: make the acceptance set correct

Repository: /Users/ziyangziyang/Dev/ncku-drug-discovery-agent1 (Python venv at .venv/bin/python).
Set file: tests/fixtures/planner_acceptance_cases.json (v1.2, 18 questions, Chinese questions about
pancreatic cancer drug discovery; data snapshot Open Targets 26.09).

Each question has two halves that must agree with each other AND with the question text:
- the answer sheet: `required_*` fields (operations, dependencies, sources, safeguards, filters,
  ranking, aggregation). A plan is scored against it by `planner_acceptance.evaluate_plan`.
- the label: `expected_slots`, the standard "small table" a model should fill. The slot planner
  (`slot_planner.assemble_plan`) turns a small table into a plan, using only the operation table.

Nine questions agree (label plan passes its own answer sheet). Nine do not. Your job: for each of
the nine, decide what is wrong and give the exact fix, so that afterwards the set is correct.

Read first: the briefing file BRIEF (path given in your instructions) — operation catalog, slot
vocabulary, the nine failing questions with their check results, and the nine consistent ones for
conventions. Also read tests/fixtures/planner_acceptance_cases.CHANGELOG.md (rules, audit facts,
decisions already made).

## Rules (decided by the project owner; do not overturn)
1. The question text decides. If the answer sheet or label asks for something the question does not
   ask, that requirement is wrong. If the question asks for something neither half captures, the
   halves are wrong.
2. Fix facts and definitions only. Never change a standard answer to match what a system produced.
   `internal_holdout` questions may change only for a fact or definition reason, stated explicitly.
   Changing a holdout question's text is a last resort.
3. The set stores plan requirements, not retrieved answers.
4. A label may use only the slot vocabulary (section B of the brief). An operation whose role is
   NONE cannot appear in a label. If a question genuinely needs such an operation, say so: the fix
   is then "extend the planner vocabulary" (describe the smallest addition: which operation gets
   which role) — or, if that is not justified, say how the set should mark the question meanwhile.
5. A numeric threshold must be written in the question; the project has not defined "strong".
6. Sources: Open Targets aggregates Europe PMC literature (datasource `europepmc`) and ChEMBL
   clinical records (`clinical_precedence`, drug stages). Judge whether the question really needs a
   *separate* source (e.g. ClinicalTrials.gov, Europe PMC) or whether the answer sheet over-asks.
7. Decisions already made, keep them: the `evidence_type` filter in `compare_kras_cldn182_pdac` is
   kept (2026-11-22); the SHP2/FAK expression metric is HPA tissue specificity + GTEx median TPM;
   the mechanism-distribution question uses the priority rule in its `definitions`; "Phase 2 or
   above" = the drug's highest stage in any indication >= Phase 2; genetic = germline.
8. Filter names in `required_filters` must be names a plan can actually carry (a filter key that a
   step's operation supports, or a FILTER_RULES name). A name nothing can produce is a defect.

## You may verify proposals (read-only)
Do NOT edit any repository file. You may run Python that only reads, for example:

```python
import json, copy
from planner_acceptance import PlannerAcceptanceCase
from slot_planner import QuerySlots, assemble_plan, check_assembled_plan
raw = json.load(open("tests/fixtures/planner_acceptance_cases.json"))
case = copy.deepcopy(next(c for c in raw["cases"] if c["case_id"] == "CASE_ID"))
# ... apply your proposed edit to `case` in memory ...
case = PlannerAcceptanceCase.model_validate(case)
plan = assemble_plan(case.question, QuerySlots.model_validate(case.expected_slots))[0]
rules, compile_problems, rubric = check_assembled_plan(plan, case)
print(rubric.passed, rules.passed, compile_problems, {k: v for k, v in rubric.model_dump().items() if k.startswith("missing") and v})
```
Run it from the repository root with `.venv/bin/python`. A proposal that verifies is worth more.

## Output
Write your result as JSON to the OUTPUT path given in your instructions, and also return it as your
final message. Shape:

```json
{"reviewer": "<your label>",
 "cases": [
  {"case_id": "...",
   "diagnosis": "what is wrong, one or two sentences",
   "wrong_side": ["answer_sheet" | "expected_slots" | "question_text" | "vocabulary" | "definitions"],
   "edits": [{"field": "required_sources", "new_value": [...], "why": "..."}],
   "vocabulary_change": "none, or the smallest planner change needed",
   "holdout_ok": "n/a for development; for holdout: why the change is a fact/definition fix",
   "verified": "ran check: passed / failed (what is still missing) / not run",
   "confidence": "high | medium | low"}
 ],
 "other_problems": ["anything else wrong in the set, brief, with case_id"]}
```
Be concrete: every edit must be a field and its full new value. Keep reasoning short.
