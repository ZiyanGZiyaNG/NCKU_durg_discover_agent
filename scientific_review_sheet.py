"""Expert acceptance sheet: one readable page per question for a domain expert.

It reads a saved run (the `<id>.slots.report.json` and `<id>.execution.json`
that run_full_set.py writes) and lists, without judging anything itself:

- what the system chose for the user (which entity and disease node, filters,
  ranking, checks);
- which data each step used, and whether it was cut short;
- the limits the steps themselves reported;
- empty boxes where the expert records a decision.

    python scientific_review_sheet.py outputs/plans/fullset13_on_test_r1 \
        --output outputs/reviews/sheets_fullset13
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

STATUS_TEXT = {
    "success": "完整",
    "partial_truncated": "只取了一部分",
    "partial": "部分失敗",
    "failed": "失敗",
    "skipped": "略過",
}


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _choices(slots_report: dict) -> list[str]:
    lines: list[str] = []
    for look in slots_report.get("entity_lookups") or []:
        if not look.get("entity_id"):
            lines.append(f"- 「{look.get('mention')}」沒有對到任何編號（狀態：{look.get('status')}）")
            continue
        how = {"synonym": "同義詞", "name": "正式名稱"}.get(look.get("matched_on"), look.get("matched_on") or "?")
        lines.append(
            f"- 「{look['mention']}」→ {look['canonical_name']}（{look['entity_id']}，"
            f"{look.get('entity_type')}，以{how}對到，查詢詞：{', '.join(look.get('tried') or [])}）"
        )
    slots = slots_report.get("slots") or {}
    for f in slots.get("filters") or []:
        lines.append(f"- 篩選：{json.dumps(f, ensure_ascii=False)}")
    for r in slots.get("ranking") or []:
        lines.append(f"- 排序：{r.get('on_type')} 依 {r.get('metric')}（{r.get('direction')}）")
    for c in slots.get("checks") or []:
        lines.append(f"- 檢查：{c.get('kind')}（{c.get('entity', '')}）")
    for note in slots_report.get("assembly_notes") or []:
        lines.append(f"- 系統自動調整：{note}")
    return lines or ["- （沒有額外選擇）"]


def _steps(execution: dict) -> list[str]:
    lines = ["| 步驟 | 來源 | 結果 | 取回／總數 |", "|---|---|---|---|"]
    for r in execution.get("results") or []:
        got, total = r.get("fetched_count"), r.get("total_count")
        count = "—" if got is None and total is None else f"{got}／{total}"
        status = STATUS_TEXT.get(r.get("status"), r.get("status"))
        if r.get("truncated"):
            status += "（被截斷）"
        if r.get("error"):
            status += f"：{r['error']}"
        lines.append(f"| {r.get('operation')} | {r.get('source')} | {status} | {count} |")
    return lines


def _limits(execution: dict) -> list[str]:
    seen: list[str] = []
    for r in execution.get("results") or []:
        payload = r.get("payload")
        items = payload.get("limitations") if isinstance(payload, dict) else None
        for text in items or []:
            if text not in seen:
                seen.append(text)
    return [f"- {t}" for t in seen] or ["- （各步驟沒有回報限制）"]


def build_sheet(slots_report: dict, execution: dict | None) -> str:
    out = [
        f"# 專家驗收單：{slots_report.get('acceptance_case_id') or ''}",
        "",
        f"**問題：** {slots_report.get('question')}",
        "",
        f"計畫狀態：{slots_report.get('status')}　模型：{slots_report.get('model')}",
        "",
        "## 1. 系統替使用者做的選擇",
        "",
        *_choices(slots_report),
        "",
        "## 2. 用了哪些資料",
        "",
    ]
    if execution is None or execution.get("refused_or_crashed"):
        why = (execution or {}).get("refused_or_crashed") or "沒有執行結果"
        out += [f"沒有可驗收的結果：{why}", ""]
    else:
        out += [*_steps(execution), "", "## 3. 步驟自己回報的限制", "", *_limits(execution), ""]
    out += [
        "## 4. 專家填寫",
        "",
        "- [ ] 上面的選擇合理（疾病、篩選、排序）",
        "- [ ] 資料量足以回答這題",
        "- [ ] 限制已清楚告知讀者",
        "- 需要修改的地方：",
        "- 驗收人與日期：",
        "",
    ]
    return "\n".join(out)


def build_all(run_dir: Path, output: Path) -> list[Path]:
    output.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for report_path in sorted(run_dir.glob("*.slots.report.json")):
        case_id = report_path.name.removesuffix(".slots.report.json")
        exec_path = run_dir / f"{case_id}.execution.json"
        execution = _load(exec_path) if exec_path.exists() else None
        sheet = build_sheet(_load(report_path), execution)
        target = output / f"{case_id}.md"
        target.write_text(sheet, encoding="utf-8")
        written.append(target)
    return written


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    for path in build_all(args.run_dir, args.output):
        print(path)


if __name__ == "__main__":
    main()
