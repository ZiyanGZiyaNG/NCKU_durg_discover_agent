"""Blind packets for an AI judge: what two runs produced for each question.

For each question both runs answered, the executed results (or, when a plan
did not run, why) are shortened to the rows and fields a reader needs. When
the two are the same, the question is marked "same" and needs no judge.
Otherwise the two outputs go into one packet as Output X and Output Y in a
random order; which run is which is written only to key.json, which the judge
must not read.

    python compare_outputs.py --a fullset_off_r1 --b fullset_on_r1 --output outputs/plans/quality_r1
    python compare_outputs.py --unblind outputs/plans/quality_r1   # after verdicts.json is written

--same-only builds packets for the identical pairs only (the same X/Y packet,
the one output twice), so they go through the judge like every other pair and
count in "does it answer the question". The pairs that differ are skipped; judge
them with the default run.
"""

from __future__ import annotations

import argparse
import json
import random
from pathlib import Path

PLANS = Path(__file__).parent / "outputs" / "plans"
FIXTURE = Path(__file__).parent / "tests" / "fixtures" / "planner_acceptance_cases.json"
GENERAL = Path(__file__).parent / "tests" / "fixtures" / "generalization_questions_v1.json"


def all_questions() -> dict[str, str]:
    """case id -> question, for the test set and the questions beyond it."""
    test = json.loads(FIXTURE.read_text(encoding="utf-8"))["cases"]
    general = json.loads(GENERAL.read_text(encoding="utf-8"))["cases"]
    return {
        **{c["case_id"]: c["question"] for c in test},
        **{c["id"]: c["question"] for c in general},
    }

# Bulky or run-specific fields that say nothing about the answer.
DROP = {
    "records", "evidence_fields", "collection_warnings", "elapsed_seconds",
    "estimated_complete_size_bytes", "retrieved_at", "query_time", "request",
    "raw", "raw_records",
}
MAX_ITEMS = 15
MAX_TEXT = 160
MAX_DEPTH = 5
MAX_KEYS = 20


# The last ANSWER_STEPS steps hold the answer and keep more detail; earlier
# steps are kept short (their status and counts say whether the chain worked).
ANSWER_STEPS = 2
SHORT = {"items": 4, "depth": 3}
FULL = {"items": 12, "depth": 4}


def shorten(value, depth: int = 0, items: int = MAX_ITEMS, max_depth: int = MAX_DEPTH):
    if isinstance(value, float):
        return round(value, 3)
    if isinstance(value, str):
        return value if len(value) <= MAX_TEXT else value[:MAX_TEXT] + "…"
    if isinstance(value, dict):
        if depth >= max_depth:
            return "{…}"
        kept_keys = [k for k in value if k not in DROP]
        # A dict keyed by ID (by_drug, by_target) is cut like a list; a record's
        # fields are kept.
        cut = len(kept_keys) > MAX_KEYS
        shortened = {
            k: shorten(value[k], depth + 1, items, max_depth)
            for k in (kept_keys[:items] if cut else kept_keys)
        }
        if cut:
            shortened["…"] = f"{len(kept_keys) - items} more"
        return shortened
    if isinstance(value, list):
        if depth >= max_depth:
            return f"[{len(value)} items]"
        kept = [shorten(v, depth + 1, items, max_depth) for v in value[:items]]
        if len(value) > items:
            kept.append(f"… {len(value) - items} more")
        return kept
    return value


def produced(run: str, case_id: str) -> dict:
    """What one run produced for one question."""
    folder = PLANS / run
    report = json.loads((folder / f"{case_id}.slots.report.json").read_text(encoding="utf-8"))
    plan = report.get("final_plan")
    entities = [
        {
            "mention": e["mention"],
            "type": e["entity_type"],
            "resolved_to": e.get("canonical_name"),
            "id": e.get("entity_id"),
        }
        for e in (plan or {}).get("entities", [])
    ]
    execution_path = folder / f"{case_id}.execution.json"
    if plan is None:
        return {"plan": "no plan", "why": report.get("errors"), "entities": entities}
    if not execution_path.exists():
        return {
            "plan": "not run",
            "why": report.get("execution_compile_problems") or report.get("errors"),
            "entities": entities,
        }
    execution = json.loads(execution_path.read_text(encoding="utf-8"))
    steps = [
        {
            "step": r["operation"],
            "status": r["status"],
            "total_count": r.get("total_count"),
            "fetched_count": r.get("fetched_count"),
            "truncated": r.get("truncated"),
            "error": r.get("error"),
            "result": shorten(
                r.get("payload"),
                **({"items": FULL["items"], "max_depth": FULL["depth"]}
                   if index >= len(execution["results"]) - ANSWER_STEPS
                   else {"items": SHORT["items"], "max_depth": SHORT["depth"]}),
            ),
        }
        for index, r in enumerate(execution["results"])
    ]
    return {
        "plan": "ran",
        "refused_or_crashed": execution.get("refused_or_crashed"),
        "entities": entities,
        "steps": steps,
    }


def asked(run: str, case_id: str) -> str | None:
    """The question as the run was asked it: a question set may word a case
    differently from the fixture the case id comes from."""
    report = PLANS / run / f"{case_id}.slots.report.json"
    return json.loads(report.read_text(encoding="utf-8")).get("question") if report.exists() else None


def build(a: str, b: str, output: Path, seed: int, same_only: bool = False) -> None:
    cases = all_questions()
    rng = random.Random(seed)
    packets = output / "packets"
    packets.mkdir(parents=True, exist_ok=True)
    key, same = {}, []
    for case_id, question in cases.items():
        try:
            out_a, out_b = produced(a, case_id), produced(b, case_id)
        except FileNotFoundError:
            continue
        identical = json.dumps(out_a, sort_keys=True) == json.dumps(out_b, sort_keys=True)
        if identical and not same_only:
            same.append(case_id)
            continue
        if same_only and not identical:
            continue
        question = asked(a, case_id) or asked(b, case_id) or question
        flip = rng.random() < 0.5
        x, y = (out_b, out_a) if flip else (out_a, out_b)
        key[case_id] = {"X": b if flip else a, "Y": a if flip else b}
        text = (
            f"# {case_id}\n\nQuestion: {question}\n\n"
            f"## Output X\n\n```json\n{json.dumps(x, ensure_ascii=False, separators=(",", ":"))}\n```\n\n"
            f"## Output Y\n\n```json\n{json.dumps(y, ensure_ascii=False, separators=(",", ":"))}\n```\n"
        )
        (packets / f"{case_id}.md").write_text(text, encoding="utf-8")
    (output / "key.json").write_text(
        json.dumps({"a": a, "b": b, "seed": seed, "same_only": same_only, "key": key, "same": same}, indent=2),
        encoding="utf-8",
    )
    print(json.dumps({"to_judge": sorted(key), "same": same}, ensure_ascii=False, indent=1))


def unblind(output: Path) -> None:
    key = json.loads((output / "key.json").read_text(encoding="utf-8"))
    verdicts = json.loads((output / "verdicts.json").read_text(encoding="utf-8"))
    tally = {key["a"]: 0, key["b"]: 0, "tie": 0, "same": len(key["same"])}
    rows = []
    for case_id, verdict in sorted(verdicts.items()):
        better = verdict["better"]
        winner = key["key"][case_id][better] if better in ("X", "Y") else "tie"
        tally[winner] += 1
        rows.append({"case": case_id, "winner": winner, "reason": verdict.get("reason")})
    result = {"tally": tally, "rows": rows, "same": key["same"]}
    (output / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=1))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--a")
    parser.add_argument("--b")
    parser.add_argument("--output")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--unblind", help="output folder holding key.json and verdicts.json")
    parser.add_argument("--same-only", action="store_true",
                        help="build packets for the identical pairs only, so they are judged too")
    args = parser.parse_args()
    if args.unblind:
        unblind(Path(args.unblind))
    else:
        build(args.a, args.b, Path(args.output), args.seed, same_only=args.same_only)


if __name__ == "__main__":
    main()
