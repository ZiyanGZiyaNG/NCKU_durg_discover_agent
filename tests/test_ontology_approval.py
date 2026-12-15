"""Approval checks across the disease ontology (review of 2026-11-22).

ChEMBL records olaparib's and erlotinib's pancreatic-cancer approvals on
"pancreatic neoplasm" (MONDO_0021040), an ancestor of PDAC (MONDO_0005184),
where PDAC itself shows PHASE_2 and PHASE_1_2 (Open Targets 26.09).
"""

from execution import trial_analysis_adapters as trials
from execution.analysis import classify_indication
from execution.contracts import StepContext
from execution.records import OUTPUT_MODELS
from query_opentargets import OpenTargetsError

PDAC, NEOPLASM, SUBTYPE = "MONDO_0005184", "MONDO_0021040", "MONDO_SUBTYPE"
EXOCRINE = "MONDO_0005192"  # exocrine pancreatic carcinoma: a specific term
LINEAGE = {
    "disease_id": PDAC,
    "disease_name": "pancreatic ductal adenocarcinoma",
    "ancestor_ids": [EXOCRINE, NEOPLASM, "MONDO_0009831"],
    "descendant_ids": [SUBTYPE],
}


def _row(disease_id, stage, name=None):
    return {"disease_id": disease_id, "disease_name": name or disease_id, "max_clinical_stage": stage}


def test_an_approval_on_a_narrower_subtype_is_reported_on_its_own():
    result = classify_indication([_row(SUBTYPE, "APPROVAL", "a PDAC subtype")], PDAC, [NEOPLASM], [SUBTYPE])
    assert result["status"] == "approved_on_narrower_term"
    assert result["narrower_approvals"] == [{"disease_id": SUBTYPE, "disease_name": "a PDAC subtype"}]
    assert result["broader_approvals"] == []


def test_a_reviewed_broader_approval_still_comes_before_a_narrower_one():
    from execution.analysis import APPROVAL_SCOPES

    exocrine = "MONDO_0005192"  # a specific term in PDAC's reviewed scope
    rows = [_row(exocrine, "APPROVAL"), _row(SUBTYPE, "APPROVAL")]
    result = classify_indication(rows, PDAC, [exocrine], [SUBTYPE], APPROVAL_SCOPES[PDAC])
    assert result["status"] == "approved_on_broader_term"


def test_an_unreviewed_broader_approval_does_not_hide_a_narrower_one():
    # gemcitabine on malignant pancreatic neoplasm: approved on "neoplasm"
    # (an ancestor with no reviewed scope) and on exocrine pancreatic carcinoma
    rows = [_row("MONDO_0005070", "APPROVAL", "neoplasm"), _row(SUBTYPE, "APPROVAL", "a subtype")]
    result = classify_indication(rows, "MONDO_NO_SCOPE", ["MONDO_0005070"], [SUBTYPE])
    assert result["status"] == "approved_on_narrower_term"
    assert result["broader_approvals"] == [{"disease_id": "MONDO_0005070", "disease_name": "neoplasm"}]


def _board():
    def stage(drug_id, phase):
        return {"drug_id": drug_id, "max_clinical_stage": phase}

    def approvals(*rows):
        return {"drug_name": "", "indications": list(rows), "fetched_indication_count": len(rows),
                "total_indication_count": len(rows)}

    return {
        "resolved_disease": {"disease_1": {"id": PDAC, "name": "pancreatic ductal adenocarcinoma"}},
        "clinical_stage_evidence": {"by_target": {
            "PARP1": {"stages_present": True, "drugs": [stage("OLAPARIB", "APPROVAL")]},
            "EGFR": {"stages_present": True, "drugs": [stage("ERLOTINIB", "APPROVAL")]},
            "T3": {"stages_present": True, "drugs": [stage("SUBTYPE_DRUG", "APPROVAL"),
                                                      stage("TRIAL_DRUG", "PHASE_3")]},
            "RRM1": {"stages_present": True, "drugs": [stage("GEMCITABINE", "APPROVAL")]},
            "MTOR": {"stages_present": True, "drugs": [stage("EVEROLIMUS", "APPROVAL")]},
            "T6": {"stages_present": True, "drugs": [stage("MIXED_DRUG", "APPROVAL")]},
        }},
        "approval_evidence": {"by_drug": {
            "OLAPARIB": approvals(_row(PDAC, "PHASE_2"), _row(NEOPLASM, "APPROVAL", "pancreatic neoplasm")),
            "ERLOTINIB": approvals(_row(PDAC, "PHASE_1_2"), _row(NEOPLASM, "APPROVAL", "pancreatic neoplasm")),
            "SUBTYPE_DRUG": approvals(_row(SUBTYPE, "APPROVAL", "a PDAC subtype")),
            "TRIAL_DRUG": approvals(_row(PDAC, "PHASE_3")),
            "GEMCITABINE": approvals(_row(EXOCRINE, "APPROVAL", "exocrine pancreatic carcinoma")),
            "EVEROLIMUS": approvals(_row(NEOPLASM, "APPROVAL", "pancreatic neoplasm")),  # pNET
            "MIXED_DRUG": approvals(_row(NEOPLASM, "APPROVAL", "pancreatic neoplasm")),  # no label row
        }, "failed_drugs": {}},
    }


def _run(monkeypatch, lineage=LINEAGE):
    def fake(efo_id):
        if isinstance(lineage, Exception):
            raise lineage
        return lineage

    monkeypatch.setattr(trials, "get_disease_lineage", fake)
    ctx = StepContext(step_id="f", operation="filter_phase2_not_approved_for_disease",
                      entities={}, board=_board())
    return trials.FilterPhase2NotApprovedAdapter().run(ctx)


def test_phase2_filter_excludes_specific_and_subtype_approvals_and_flags_mixed_ones(monkeypatch):
    result = _run(monkeypatch)
    assert result.status == "success"
    reasons = {row["drug_id"]: row["reason"] for row in result.payload["excluded"]}
    # The four-state answer decides; a reviewed label row comes first.
    assert reasons == {
        "GEMCITABINE": "approved",  # label; database: exocrine pancreatic carcinoma
        "SUBTYPE_DRUG": "approved_with_conditions",  # database: a subtype only
        "OLAPARIB": "approved_with_conditions",  # label: gBRCAm only
        "ERLOTINIB": "approved",  # label; database had it on a mixed term
    }
    excluded = {r["drug_id"]: r for r in result.payload["excluded"]}
    assert excluded["GEMCITABINE"]["approval_terms"] == [{"disease_id": EXOCRINE, "disease_name": "exocrine pancreatic carcinoma"}]
    assert excluded["OLAPARIB"]["state_source"] == "official_label"
    assert any("gBRCAm" in c for c in excluded["OLAPARIB"]["conditions"])
    assert excluded["SUBTYPE_DRUG"]["state_source"] == "database"
    # "pancreatic neoplasm" holds PDAC drugs and pNET drugs alike: without a
    # label row the pair is kept as unknown; everolimus's label is pNET only.
    kept = {
        r["drug_id"]: (r["approval_status"], r["approval_state"], r["state_source"])
        for r in result.payload["records"]
    }
    assert kept == {
        "EVEROLIMUS": ("approved_on_mixed_term", "not_approved", "official_label"),
        "MIXED_DRUG": ("approved_on_mixed_term", "unknown", "database"),
        "TRIAL_DRUG": ("studied_not_approved", "not_approved", "database"),
    }
    everolimus = next(r for r in result.payload["records"] if r["drug_id"] == "EVEROLIMUS")
    assert everolimus["approval_terms"] == [{"disease_id": NEOPLASM, "disease_name": "pancreatic neoplasm"}]
    OUTPUT_MODELS["filter_phase2_not_approved_for_disease"].model_validate(result.payload)


def test_phase2_filter_fails_loudly_without_the_ontology(monkeypatch):
    result = _run(monkeypatch, OpenTargetsError("lineage down"))
    assert result.status == "error" and "lineage down" in result.error


def test_an_approval_on_neoplasm_alone_does_not_cover_pdac():
    from execution.analysis import APPROVAL_SCOPES

    rows = [_row(PDAC, "PHASE_1_2"), _row("MONDO_0005070", "APPROVAL", "neoplasm")]  # adagrasib
    ancestors = [NEOPLASM, "MONDO_0005070"]
    unscoped = classify_indication(rows, PDAC, ancestors)
    scoped = classify_indication(rows, PDAC, ancestors, [], APPROVAL_SCOPES[PDAC])
    assert unscoped["status"] == "approved_on_broader_term"  # old behaviour, reader judges
    assert scoped["status"] == "studied_not_approved"
    assert scoped["generic_approvals"] == [{"disease_id": "MONDO_0005070", "disease_name": "neoplasm"}]


def test_without_a_reviewed_scope_a_broader_approval_is_kept_and_flagged(monkeypatch):
    other = dict(LINEAGE, disease_id="MONDO_OTHER")
    board = _board()
    board["resolved_disease"] = {"disease_1": {"id": "MONDO_OTHER", "name": "other"}}
    for entry in board["approval_evidence"]["by_drug"].values():
        for row in entry["indications"]:
            if row["disease_id"] == PDAC:
                row["disease_id"] = "MONDO_OTHER"
    monkeypatch.setattr(trials, "get_disease_lineage", lambda efo_id: other)
    ctx = StepContext(step_id="f", operation="filter_phase2_not_approved_for_disease",
                      entities={}, board=board)
    result = trials.FilterPhase2NotApprovedAdapter().run(ctx)
    kept = {r["drug_id"]: r["approval_status"] for r in result.payload["records"]}
    assert kept["OLAPARIB"] == "approved_on_broader_term"  # kept, flagged, not excluded


# ------------------------------------------------------------ empty threshold results

from execution.adapters import FilterTargetsAdapter


def test_an_empty_threshold_result_shows_its_work():
    # PDAC in Open Targets 26.09: the highest association score is 0.529.
    scores = [("KRAS", 0.529), ("TP53", 0.499), ("CDKN2A", 0.496), ("POLE", 0.487), ("POLD1", 0.486),
              ("SMAD4", 0.47), ("T7", 0.46), ("T8", 0.45), ("T9", 0.44), ("T10", 0.43)]
    candidates = {
        "returned_target_count": 10, "total_associated_target_count": 7656, "limitations": [],
        "targets": [{"target_id": s, "target_symbol": s, "target_name": s, "rank": i,
                     "overall_association_score": v} for i, (s, v) in enumerate(scores, 1)],
    }
    ctx = StepContext(step_id="f", operation="filter_targets", entities={},
                      filters={"overall_association_score": {"gt": 0.7}},
                      board={"target_candidates": candidates})
    result = FilterTargetsAdapter().run(ctx)

    assert result.status == "no_records"
    (report,) = result.payload["threshold_report"]
    assert report["rows_scanned"] == 10 and report["rows_passing"] == 0
    assert report["observed_max"] == 0.529
    assert [row["target_symbol"] for row in report["nearest_not_passing"]][:2] == ["KRAS", "TP53"]
    assert (report["source_rows_fetched"], report["source_rows_total"]) == (10, 7656)
    assert report["source_complete"] is False
    # Rows come sorted by score and the fetch reached below 0.7, so nothing
    # unfetched can pass: the empty result holds despite the partial fetch.
    assert report["threshold_covered_by_fetch"] is True
    OUTPUT_MODELS["filter_targets"].model_validate(result.payload)


def test_a_fetch_that_stops_above_the_threshold_is_not_covered():
    candidates = {
        "returned_target_count": 2, "total_associated_target_count": 500, "limitations": [],
        "targets": [{"target_id": s, "target_symbol": s, "target_name": s, "rank": i,
                     "overall_association_score": v} for i, (s, v) in enumerate([("A", 0.95), ("B", 0.91)], 1)],
    }
    ctx = StepContext(step_id="f", operation="filter_targets", entities={},
                      filters={"overall_association_score": {"gt": 0.9}},
                      board={"target_candidates": candidates})
    (report,) = FilterTargetsAdapter().run(ctx).payload["threshold_report"]
    assert report["rows_passing"] == 2 and report["threshold_covered_by_fetch"] is False


def test_salt_form_indications_are_merged_into_the_parent(monkeypatch):
    import query_opentargets as ot

    def fake(query, variables):
        def rows(*items):
            return {"count": len(items), "rows": [
                {"maxClinicalStage": stage, "disease": {"id": d, "name": d}} for d, stage in items]}
        return {"drug": {
            "id": "CHEMBL888", "name": "GEMCITABINE",
            "indications": rows(("MONDO_0005192", "PHASE_3"), ("MONDO_0005184", "PHASE_3")),
            "childMolecules": [{"id": "CHEMBL1637", "name": "GEMCITABINE HYDROCHLORIDE",
                                "indications": rows(("MONDO_0005192", "APPROVAL"))}],
        }}

    monkeypatch.setattr(ot, "_graphql", fake)
    result = ot.get_drug_indications_by_id("CHEMBL888")
    by_disease = {row["disease_id"]: row for row in result["indications"]}
    assert by_disease["MONDO_0005192"]["max_clinical_stage"] == "APPROVAL"
    assert by_disease["MONDO_0005192"]["via_molecule"] == {"id": "CHEMBL1637", "name": "GEMCITABINE HYDROCHLORIDE"}
    assert "via_molecule" not in by_disease["MONDO_0005184"]
    assert result["total_indication_count"] == 3 and len(result["indications"]) == 2


def test_a_salt_asked_for_directly_reads_its_parents_indications(monkeypatch):
    # afatinib dimaleate holds no approval of its own; asked by its own id it
    # used to read "studied, not approved" while afatinib read approved.
    import query_opentargets as ot

    def rows(*items):
        return {"count": len(items), "rows": [
            {"maxClinicalStage": stage, "disease": {"id": d, "name": d}} for d, stage in items]}

    records = {
        "CHEMBL1173655": {
            "id": "CHEMBL1173655", "name": "AFATINIB", "parentMolecule": None,
            "indications": rows(("EFO_0003060", "APPROVAL")),
            "childMolecules": [{"id": "CHEMBL2105712", "name": "AFATINIB DIMALEATE",
                                "indications": rows(("MONDO_0009831", "PHASE_2"))}],
        },
        "CHEMBL2105712": {
            "id": "CHEMBL2105712", "name": "AFATINIB DIMALEATE",
            "parentMolecule": {"id": "CHEMBL1173655", "name": "AFATINIB"},
            "indications": rows(("MONDO_0009831", "PHASE_2")), "childMolecules": [],
        },
    }
    asked = []

    def fake(query, variables):
        asked.append(variables["chemblId"])
        return {"drug": records[variables["chemblId"]]}

    monkeypatch.setattr(ot, "_graphql", fake)
    salt = ot.get_drug_indications_by_id("CHEMBL2105712")
    parent = ot.get_drug_indications_by_id("CHEMBL1173655")
    assert asked == ["CHEMBL2105712", "CHEMBL1173655", "CHEMBL1173655"]
    # same active moiety, same indications
    assert {r["disease_id"]: r["max_clinical_stage"] for r in salt["indications"]} == {
        r["disease_id"]: r["max_clinical_stage"] for r in parent["indications"]}
    assert salt["indications"] and any(
        r["max_clinical_stage"] == "APPROVAL" for r in salt["indications"])
    # the drug asked for keeps its own identity; the parent is named
    assert salt["drug_id"] == "CHEMBL2105712" and salt["drug_name"] == "AFATINIB DIMALEATE"
    assert salt["parent_molecule"] == {"id": "CHEMBL1173655", "name": "AFATINIB"}
    assert "parent_molecule" not in parent


def test_phase2_uses_the_drug_maximum_and_lists_phase_1_2_apart(monkeypatch):
    # Decision of 2026-11-22: the drug's highest stage in any indication counts;
    # a drug whose highest stage is Phase 1/2 is not counted, but listed.
    monkeypatch.setattr(trials, "get_disease_lineage", lambda efo_id: LINEAGE)
    board = _board()
    board["clinical_stage_evidence"]["by_target"]["T7"] = {"stages_present": True, "drugs": [
        {"drug_id": "ROW_LOW", "max_clinical_stage": "PHASE_1", "drug_max_clinical_stage": "PHASE_3"},
        {"drug_id": "P12", "max_clinical_stage": "PHASE_1_2", "drug_max_clinical_stage": "PHASE_1_2"},
        {"drug_id": "P23", "max_clinical_stage": "PHASE_2_3"},
    ]}
    ctx = StepContext(step_id="f", operation="filter_phase2_not_approved_for_disease",
                      entities={}, board=board)
    result = trials.FilterPhase2NotApprovedAdapter().run(ctx)
    kept = {r["drug_id"]: r for r in result.payload["records"]}
    assert kept["ROW_LOW"]["max_clinical_stage"] == "PHASE_3"
    assert kept["ROW_LOW"]["stage_basis"] == "drug_maximum"
    assert kept["P23"]["stage_basis"] == "target_drug_row"
    reasons = {r["drug_id"]: r["reason"] for r in result.payload["excluded"]}
    assert reasons["P12"] == "phase_1_2_only"
    assert result.payload["phase_1_2_only_count"] == 1
    assert "Phase 1/2" in result.payload["phase_definition"]
    OUTPUT_MODELS["filter_phase2_not_approved_for_disease"].model_validate(result.payload)
