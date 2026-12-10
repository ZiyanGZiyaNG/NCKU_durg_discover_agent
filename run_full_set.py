"""Plan and execute every question of the acceptance set, timed as one set.

Each question is planned with the slot planner and, when its plan compiles,
executed; questions run side by side (--workers). The wall time of the whole
set is what the 10-minute budget is measured on. By default the question's
names are looked up before the table (--names-first, SLOT_NAMES_FIRST) and
their Open Targets profiles are given to the model (--profiles,
SLOT_ENTITY_PROFILES); either can be turned off to compare.

    python run_full_set.py --output outputs/plans/fullset_r1
    python run_full_set.py --output outputs/plans/fullset_off_r1 --names-first off --profiles off
"""

from __future__ import annotations

import argparse
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

FIXTURE = Path(__file__).parent / "tests" / "fixtures" / "planner_acceptance_cases.json"
# Questions beyond the test set: other diseases, targets, drugs and wording.
# They have no answer sheet, so they are planned and executed but not scored.
GENERAL = Path(__file__).parent / "tests" / "fixtures" / "generalization_questions_v1.json"
# The advisor's question set, worded as the advisor wrote it. A question worded
# as in the test set keeps its answer sheet; a reworded one is not scored.
ADVISOR = Path(__file__).parent / "tests" / "fixtures" / "advisor_question_set_v1.json"


class Question:
    def __init__(self, case_id: str, question: str, scored: bool, acceptance_case=None):
        self.case_id, self.question, self.scored = case_id, question, scored
        self.acceptance_case = acceptance_case


def load_questions(which: str) -> list[Question]:
    if which == "test":
        from planner_acceptance import load_acceptance_cases

        return [Question(c.case_id, c.question, c.scored, c) for c in load_acceptance_cases(FIXTURE)]
    if which == "advisor":
        from planner_acceptance import load_acceptance_cases

        sheets = {c.case_id: c for c in load_acceptance_cases(FIXTURE)}
        questions = []
        for c in json.loads(ADVISOR.read_text(encoding="utf-8"))["cases"]:
            sheet = sheets[c["id"]] if c["same_as_test_set"] else None
            questions.append(Question(c["id"], c["question"], bool(sheet and sheet.scored), sheet))
        return questions
    cases = json.loads(GENERAL.read_text(encoding="utf-8"))["cases"]
    return [Question(c["id"], c["question"], False) for c in cases]


def run_one(case, output: Path, attempts: int, execute: bool) -> dict:
    from execution.compiler import PlanRefusedError, run_plan
    from slot_planner import SlotPlanner

    started = time.monotonic()
    report = SlotPlanner().run_with_report(
        case.question,
        acceptance_case=case.acceptance_case,
        checkpoint_path=output / f"{case.case_id}.slots.report.json",
        max_attempts=attempts,
    )
    plan_seconds = time.monotonic() - started
    plan = report.final_plan
    runnable = (
        plan is not None
        and report.operation_rules is not None
        and report.operation_rules.passed
        and not report.execution_compile_problems
    )
    row = {
        "id": case.case_id,
        "scored": case.scored,
        "plan_seconds": round(plan_seconds, 1),
        "names_first_seconds": (
            round(report.names_first.duration_seconds + (report.names_first.lookup_seconds or 0), 1)
            if report.names_first else None
        ),
        "model_calls": len(report.attempts) + (1 if report.names_first else 0),
        "runnable": runnable,
        "answer_sheet": bool(report.plan_acceptance and report.plan_acceptance.passed),
        "entities": {
            lookup.mention: lookup.entity_id or lookup.status for lookup in report.entity_lookups
        },
        "errors": report.errors,
    }
    if execute and runnable:
        exec_started = time.monotonic()
        try:
            results = [r.model_dump(mode="json") for r in run_plan(plan)]
            refused = None
        except PlanRefusedError as exc:
            results, refused = [], str(exc)
        except Exception as exc:  # keep the set going; record the failure
            results, refused = [], f"{type(exc).__name__}: {exc}"
        exec_seconds = time.monotonic() - exec_started
        record = {
            "id": case.case_id,
            "seconds": round(exec_seconds, 1),
            "refused_or_crashed": refused,
            "steps": [
                {k: r.get(k) for k in ("step_id", "operation", "status", "total_count", "fetched_count", "error")}
                for r in results
            ],
            "results": results,
        }
        (output / f"{case.case_id}.execution.json").write_text(
            json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        row["exec_seconds"] = round(exec_seconds, 1)
        row["step_status"] = [r["status"] for r in record["steps"]]
        row["refused_or_crashed"] = refused
    row["total_seconds"] = round(time.monotonic() - started, 1)
    return row


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--output", required=True)
    parser.add_argument("--names-first", choices=["on", "off"], default="on")
    parser.add_argument("--questions", choices=["test", "general", "advisor"], default="test")
    parser.add_argument("--profiles", choices=["on", "off"], default="on",
                        help="describe the found entities before the table (needs --names-first on)")
    parser.add_argument("--shared-name-choice", choices=["on", "off"], default="on",
                        help="let the model pick among the diseases a name can mean, with their data (SLOT_SHARED_NAME_CHOICE)")
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--attempts", type=int, default=3)
    parser.add_argument("--cases", nargs="+", help="case ids (default: all)")
    parser.add_argument("--plan-only", action="store_true")
    args = parser.parse_args()
    load_dotenv()
    os.environ["SLOT_NAMES_FIRST"] = args.names_first
    os.environ["SLOT_ENTITY_PROFILES"] = args.profiles
    os.environ["SLOT_SHARED_NAME_CHOICE"] = args.shared_name_choice

    from planner_acceptance import load_acceptance_set_info
    from slot_planner import configured_model_label

    cases = [c for c in load_questions(args.questions) if not args.cases or c.case_id in args.cases]
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    summary = {
        "model": configured_model_label(),
        "names_first": args.names_first,
        "questions": args.questions,
        "profiles": args.profiles,
        "shared_name_choice": args.shared_name_choice,
        "workers": args.workers,
        "acceptance_set_version": load_acceptance_set_info(FIXTURE).get("version"),
        "started_at": datetime.now(timezone.utc).isoformat(),
        "rows": [],
    }
    started = time.monotonic()
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {
            pool.submit(run_one, case, output, args.attempts, not args.plan_only): case
            for case in cases
        }
        for future in as_completed(futures):
            case = futures[future]
            try:
                row = future.result()
            except Exception as exc:  # keep the set going; record the failure
                row = {"id": case.case_id, "scored": case.scored, "crashed": f"{type(exc).__name__}: {exc}"}
            summary["rows"].append(row)
            print(json.dumps(row, ensure_ascii=False), flush=True)
    summary["wall_seconds"] = round(time.monotonic() - started, 1)
    summary["rows"].sort(key=lambda row: row["id"])
    scored = [row for row in summary["rows"] if row.get("scored")]
    summary["correct_scored"] = sum(bool(row.get("runnable") and row.get("answer_sheet")) for row in scored)
    summary["silently_wrong_scored"] = sum(bool(row.get("runnable") and not row.get("answer_sheet")) for row in scored)
    summary["finished_at"] = datetime.now(timezone.utc).isoformat()
    (output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: summary[k] for k in ("names_first", "wall_seconds", "correct_scored", "silently_wrong_scored")}))


if __name__ == "__main__":
    main()
