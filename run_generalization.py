"""Run questions outside the test set through the slot planner, and optionally
execute the plans that compile.

The questions (tests/fixtures/generalization_questions_v1.json) keep the shape
of a test question and change the disease, target, drug or wording. Their
expected_slots are swapped labels, not reviewed answer sheets: a mismatch is a
reading to inspect, not a verdict.

    python run_generalization.py --output outputs/plans/generalization_v1
    python run_generalization.py --output outputs/plans/generalization_v1 --execute-only
"""

from __future__ import annotations

import argparse
import json
import time
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

from slot_planner import QuerySlots, SlotPlanner, check_assembled_plan, evaluate_slots

QUESTIONS = Path(__file__).parent / "tests" / "fixtures" / "generalization_questions_v1.json"


def plan_all(cases: list[dict], output: Path, attempts: int) -> list[dict]:
    planner = SlotPlanner()
    rows = []
    for case in cases:
        started = time.monotonic()
        report = planner.run_with_report(
            case["question"],
            checkpoint_path=output / f"{case['id']}.slots.report.json",
            max_attempts=attempts,
        )
        plan = report.final_plan
        rules = compile_problems = None
        if plan is not None:
            rules, compile_problems, _ = check_assembled_plan(plan, None)
        label = evaluate_slots(QuerySlots.model_validate(case["expected_slots"]), report.slots) if report.slots else None
        row = {
            "id": case["id"],
            "probe": case["probe"],
            "seconds": round(time.monotonic() - started, 2),
            "model_calls": len(report.attempts),
            "has_plan": plan is not None,
            "operation_rules": None if rules is None else rules.passed,
            "compiles": None if compile_problems is None else not compile_problems,
            "label_match": None if label is None else label.passed,
            "label_missing": [] if label is None else label.missing,
            "label_unexpected": [] if label is None else label.unexpected,
            "entities": [
                {"mention": e.mention, "status": e.status, "id": e.entity_id, "tried": e.tried}
                for e in report.entity_lookups
            ],
            "errors": report.errors,
            "last_attempt_errors": report.attempts[-1].errors if report.attempts else [],
        }
        rows.append(row)
        print(json.dumps(row, ensure_ascii=False), flush=True)
    return rows


def execute_all(output: Path) -> None:
    from execution.compiler import PlanRefusedError, run_plan
    from schemas import QueryManifestV2

    for path in sorted(output.glob("*.slots.report.json")):
        case_id = path.name.split(".")[0]
        report = json.loads(path.read_text(encoding="utf-8"))
        if report.get("final_plan") is None:
            continue
        plan = QueryManifestV2.model_validate(report["final_plan"])
        started = time.monotonic()
        try:
            results = [r.model_dump(mode="json") for r in run_plan(plan)]
            refused = None
        except PlanRefusedError as exc:
            results, refused = [], str(exc)
        except Exception as exc:  # keep the batch going; record the failure
            results, refused = [], f"{type(exc).__name__}: {exc}"
        record = {
            "id": case_id,
            "seconds": round(time.monotonic() - started, 1),
            "refused_or_crashed": refused,
            "steps": [
                {k: r.get(k) for k in ("step_id", "operation", "status", "total_count", "fetched_count", "error")}
                for r in results
            ],
            "results": results,
        }
        (output / f"{case_id}.execution.json").write_text(
            json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(json.dumps({k: record[k] for k in ("id", "seconds", "refused_or_crashed", "steps")}, ensure_ascii=False), flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True)
    parser.add_argument("--cases", nargs="+", help="question ids (default: all)")
    parser.add_argument("--attempts", type=int, default=3)
    parser.add_argument("--execute", action="store_true", help="also execute the plans that compile")
    parser.add_argument("--execute-only", action="store_true", help="execute plans already in --output")
    args = parser.parse_args()
    load_dotenv()

    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    data = json.loads(QUESTIONS.read_text(encoding="utf-8"))
    cases = [c for c in data["cases"] if not args.cases or c["id"] in args.cases]
    if not args.execute_only:
        rows = plan_all(cases, output, args.attempts)
        (output / "summary.json").write_text(
            json.dumps(
                {"questions_version": data["version"], "generated_at": datetime.now(timezone.utc).isoformat(), "runs": rows},
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
    if args.execute or args.execute_only:
        execute_all(output)


if __name__ == "__main__":
    main()
