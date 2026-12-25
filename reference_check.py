"""Compare a finished run with reference answers from independent sources.

`scientific_check.py` asks whether the data were enough to answer; this asks
whether the answer agrees with a source the system did not use (an FDA label,
a published genomic study). Each assertion in
tests/fixtures/reference_answers_v1.json is one claim with its source:

- includes: these names or symbols appear in the run's results;
- mentions: these words appear in the named fields of a named operation's
  payload (only those fields, so words echoed from the question do not count);
- names_contain: each value is part of some name in the results (disease
  names differ in wording, so "OVAR" matches "ovarian carcinoma");
- excludes: none of these names appears in the named fields of a named
  operation (a drug approved for the disease must not be listed as not approved);
- record_match: in the named list of a named operation, the record matching
  `match` has the `expect` values (a list means any of them).

A case with "no_reference" has no independent answer; its reason is reported
and it waits for an expert definition.

    python reference_check.py outputs/plans/fullset13_on_test_r1 [more run dirs]
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

REFERENCE = Path(__file__).parent / "tests" / "fixtures" / "reference_answers_v1.json"
NAME_KEYS = ("target_symbol", "drug_name", "symbol", "name", "disease_name")
USABLE = ("success", "partial_truncated")


def _names(obj, out: set[str]) -> set[str]:
    if isinstance(obj, dict):
        for key, value in obj.items():
            if key in NAME_KEYS and isinstance(value, str):
                out.add(value.upper())
            else:
                _names(value, out)
    elif isinstance(obj, list):
        for value in obj:
            _names(value, out)
    return out


def _field_text(obj, fields: set[str], out: list[str]) -> list[str]:
    if isinstance(obj, dict):
        for key, value in obj.items():
            if key in fields:
                out.append(json.dumps(value, ensure_ascii=False))
            else:
                _field_text(value, fields, out)
    elif isinstance(obj, list):
        for value in obj:
            _field_text(value, fields, out)
    return out


def check_assertion(assertion: dict, execution: dict | None) -> dict:
    result = {"id": assertion["id"], "claim": assertion["claim"], "kind": assertion["kind"]}
    if not execution or execution.get("refused_or_crashed"):
        return {**result, "status": "no_result", "missing": assertion.get("values") or [assertion.get("match")]}
    usable = [r for r in execution.get("results") or [] if r.get("status") in USABLE]
    if assertion["kind"] == "includes":
        found: set[str] = set()
        for r in usable:
            _names(r.get("payload"), found)
        missing = [v for v in assertion["values"] if v.upper() not in found]
    elif assertion["kind"] == "mentions":
        steps = [r for r in usable if r.get("operation") == assertion["operation"]]
        if not steps:
            return {**result, "status": "no_result", "missing": assertion["values"]}
        fields = set(assertion["fields"])
        text = " ".join(t for r in steps for t in _field_text(r.get("payload"), fields, [])).upper()
        if not text.strip('" '):
            return {**result, "status": "no_result", "missing": assertion["values"]}
        missing = [v for v in assertion["values"] if v.upper() not in text]
    elif assertion["kind"] == "names_contain":
        found = set()
        for r in usable:
            if assertion.get("operation") in (None, r.get("operation")):
                _names(r.get("payload"), found)
        missing = [v for v in assertion["values"] if not any(v.upper() in name for name in found)]
    elif assertion["kind"] == "excludes":
        steps = [r for r in usable if r.get("operation") == assertion["operation"]]
        if not steps:
            return {**result, "status": "no_result", "missing": assertion["values"]}
        text = " ".join(t for r in steps for t in _field_text(r.get("payload"), set(assertion["fields"]), [])).upper()
        wrongly_listed = [v for v in assertion["values"] if re.search(rf"\b{re.escape(v.upper())}\b", text)]
        return {**result, "status": "agrees" if not wrongly_listed else "disagrees",
                "missing": [], "wrongly_listed": wrongly_listed}
    elif assertion["kind"] == "record_match":
        records = [rec for r in usable if r.get("operation") == assertion["operation"]
                   for rec in (r.get("payload") or {}).get(assertion["list"]) or []
                   if all(rec.get(k) == v for k, v in assertion["match"].items())]
        if not records:
            return {**result, "status": "no_result", "missing": [assertion["match"]]}
        missing = [f"{k}={records[0].get(k)!r}" for k, want in assertion["expect"].items()
                   if records[0].get(k) not in (want if isinstance(want, list) else [want])]
    else:
        raise ValueError(f"unknown assertion kind {assertion['kind']}")
    return {**result, "status": "agrees" if not missing else "disagrees", "missing": missing}


def check_run(run_dir: Path, reference: dict) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for case_id, case in reference["cases"].items():
        if "no_reference" in case:
            continue
        path = run_dir / f"{case_id}.execution.json"
        execution = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
        out[case_id] = [check_assertion(a, execution) for a in case["assertions"]]
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("run_dirs", type=Path, nargs="+")
    parser.add_argument("--reference", type=Path, default=REFERENCE)
    args = parser.parse_args()
    reference = json.loads(args.reference.read_text(encoding="utf-8"))
    tally: dict[str, list[str]] = {}
    for run_dir in args.run_dirs:
        for case_id, results in check_run(run_dir, reference).items():
            for r in results:
                tally.setdefault(r["id"], []).append(r["status"])
                if r["status"] != "agrees":
                    print(f"{run_dir.name} {r['id']}: {r['status']}, missing {r['missing']}"
                          + (f", wrongly listed {r['wrongly_listed']}" if r.get("wrongly_listed") else ""))
    print("\nassertion: agrees / runs")
    for case_id, case in reference["cases"].items():
        if "no_reference" in case:
            print(f"  {case_id}: no reference (expert definition) - {case['no_reference']}")
    for key, statuses in tally.items():
        print(f"  {key}: {statuses.count('agrees')} / {len(statuses)}")


if __name__ == "__main__":
    main()
