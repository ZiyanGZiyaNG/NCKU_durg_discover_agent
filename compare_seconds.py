"""Per-question seconds and runnable, old runs against new runs.

Reads outputs/plans/<run>/summary.json (written by compare_slot_planner.py
or the plan-query comparison). The questions are those of the old runs, in
their order. With several runs on one side, seconds are the mean and
runnable is "runnable runs / runs".

    python compare_seconds.py --old plan_query_new12_v1 --new slot_all18_v1
    python compare_seconds.py --old plan_query_new12_v1 --new slot_v17_labels_r1 slot_v17_labels_r2 slot_v17_labels_r3
    python compare_seconds.py --old slot_all18_v1 --new slot_v17_labels_r1 slot_v17_labels_r2 slot_v17_labels_r3 --cases-from plan_query_new12_v1

A run written as "a+b" is run a with the questions rerun into b replacing
a's rows. --labels names the columns (default old, new).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from statistics import mean

PLANS = Path(__file__).parent / "outputs" / "plans"


def load(run: str) -> dict[str, dict]:
    """One run. "a+b" is run a with the questions rerun into b replacing a's."""
    rows: dict[str, dict] = {}
    for part in run.split("+"):
        path = PLANS / part / "summary.json"
        if not path.exists():
            raise SystemExit(
                f"{part}: no summary.json yet. The run writes it after its first "
                "question finishes; check that the run has started and wait."
            )
        summary = json.loads(path.read_text(encoding="utf-8"))
        for row in summary["runs"]:
            rows[row["case_id"]] = {
                "seconds": row.get("seconds"),
                "runnable": bool(row.get("operation_rules")) and bool(row.get("compiles")),
            }
    return rows


def side(runs: list[dict[str, dict]], case: str) -> tuple[float | None, int, int]:
    found = [run[case] for run in runs if case in run]
    seconds = [row["seconds"] for row in found if row["seconds"] is not None]
    return (
        mean(seconds) if seconds else None,
        sum(row["runnable"] for row in found),
        len(found),
    )


def runnable_cell(ok: int, total: int, single: bool) -> str:
    if total == 0:
        return "-"
    if single:
        return "yes" if ok else "no"
    return f"{ok}/{total}"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--old", nargs="+", required=True, help="old run folder(s) under outputs/plans")
    parser.add_argument("--new", nargs="+", required=True, help="new run folder(s) under outputs/plans")
    parser.add_argument("--cases-from", help="take the questions from this run instead of the old runs")
    parser.add_argument("--labels", nargs=2, default=["old", "new"], metavar=("OLD", "NEW"),
                        help="column name prefixes (default: old new)")
    args = parser.parse_args()

    old_runs = [load(run) for run in args.old]
    new_runs = [load(run) for run in args.new]
    source = [load(args.cases_from)] if args.cases_from else old_runs
    cases = list(dict.fromkeys(case for run in source for case in run))

    width = max(len("question"), *(len(case) for case in cases))
    sec_w = [max(9, len(f"{label}_sec")) for label in args.labels]
    run_w = [max(12, len(f"{label}_runnable")) for label in args.labels]
    print(
        f"{'question':<{width}}  {args.labels[0] + '_sec':>{sec_w[0]}}  {args.labels[1] + '_sec':>{sec_w[1]}}  "
        f"{args.labels[0] + '_runnable':>{run_w[0]}}  {args.labels[1] + '_runnable':>{run_w[1]}}"
    )
    totals = {"old": 0.0, "new": 0.0}
    counts = {"old": [0, 0], "new": [0, 0]}
    for case in cases:
        cells = []
        for name, runs in (("old", old_runs), ("new", new_runs)):
            seconds, ok, total = side(runs, case)
            totals[name] += seconds or 0.0
            counts[name][0] += ok
            counts[name][1] += total
            cells.append((seconds, runnable_cell(ok, total, len(runs) == 1)))
        (old_s, old_r), (new_s, new_r) = cells
        fmt = lambda value, w: f"{value:{w}.2f}" if value is not None else f"{'-':>{w}}"
        print(
            f"{case:<{width}}  {fmt(old_s, sec_w[0])}  {fmt(new_s, sec_w[1])}  "
            f"{old_r:>{run_w[0]}}  {new_r:>{run_w[1]}}"
        )
    old_total = f"{counts['old'][0]}/{counts['old'][1]}"
    new_total = f"{counts['new'][0]}/{counts['new'][1]}"
    print(
        f"{'TOTAL':<{width}}  {totals['old']:{sec_w[0]}.1f}  {totals['new']:{sec_w[1]}.1f}  "
        f"{old_total:>{run_w[0]}}  {new_total:>{run_w[1]}}"
    )
    if len(new_runs) > 1 or len(old_runs) > 1:
        for name, runs, names in ((args.labels[0], old_runs, args.old), (args.labels[1], new_runs, args.new)):
            per_run = [sum(run[c]["seconds"] or 0 for c in cases if c in run) for run in runs]
            print(f"{name} per run: " + " / ".join(f"{n} {s:.1f}" for n, s in zip(names, per_run)))


if __name__ == "__main__":
    main()
