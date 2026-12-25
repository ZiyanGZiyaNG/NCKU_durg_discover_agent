from scientific_check import FAIL, NOTE, OK, WARN, check_run, verdict


def _run(question, results, slots=None):
    return {"question": question, "slots": slots or {}}, {"results": results}


def _step(op, fetched, total, truncated=True, source="open_targets", status="success", payload=None):
    return {"operation": op, "source": source, "status": status, "truncated": truncated,
            "fetched_count": fetched, "total_count": total, "error": None, "payload": payload or {}}


def test_absence_claim_on_cut_off_data_fails():
    f = check_run(*_run("有沒有尚未核准的標的？", [_step("discover_targets", 50, 11252)]))
    assert verdict(f) == FAIL and f[0]["check"] == "absence_vs_cutoff"


def test_yes_no_question_is_not_an_absence_claim():
    f = check_run(*_run("有沒有被撤回的藥物？", [_step("discover_targets", 50, 11252)]))
    assert verdict(f) == NOTE


def test_rank_claim_on_cut_off_data_warns():
    f = check_run(*_run("誰最強？", [_step("retrieve_associated_diseases", 10, 2262)],
                        {"ranking": [{"metric": "score"}]}))
    assert f[0]["check"] == "rank_vs_cutoff"


def test_complete_data_is_ok_and_failed_targets_fail():
    assert verdict(check_run(*_run("列出", [_step("x", 3, 3, truncated=False)]))) == OK
    f = check_run(*_run("列出", [_step("x", 3, 3, truncated=False, payload={"failed_targets": ["T1"]})]))
    assert verdict(f) == FAIL


def test_missing_execution_fails():
    assert verdict(check_run({"question": "q"}, None)) == FAIL


def test_plain_list_is_a_note_but_set_calculation_warns():
    f = check_run(*_run("有哪些標的？", [_step("discover_targets", 10, 7656)]))
    assert verdict(f) == NOTE
    f = check_run(*_run("共享哪些標的？", [
        _step("discover_targets_per_disease", 100, 24807),
        _step("intersect_targets", 13, 13, source="local_analysis", status="partial_truncated")]))
    assert verdict(f) == WARN and any(x["check"] == "set_calc_vs_cutoff" for x in f)


def test_filter_on_a_cut_off_pool_warns_even_without_truncated_flag():
    f = check_run(*_run("列出符合條件的標的", [
        _step("discover_targets", 50, 11589, truncated=False),
        _step("filter_targets", 7, 50, source="local_analysis")]))
    assert verdict(f) == WARN and any(x["check"] == "filter_vs_cutoff" for x in f)


def test_filter_on_a_complete_pool_does_not_warn():
    f = check_run(*_run("列出符合條件的標的", [
        _step("discover_targets", 50, 50, truncated=False),
        _step("filter_targets", 7, 50, source="local_analysis")]))
    assert verdict(f) == OK
