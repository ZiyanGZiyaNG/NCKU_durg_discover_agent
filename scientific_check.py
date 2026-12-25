"""Automatic scientific check of a finished run: can the data carry the claim?

The system writes no free-text answer, so the claims are the ones the question
asks for: a ranking, a rank position, an absence ("no drug yet"), or a list.
Each claim is checked against how much data was really fetched, in the way
claim-level verification papers do (a claim must be supported by its
evidence), plus the point silent-truncation audits make: a cut-off result is
not a complete one.

Findings are flags only. There is no score and no threshold; a definition that
needs a domain expert is reported as such, never decided here.

    python scientific_check.py outputs/plans/fullset13_on_test_r1
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

OK, NOTE, WARN, FAIL = "ok", "note", "warn", "fail"
# Steps whose result changes when part of the input is missing.
SET_OPS = {"intersect_targets", "define_coverage_denominators", "calculate_coverage_rates", "compare_disease_rates"}
ABSENCE = re.compile(r"沒有|尚未|還沒|未被|無|without|no known|not approved|none", re.I)


def _fetch_steps(execution: dict) -> list[dict]:
    """Steps that read an external source (local analysis only reuses them)."""
    return [r for r in execution.get("results") or [] if r.get("source") != "local_analysis"]


def _cut_off(step: dict) -> bool:
    """The step reports more than it fetched, so its result is a cut-off view.

    The truncated flag is not required: a top-N pool is cut off by design and
    the flag stays false, but what lies past N is just as unseen.
    """
    return (step.get("total_count") or 0) > (step.get("fetched_count") or 0)


def _finding(check: str, level: str, claim: str, reason: str) -> dict:
    return {"check": check, "level": level, "claim": claim, "reason": reason}


def check_run(slots_report: dict, execution: dict | None) -> list[dict]:
    if execution is None or execution.get("refused_or_crashed"):
        why = (execution or {}).get("refused_or_crashed") or "沒有執行結果"
        return [_finding("ran", FAIL, "有結果可驗收", str(why))]
    question = slots_report.get("question") or ""
    slots = slots_report.get("slots") or {}
    findings: list[dict] = []

    for r in execution.get("results") or []:
        status = r.get("status")
        if status not in ("success", "partial_truncated"):
            findings.append(_finding("step_status", FAIL, r.get("operation"), f"步驟狀態為 {status}：{r.get('error')}"))
        payload = r.get("payload") if isinstance(r.get("payload"), dict) else {}
        if payload.get("failed_targets"):
            findings.append(_finding("failed_targets", FAIL, r.get("operation"),
                                     f"這些 target 的資料沒取到：{payload['failed_targets']}"))

    cut = [r for r in _fetch_steps(execution) if _cut_off(r)]
    # "有沒有 X" asks whether X exists; it does not claim an absence.
    asks_exists = "有沒有" in question
    wants_absence = bool(ABSENCE.search(question.replace("有沒有", "")))
    wants_rank = bool(slots.get("ranking")) or any(c.get("kind") == "rank_position" for c in slots.get("checks") or [])
    for r in cut:
        scope = f"{r.get('operation')} 只取了 {r.get('fetched_count')}／{r.get('total_count')}"
        if wants_absence:
            findings.append(_finding("absence_vs_cutoff", FAIL, "「沒有／尚未」類結論",
                                     f"{scope}；沒取到的部分無法證明不存在"))
        elif wants_rank:
            findings.append(_finding("rank_vs_cutoff", WARN, "排名或「最強」類結論",
                                     f"{scope}；名次只在取回的範圍內成立"))
        elif asks_exists:
            findings.append(_finding("exists_vs_cutoff", NOTE, "有沒有類結論",
                                     f"{scope}；找到的成立，沒找到不能當作沒有"))
        else:
            findings.append(_finding("list_vs_cutoff", NOTE, "清單類結論",
                                     f"{scope}；清單是前幾名，不是全部，答案要說明"))
    # A filter keeps only what passes inside the pool it was given. If that pool
    # was a cut-off top-N, the ones past N were never tested.
    filters = [r["operation"] for r in execution.get("results") or []
               if r.get("source") == "local_analysis" and str(r.get("operation")).startswith("filter")
               and r.get("status") in ("success", "partial_truncated")]
    if filters and cut:
        pools = "、".join(sorted({f"{r.get('operation')} {r.get('fetched_count')}／{r.get('total_count')}" for r in cut}))
        findings.append(_finding("filter_vs_cutoff", WARN, "、".join(filters),
                                 f"篩選只在取回的名單裡做（{pools}）；名單以外的沒有被篩到"))
    set_ops = [r["operation"] for r in execution.get("results") or []
               if r.get("operation") in SET_OPS and r.get("status") == "partial_truncated"]
    if set_ops:
        findings.append(_finding("set_calc_vs_cutoff", WARN, "、".join(set_ops),
                                 "輸入只是取回的一部分，交集或比例會偏，不代表全體"))

    for r in execution.get("results") or []:
        p = r.get("payload") if isinstance(r.get("payload"), dict) else {}
        if r.get("operation") == "compare_disease_rank" and p.get("found_in_ranking") is False \
                and "own_position" not in p:
            findings.append(_finding("rank_check", WARN, "指定疾病的名次",
                                     "指定疾病不在取回的名單內，沒有給出它自己的分數和名次"))

    return findings or [_finding("coverage", OK, "資料範圍", "沒有發現資料不足以支持問題的地方")]


def verdict(findings: list[dict]) -> str:
    levels = {f["level"] for f in findings}
    return FAIL if FAIL in levels else WARN if WARN in levels else NOTE if NOTE in levels else OK


def check_dir(run_dir: Path) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for report_path in sorted(run_dir.glob("*.slots.report.json")):
        case_id = report_path.name.removesuffix(".slots.report.json")
        exec_path = run_dir / f"{case_id}.execution.json"
        execution = json.loads(exec_path.read_text(encoding="utf-8")) if exec_path.exists() else None
        out[case_id] = check_run(json.loads(report_path.read_text(encoding="utf-8")), execution)
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("--output", type=Path, help="write scientific_check.json here")
    args = parser.parse_args()
    results = check_dir(args.run_dir)
    for case_id, findings in results.items():
        print(f"[{verdict(findings):4}] {case_id}")
        for f in findings:
            if f["level"] != OK:
                print(f"       {f['check']}: {f['reason']}")
    if args.output:
        args.output.write_text(json.dumps(
            {k: {"verdict": verdict(v), "findings": v} for k, v in results.items()},
            ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
