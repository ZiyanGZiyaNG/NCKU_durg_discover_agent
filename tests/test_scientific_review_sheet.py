import json

from scientific_review_sheet import build_all, build_sheet

REPORT = {
    "acceptance_case_id": "q1",
    "question": "KRAS 與哪些疾病有關？",
    "status": "passed",
    "model": "m",
    "entity_lookups": [
        {"mention": "KRAS", "entity_type": "target", "status": "verified", "tried": ["KRAS"],
         "entity_id": "ENSG1", "canonical_name": "KRAS", "matched_on": "name"},
        {"mention": "胰臟癌", "entity_type": "disease", "status": "unresolved", "tried": ["x"],
         "entity_id": None},
    ],
    "slots": {"ranking": [{"on_type": "disease", "metric": "overall_association_score", "direction": "descending"}]},
    "assembly_notes": ["direct scores"],
}
EXECUTION = {
    "results": [
        {"operation": "retrieve_associated_diseases", "source": "open_targets", "status": "success",
         "truncated": True, "fetched_count": 10, "total_count": 2262, "error": None,
         "payload": {"limitations": ["only top 10", "not a probability"]}},
        {"operation": "rank_diseases", "source": "local_analysis", "status": "partial_truncated",
         "truncated": True, "fetched_count": 10, "total_count": 10, "error": None,
         "payload": {"limitations": ["only top 10"]}},
    ]
}


def test_sheet_lists_choices_steps_and_deduplicated_limits():
    text = build_sheet(REPORT, EXECUTION)
    assert "KRAS" in text and "ENSG1" in text
    assert "沒有對到任何編號" in text
    assert "10／2262" in text and "被截斷" in text
    assert text.count("only top 10") == 1
    assert "- [ ]" in text


def test_sheet_without_execution_says_so():
    assert "沒有可驗收的結果" in build_sheet(REPORT, None)


def test_build_all_writes_one_file_per_report(tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    (run / "q1.slots.report.json").write_text(json.dumps(REPORT), encoding="utf-8")
    (run / "q1.execution.json").write_text(json.dumps(EXECUTION), encoding="utf-8")
    written = build_all(run, tmp_path / "out")
    assert [p.name for p in written] == ["q1.md"]
