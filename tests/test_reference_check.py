import json

from reference_check import REFERENCE, check_assertion, check_run

INCLUDES = {"id": "a", "claim": "c", "kind": "includes", "values": ["KRAS", "SMAD4"]}
MENTIONS = {"id": "b", "claim": "c", "kind": "mentions", "operation": "check_indication",
            "fields": ["conditions"], "values": ["BRCA"]}


def _exec(*results):
    return {"results": list(results)}


def _r(op, payload, status="success"):
    return {"operation": op, "status": status, "payload": payload}


def test_includes_reports_missing_names():
    ex = _exec(_r("discover_targets", {"targets": [{"target_symbol": "KRAS"}]}))
    out = check_assertion(INCLUDES, ex)
    assert out["status"] == "disagrees" and out["missing"] == ["SMAD4"]


def test_includes_ignores_failed_steps():
    ex = _exec(_r("x", {"targets": [{"target_symbol": "KRAS"}, {"target_symbol": "SMAD4"}]}, status="error"))
    assert check_assertion(INCLUDES, ex)["status"] == "disagrees"


def test_mentions_reads_only_the_named_operation():
    ex = _exec(_r("retrieve_approved_indications", {"text": "BRCA"}),
               _r("check_indication", {"conditions": []}))
    assert check_assertion(MENTIONS, ex)["status"] == "disagrees"
    ex = _exec(_r("check_indication", {"conditions": ["gBRCAm"]}))
    assert check_assertion(MENTIONS, ex)["status"] == "agrees"


def test_no_execution_is_no_result():
    assert check_assertion(INCLUDES, None)["status"] == "no_result"


def test_fixture_loads_and_every_assertion_has_a_source(tmp_path):
    reference = json.loads(REFERENCE.read_text(encoding="utf-8"))
    for case in reference["cases"].values():
        for a in case.get("assertions", []):
            assert a["source"] and a["independence"]
    assert all(v[0]["status"] == "no_result" for v in check_run(tmp_path, reference).values())


def test_mentions_ignores_words_outside_the_named_fields():
    ex = _exec(_r("check_indication", {"requested": "BRCA", "conditions": []}))
    assert check_assertion(MENTIONS, ex)["status"] == "disagrees"


def test_names_contain_excludes_and_record_match():
    ex = _exec(_r("x", {"rows": [{"disease_name": "ovarian carcinoma"}]}))
    nc = {"id": "n", "claim": "c", "kind": "names_contain", "values": ["OVAR", "LUNG"]}
    assert check_assertion(nc, ex)["missing"] == ["LUNG"]
    exc = {"id": "e", "claim": "c", "kind": "excludes", "operation": "f", "fields": ["kept"],
           "values": ["ERLOTINIB", "OLAPARIB"]}
    out = check_assertion(exc, _exec(_r("f", {"kept": ["ERLOTINIB HYDROCHLORIDE"], "excluded": ["OLAPARIB"]})))
    assert out["status"] == "disagrees" and out["wrongly_listed"] == ["ERLOTINIB"]
    rm = {"id": "r", "claim": "c", "kind": "record_match", "operation": "f", "list": "pairs",
          "match": {"target_symbol": "CLDN18"}, "expect": {"top": ["literature", "rna_expression"]}}
    assert check_assertion(rm, _exec(_r("f", {"pairs": [{"target_symbol": "CLDN18", "top": "literature"}]})))["status"] == "agrees"
    assert check_assertion(rm, _exec(_r("f", {"pairs": [{"target_symbol": "CLDN18", "top": "somatic_mutation"}]})))["status"] == "disagrees"


def test_fixture_covers_the_18_questions():
    question_set = json.loads((REFERENCE.parent / "advisor_question_set_v1.json").read_text(encoding="utf-8"))
    reference = json.loads(REFERENCE.read_text(encoding="utf-8"))
    assert list(reference["cases"]) == [c["id"] for c in question_set["cases"]]
