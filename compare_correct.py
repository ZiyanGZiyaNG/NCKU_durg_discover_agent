"""Correct, silently wrong, runnable and seconds: old slot runs against new.

Reads outputs/plans/<run>/*.slots.report.json. A question counts as correct
when its plan is runnable (operation rules pass and it compiles) and it
passes its answer sheet; only scored questions count. Silently wrong means
runnable but not correct.

    python compare_correct.py --old slot_v16_grounded3_r1 slot_v16_grounded3_r2 slot_v16_grounded3_r3 \\
        --new slot_v16_prelookup_r1 slot_v16_prelookup_r2 slot_v16_prelookup_r3 --labels no_prelookup prelookup
"""

from __future__ import annotations

import argparse
import json
import unicodedata
from pathlib import Path
from statistics import mean

ROOT = Path(__file__).parent
PLANS = ROOT / "outputs" / "plans"
FIXTURE = ROOT / "tests" / "fixtures" / "planner_acceptance_cases.json"
# The CLDN18.2 answer sheet does not check which evidence types the filter
# keeps, so the three the question names are checked here, as in the runs'
# own scoring.
CLDN_CASE = "cldn182_pdac_evidence_types"
CLDN_TYPES = {"literature", "rna_expression", "somatic_mutation"}


def unscored() -> set[str]:
    cases = json.loads(FIXTURE.read_text(encoding="utf-8"))["cases"]
    return {case["case_id"] for case in cases if case.get("scored") is False}


def cldn_types_ok(plan: dict) -> bool:
    for step in plan["plan_steps"]:
        value = (step.get("filters") or {}).get("evidence_type")
        if isinstance(value, dict) and set(value.get("in", [])) == CLDN_TYPES:
            return True
    return False


def load(run: str, skip: set[str]) -> dict:
    paths = sorted((PLANS / run).glob("*.slots.report.json"))
    if not paths:
        raise SystemExit(f"{run}: no *.slots.report.json under outputs/plans/{run}")
    row = {"questions": 0, "scored": 0, "correct": 0, "silent": 0, "runnable": 0, "seconds": 0.0}
    for path in paths:
        report = json.loads(path.read_text(encoding="utf-8"))
        case = path.name.split(".")[0]
        plan = report.get("final_plan")
        runnable = (
            plan is not None
            and bool((report.get("operation_rules") or {}).get("passed"))
            and not report.get("execution_compile_problems")
        )
        sheet = bool((report.get("plan_acceptance") or {}).get("passed"))
        correct = runnable and sheet and (case != CLDN_CASE or cldn_types_ok(plan))
        row["questions"] += 1
        row["runnable"] += runnable
        row["seconds"] += report.get("total_duration_seconds") or 0.0
        if case not in skip:
            row["scored"] += 1
            row["correct"] += correct
            row["silent"] += runnable and not correct
    return row


def width(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in text)


def pad(text: str, size: int, right: bool = False) -> str:
    gap = " " * max(size - width(text), 0)
    return gap + text if right else text + gap


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--old", nargs="+", required=True, help="old run folder(s) under outputs/plans")
    parser.add_argument("--new", nargs="+", required=True, help="new run folder(s) under outputs/plans")
    parser.add_argument("--labels", nargs=2, default=["old", "new"], metavar=("OLD", "NEW"))
    args = parser.parse_args()

    skip = unscored()
    sides = [[load(run, skip) for run in runs] for runs in (args.old, args.new)]

    def total(rows: list[dict], key: str) -> int:
        return sum(row[key] for row in rows)

    scored, runs = sides[0][0]["scored"], len(sides[0])
    questions = sides[0][0]["questions"]
    lines = [
        (f"correct ({scored} scored x {runs} runs)", [f"{total(s, 'correct')}/{total(s, 'scored')}" for s in sides]),
        ("silently wrong", [str(total(s, "silent")) for s in sides]),
        (f"runnable ({questions} x {runs} runs)", [f"{total(s, 'runnable')}/{total(s, 'questions')}" for s in sides]),
        (f"seconds, {questions} questions (mean)", [f"{mean(row['seconds'] for row in s):.1f}" for s in sides]),
        (f"seconds, {questions} questions (per run)", [" / ".join(f"{row['seconds']:.1f}" for row in s) for s in sides]),
    ]
    first = max(width(name) for name, _ in lines)
    cols = [max(width(args.labels[i]), *(width(cells[i]) for _, cells in lines)) for i in range(2)]
    print(pad("", first) + "".join("   " + pad(args.labels[i], cols[i], right=True) for i in range(2)))
    for name, cells in lines:
        print(pad(name, first) + "".join("   " + pad(cells[i], cols[i], right=True) for i in range(2)))


if __name__ == "__main__":
    main()
