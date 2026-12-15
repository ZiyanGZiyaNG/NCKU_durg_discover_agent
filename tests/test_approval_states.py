"""Four-state approval answers matched at product level (review of 2026-11-23).

States: approved, approved_with_conditions (biomarker or formulation),
not_approved, unknown. A reviewed label row decides first; otherwise the
database status read across the ontology maps to a state.
"""

import execution.more_adapters as more
from execution.adapters import ADAPTERS
from execution.analysis import APPROVAL_SCOPES, approval_state, classify_indication
from execution.contracts import StepContext
from execution.records import OUTPUT_MODELS
from execution.reviewed_labels import label_for, parent_name
from query_opentargets import OpenTargetsError

PDAC, NEOPLASM, EXOCRINE = "MONDO_0005184", "MONDO_0021040", "MONDO_0005192"
LINEAGE = {"disease_id": PDAC, "ancestor_ids": [EXOCRINE, NEOPLASM], "descendant_ids": ["MONDO_SUB"]}


def _row(disease_id, stage, name=None):
    return {"disease_id": disease_id, "disease_name": name or disease_id, "max_clinical_stage": stage}


def _verdict(*rows, disease_id=PDAC):
    return classify_indication(list(rows), disease_id, LINEAGE["ancestor_ids"], LINEAGE["descendant_ids"],
                               APPROVAL_SCOPES.get(disease_id))


def test_a_biomarker_limited_label_gives_approved_with_conditions():
    verdict = _verdict(_row(PDAC, "PHASE_2"), _row(NEOPLASM, "APPROVAL", "pancreatic neoplasm"))
    state = approval_state("CHEMBL521686", "OLAPARIB", PDAC, verdict)
    assert state["approval_state"] == "approved_with_conditions"
    assert state["state_source"] == "official_label"
    assert any("gBRCAm" in c for c in state["conditions"])
    assert state["database_agrees"] is None  # the database alone says unknown (mixed term)


def test_a_formulation_limited_label_names_the_formulation():
    verdict = _verdict(_row(NEOPLASM, "APPROVAL", "pancreatic neoplasm"))
    state = approval_state("CHEMBL428647", "PACLITAXEL", PDAC, verdict)
    assert state["approval_state"] == "approved_with_conditions"
    assert "albumin-bound" in state["formulation"]
    assert state["label"]["products"][0] == "ABRAXANE"


def test_a_lagging_database_is_flagged():
    verdict = _verdict(_row(PDAC, "PHASE_3"))  # capecitabine in 26.09
    state = approval_state("CHEMBL1773", "CAPECITABINE", PDAC, verdict)
    assert state["approval_state"] == "approved" and state["database_agrees"] is False


def test_a_label_for_another_disease_is_not_approved():
    verdict = _verdict(_row(NEOPLASM, "APPROVAL", "pancreatic neoplasm"))  # pNET approval
    state = approval_state("CHEMBL1908360", "EVEROLIMUS", PDAC, verdict)
    assert state["approval_state"] == "not_approved" and state["state_source"] == "official_label"


def test_database_states_without_a_label_row():
    def state(*rows):
        return approval_state("CHEMBL_X", "NO LABEL ROW", PDAC, _verdict(*rows))["approval_state"]

    assert state(_row(PDAC, "APPROVAL")) == "approved"
    assert state(_row(EXOCRINE, "APPROVAL")) == "approved"  # a reviewed specific term
    assert state(_row("MONDO_SUB", "APPROVAL")) == "approved_with_conditions"  # subtype only
    assert state(_row(NEOPLASM, "APPROVAL")) == "unknown"  # mixed term
    assert state(_row(PDAC, "PHASE_3")) == "not_approved"
    assert state(_row("MONDO_OTHER", "APPROVAL")) == "unknown"  # not found for PDAC
    narrower = approval_state("CHEMBL_X", "NO LABEL ROW", PDAC, _verdict(_row("MONDO_SUB", "APPROVAL", "a subtype")))
    assert narrower["conditions"] == ["subtype only: a subtype"]


def test_a_broader_approval_without_a_reviewed_scope_is_unknown():
    verdict = classify_indication([_row("MONDO_PARENT", "APPROVAL")], "MONDO_NO_SCOPE", ["MONDO_PARENT"])
    assert verdict["status"] == "approved_on_broader_term"
    assert approval_state("CHEMBL_X", "X", "MONDO_NO_SCOPE", verdict)["approval_state"] == "unknown"


def test_a_subtype_approval_counts_even_beside_an_unreviewed_broader_one():
    rows = [_row("MONDO_PARENT", "APPROVAL", "neoplasm"), _row("MONDO_SUB", "APPROVAL", "a subtype")]
    verdict = classify_indication(rows, "MONDO_NO_SCOPE", ["MONDO_PARENT"], ["MONDO_SUB"])
    state = approval_state("CHEMBL_X", "X", "MONDO_NO_SCOPE", verdict)
    assert state["approval_state"] == "approved_with_conditions"
    assert state["conditions"] == ["subtype only: a subtype"]


def test_salt_forms_use_the_parent_label_row():
    assert parent_name("GEMCITABINE HYDROCHLORIDE") == "GEMCITABINE"
    assert parent_name("IRINOTECAN HYDROCHLORIDE TRIHYDRATE") == "IRINOTECAN"
    assert parent_name("FOLINIC ACID") == "FOLINIC ACID"
    assert label_for("CHEMBL1637", "GEMCITABINE HYDROCHLORIDE", PDAC).drug_id == "CHEMBL888"
    assert label_for(None, "DARAXONRASIB", PDAC).state == "approved"  # not in Open Targets


# --- a label row on a subtype of the asked disease (2026-12-11) -------------

MALIGNANT = "MONDO_0009831"  # malignant pancreatic neoplasm, a parent of PDAC


def _broad_verdict(*rows):
    return classify_indication(list(rows), MALIGNANT, ["MONDO_0021040"], [EXOCRINE, PDAC], None)


def test_a_label_on_a_subtype_gives_approval_with_the_subtype_named():
    # Erlotinib asked about "pancreatic cancer" read as malignant pancreatic
    # neoplasm: the database has approval only on "pancreatic neoplasm"
    # (mixed, unknown), but its label approves it for PDAC, a subtype.
    verdict = _broad_verdict(_row("MONDO_0021040", "APPROVAL", "pancreatic neoplasm"))
    state = approval_state("CHEMBL553", "ERLOTINIB", MALIGNANT, verdict, [EXOCRINE, PDAC])
    assert state["approval_state"] == "approved_with_conditions"
    assert state["state_source"] == "official_label"
    assert state["conditions"][0].startswith("subtype only: pancreatic ductal adenocarcinoma")
    assert state["label"]["label_disease_id"] == PDAC


def test_a_subtype_label_keeps_its_biomarker_and_salt_forms_match():
    verdict = _broad_verdict()
    olaparib = approval_state("CHEMBL521686", "OLAPARIB", MALIGNANT, verdict, [PDAC])
    assert olaparib["approval_state"] == "approved_with_conditions"
    assert any(c.startswith("biomarker: ") for c in olaparib["conditions"])
    salt = approval_state("CHEMBL_SALT", "ERLOTINIB HYDROCHLORIDE", MALIGNANT, verdict, [PDAC])
    assert salt["approval_state"] == "approved_with_conditions"


def test_a_not_approved_label_on_one_subtype_does_not_decide_the_broader_disease():
    # Everolimus is not approved for PDAC but is approved for pNET, another
    # subtype of malignant pancreatic neoplasm: the database decides.
    verdict = _broad_verdict(_row("MONDO_PNET", "APPROVAL", "pancreatic NET"))
    state = approval_state("CHEMBL1908360", "EVEROLIMUS", MALIGNANT, verdict, [PDAC])
    assert state["state_source"] == "database"


def test_without_subtypes_given_nothing_changes():
    state = approval_state("CHEMBL553", "ERLOTINIB", MALIGNANT, _broad_verdict())
    assert state["state_source"] == "database" and state["approval_state"] == "unknown"


# --- the approved_for_index_disease filter on retrieve_disease_drugs ---------

INDICATIONS = {
    "CHEMBL888": [_row(EXOCRINE, "APPROVAL", "exocrine pancreatic carcinoma")],  # gemcitabine
    "CHEMBL521686": [_row(NEOPLASM, "APPROVAL", "pancreatic neoplasm")],  # olaparib
    "CHEMBL_MIXED": [_row(NEOPLASM, "APPROVAL", "pancreatic neoplasm")],  # no label row
    "CHEMBL_TRIAL": [_row(PDAC, "PHASE_2")],
}


def _stub(monkeypatch, fail=()):
    drugs = [
        {"drug_id": "CHEMBL888", "drug_name": "GEMCITABINE", "max_clinical_stage": "PHASE_3"},
        {"drug_id": "CHEMBL521686", "drug_name": "OLAPARIB", "max_clinical_stage": "PHASE_2"},
        {"drug_id": "CHEMBL_MIXED", "drug_name": "MIXED", "max_clinical_stage": "PHASE_2"},
        {"drug_id": "CHEMBL_TRIAL", "drug_name": "TRIAL", "max_clinical_stage": "PHASE_2"},
    ]
    monkeypatch.setattr(more, "get_disease_drug_records", lambda efo_id: {
        "disease_id": efo_id, "disease_name": "PDAC", "total_drug_count": 4,
        "fetched_drug_count": 4, "drugs": [dict(d) for d in drugs],
    })
    monkeypatch.setattr(more, "get_disease_lineage", lambda efo_id: LINEAGE)

    def indications(chembl_id):
        if chembl_id in fail:
            raise OpenTargetsError("drug down")
        return {"indications": INDICATIONS[chembl_id]}

    monkeypatch.setattr(more, "get_drug_indications_by_id", indications)


def _run(filters):
    ctx = StepContext(step_id="s", operation="retrieve_disease_drugs", entities={},
                      board={"resolved_disease": {"d": {"id": PDAC, "name": "PDAC"}}}, filters=filters)
    return ADAPTERS["retrieve_disease_drugs"].run(ctx)


def test_the_approval_filter_keeps_approved_drugs_and_lists_the_rest(monkeypatch):
    _stub(monkeypatch)
    result = _run({"approved_for_index_disease": True})
    found = result.payload["by_disease"][PDAC]
    kept = {d["drug_name"]: (d["approval_state"], d["state_source"]) for d in found["drugs"]}
    assert kept == {
        "GEMCITABINE": ("approved", "official_label"),
        "OLAPARIB": ("approved_with_conditions", "official_label"),
    }
    report = found["approval_filter"]
    assert [d["drug_name"] for d in report["unknown"]] == ["MIXED"]
    assert [d["drug_name"] for d in report["not_approved"]] == ["TRIAL"]
    label_only = {d["drug_name"] for d in report["label_only_approved"]}
    assert "DARAXONRASIB" in label_only and "GEMCITABINE" not in label_only
    assert result.status == "success"
    assert any("approved_for_index_disease" in note for note in result.payload["limitations"])
    OUTPUT_MODELS["retrieve_disease_drugs"].model_validate(result.payload)


def test_without_the_filter_every_record_is_listed(monkeypatch):
    _stub(monkeypatch)
    found = _run({}).payload["by_disease"][PDAC]
    assert len(found["drugs"]) == 4 and "approval_filter" not in found


def test_a_drug_whose_indications_fail_is_reported(monkeypatch):
    _stub(monkeypatch, fail={"CHEMBL_TRIAL"})
    result = _run({"approved_for_index_disease": True})
    assert result.status == "partial_error" and "CHEMBL_TRIAL" in result.error


def test_the_filter_fails_loudly_without_the_ontology(monkeypatch):
    _stub(monkeypatch)

    def down(efo_id):
        raise OpenTargetsError("lineage down")

    monkeypatch.setattr(more, "get_disease_lineage", down)
    result = _run({"approved_for_index_disease": True})
    assert result.status == "error" and "lineage down" in result.error


# --- direct and indirect association scores (decision of 2026-11-22) --------

import execution.adapters as adapters_module  # noqa: E402
from planner_acceptance import load_acceptance_cases  # noqa: E402
from slot_planner import assemble_plan, expected_slots  # noqa: E402

FIXTURE = "tests/fixtures/planner_acceptance_cases.json"


def _label_plan(case_id):
    case = next(c for c in load_acceptance_cases(FIXTURE) if c.case_id == case_id)
    return assemble_plan(case.question, expected_slots(case))[0]


def _scopes(plan):
    return {s.operation: s.filters.get("association_scope") for s in plan.plan_steps
            if s.operation in {"discover_targets", "discover_targets_per_disease", "retrieve_associated_diseases"}}


def test_rankings_use_direct_scores():
    assert _scopes(_label_plan("kras_associated_diseases")) == {"retrieve_associated_diseases": "direct"}


def test_lists_intersections_and_thresholds_keep_the_source_default():
    assert _scopes(_label_plan("pdac_known_targets")) == {"discover_targets": None}
    assert _scopes(_label_plan("pdac_nsclc_shared_targets")) == {"discover_targets_per_disease": None}
    assert _scopes(_label_plan("pdac_score_tractability_filter")) == {"discover_targets": None}


def test_discover_targets_passes_and_reports_the_scope(monkeypatch):
    seen = {}

    def fake(name, top_n=10, disease_id=None, indirect=True):
        seen["indirect"] = indirect
        return {"returned_target_count": 0, "total_associated_target_count": 0, "targets": [],
                "association_scope": "indirect" if indirect else "direct"}

    monkeypatch.setattr(adapters_module, "discover_disease_targets", fake)
    board = {"resolved_disease": {"d": {"id": PDAC, "name": "PDAC"}}}

    def run(filters):
        ctx = StepContext(step_id="s", operation="discover_targets", entities={}, board=board, filters=filters)
        return ADAPTERS["discover_targets"].run(ctx)

    assert run({}).payload["association_scope"] == "indirect" and seen["indirect"] is True
    assert run({"association_scope": "direct"}).payload["association_scope"] == "direct"
    assert seen["indirect"] is False
    bad = run({"association_scope": "both"})
    assert bad.status == "error" and "association_scope" in bad.error
