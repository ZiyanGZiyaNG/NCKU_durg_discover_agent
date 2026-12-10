from execution.labels import bare_ids, collect_names, with_id_names

BOARD = {
    "target_candidates": {
        "targets": [
            {"target_id": "ENSG1", "target_symbol": "KRAS", "target_name": "KRAS proto-oncogene"},
            {"target_id": "ENSG2", "target_symbol": "", "target_name": "tumor protein p53"},
        ]
    },
    "target_drug_evidence": {
        "by_target": {"ENSG1": {"drugs": [{"drug_id": "CHEMBL9", "drug_name": "SOTORASIB"}]}}
    },
    "resolved_disease": {"disease_1": {"id": "MONDO_1", "name": "pancreatic cancer", "symbol": ""}},
}


def test_names_come_from_any_record_that_gives_them():
    names = collect_names(BOARD, {"d": {"entity_id": "EFO_7", "canonical_name": "a disease"}})
    # A symbol is preferred; a missing symbol falls back to the name.
    assert names["ENSG1"] == "KRAS"
    assert names["ENSG2"] == "tumor protein p53"
    assert names["CHEMBL9"] == "SOTORASIB"
    assert names["MONDO_1"] == "pancreatic cancer"
    assert names["EFO_7"] == "a disease"


def test_only_ids_listed_without_their_name_are_bare():
    names = collect_names(BOARD)
    payload = {
        "kept_target_ids": ["ENSG2", "not-an-id"],
        "by_drug": {"CHEMBL9": {"stage": "APPROVAL"}},
        "excluded": [{"target_id": "ENSG1", "drug_id": "CHEMBL9", "reason": "approved"}],
        "rows": [{"target_id": "ENSG1", "target_symbol": "KRAS"}],
    }
    assert bare_ids(payload, names) == ["ENSG2", "CHEMBL9", "ENSG1"]


def test_a_payload_gets_names_for_its_bare_ids_and_is_otherwise_unchanged():
    payload = {"kept_target_ids": ["ENSG1", "ENSG2"], "count": 2}
    labelled = with_id_names(payload, BOARD)
    assert labelled == {**payload, "id_names": {"ENSG1": "KRAS", "ENSG2": "tumor protein p53"}}
    assert "id_names" not in payload


def test_a_payload_with_every_id_named_gets_no_names_field():
    payload = {"rows": [{"target_id": "ENSG1", "target_symbol": "KRAS"}]}
    assert with_id_names(payload, BOARD) is payload
    assert with_id_names(None, BOARD) is None
