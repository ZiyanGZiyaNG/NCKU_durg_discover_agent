"""mechanism_priority_v1: one category per drug from its modality, its ATC code
and its recorded targets (the rule the answer sheet defines)."""

import pytest
import requests

import execution.more_adapters as more
import query_chembl
import query_opentargets
from execution.adapters import ADAPTERS
from execution.contracts import StepContext
from execution.records import OUTPUT_MODELS
from execution.trial_analysis_adapters import _drug_category


def _drug(drug_type, symbols=(), atc=None, mechanisms=None):
    record = {
        "drug_id": "D",
        "drug_name": "D",
        "drug_type": drug_type,
        "modality": drug_type,
        "targets": [{"target_id": s, "target_symbol": s, "target_name": s} for s in symbols],
        "mechanisms": mechanisms
        if mechanisms is not None
        else ([{"action_type": "INHIBITOR", "mechanism_of_action": "x", "target_ids": list(symbols)}] if symbols else []),
    }
    if atc is not None:
        record["atc_codes"] = list(atc)
    return record


@pytest.mark.parametrize(
    "drug, category",
    [
        (_drug("Cell", ["CD19"]), "cell_therapy"),
        (_drug("Antibody", ["PDCD1"]), "immune_mechanism"),
        (_drug("Protein", ["CD274", "TGFB1"]), "immune_mechanism"),
        (_drug("Antibody", atc=["L01FF02"], mechanisms=[]), "immune_mechanism"),
        (_drug("Antibody", ["CD3E", "MSLN"]), "immune_mechanism"),
        # The ADC's payload acts on TOP1, but adc comes first.
        (_drug("Antibody drug conjugate", ["TACSTD2", "TOP1"]), "adc"),
        (_drug("Antibody", ["EGFR"]), "other_antibody"),
        (_drug("Antibody"), "other_antibody"),
        (_drug("Small molecule", ["KRAS"], atc=["L01XX77"]), "targeted_small_molecule"),
        (_drug("Small molecule", ["TUBB", "KDR"]), "targeted_small_molecule"),
        # An ATC cytotoxic class decides even when the recorded target is not one.
        (_drug("Small molecule", ["DNMT1"], atc=["L01BC07"]), "chemotherapy"),
        (_drug("Small molecule", atc=["L01XA01"]), "chemotherapy"),
        (_drug("Small molecule", ["TOP1"]), "chemotherapy"),
        (_drug("Small molecule", ["RRM1", "POLA1", "PRIM1"]), "chemotherapy"),
        (_drug("Small molecule", ["PRKAA1"], atc=["A10BA02"]), "other"),
        (_drug("Small molecule", mechanisms=[{"action_type": "INHIBITOR", "mechanism_of_action": "HIV protease", "target_ids": []}]), "other"),
        (_drug("Small molecule"), "unclassified"),
        (_drug("Small molecule", atc=[]), "unclassified"),
        (_drug("Unknown"), "unclassified"),
        (_drug("Protein", ["MSLN"]), "other"),
        (_drug("Oligonucleotide", ["STAT3"]), "other"),
    ],
)
def test_each_drug_gets_the_first_category_that_fits(drug, category):
    assert _drug_category(drug)[0] == category


def test_classification_is_one_category_per_drug_and_counts_add_up():
    by_drug = {
        "A": {**_drug("Antibody", ["PDCD1"]), "drug_id": "A"},
        "B": {**_drug("Small molecule", ["KRAS"]), "drug_id": "B"},
        "C": {**_drug("Small molecule", ["TYMS"]), "drug_id": "C"},
        "E": {**_drug("Small molecule", ["EGFR"]), "drug_id": "E"},
        "F": {**_drug("Antibody"), "drug_id": "F"},
        "G": {**_drug("Small molecule"), "drug_id": "G"},
    }
    result = ADAPTERS["classify_mechanism_categories"].run(
        StepContext(step_id="s", operation="classify_mechanism_categories", entities={},
                    board={"mechanism_evidence": {"by_drug": by_drug, "failed_drugs": {}}})
    )
    payload = result.payload
    OUTPUT_MODELS["classify_mechanism_categories"].model_validate(payload)
    assert payload["rule_version"] == "mechanism_priority_v1"
    assert all(len(r["mechanism_categories"]) == 1 for r in payload["records"])
    assert payload["category_counts"] == {
        "targeted_small_molecule": 2, "immune_mechanism": 1, "other_antibody": 1,
        "chemotherapy": 1, "unclassified": 1,
    }
    assert sum(payload["category_counts"].values()) == payload["drug_count"] == 6
    text = " ".join(payload["limitations"])
    assert "1 antibodies have no mechanism record" in text
    assert "ATC codes were not retrieved" in text


def test_a_salt_without_a_mechanism_takes_its_parents(monkeypatch):
    parent_rows = [{
        "actionType": "INHIBITOR", "mechanismOfAction": "DNA topoisomerase I inhibitor",
        "targets": [{"id": "ENSG1", "approvedSymbol": "TOP1", "approvedName": "topoisomerase 1"}],
    }]
    monkeypatch.setattr(query_opentargets, "_graphql", lambda query, variables: {"drug": {
        "id": "SALT", "name": "IRINOTECAN HYDROCHLORIDE", "drugType": "Small molecule",
        "mechanismsOfAction": None,
        "parentMolecule": {"id": "PARENT", "mechanismsOfAction": {"rows": parent_rows}},
    }})
    record = query_opentargets.get_drug_targets_by_id("SALT")
    assert record["mechanism_count"] == 1 and record["mechanisms_from"] == "PARENT"
    assert [t["target_symbol"] for t in record["targets"]] == ["TOP1"]


def test_a_drug_with_its_own_mechanism_keeps_it(monkeypatch):
    own = [{"actionType": "INHIBITOR", "mechanismOfAction": "x",
            "targets": [{"id": "ENSG2", "approvedSymbol": "KRAS", "approvedName": "KRAS"}]}]
    monkeypatch.setattr(query_opentargets, "_graphql", lambda query, variables: {"drug": {
        "id": "D", "name": "D", "drugType": "Small molecule",
        "mechanismsOfAction": {"rows": own},
        "parentMolecule": {"id": "P", "mechanismsOfAction": {"rows": []}},
    }})
    record = query_opentargets.get_drug_targets_by_id("D")
    assert "mechanisms_from" not in record and record["targets"][0]["target_symbol"] == "KRAS"


def test_atc_codes_come_from_the_parent_when_the_salt_has_none(monkeypatch):
    molecules = {
        "SALT": {"molecule_chembl_id": "SALT", "atc_classifications": [],
                 "molecule_hierarchy": {"parent_chembl_id": "PARENT"}},
        "OWN": {"molecule_chembl_id": "OWN", "atc_classifications": ["L01XA01"],
                "molecule_hierarchy": {"parent_chembl_id": "OWN"}},
        "PARENT": {"molecule_chembl_id": "PARENT", "atc_classifications": ["L01CE02"],
                   "molecule_hierarchy": {"parent_chembl_id": "PARENT"}},
    }
    asked = []

    def fake_get(path, params):
        ids = params["molecule_chembl_id__in"].split(",")
        asked.append(ids)
        return {"molecules": [molecules[i] for i in ids if i in molecules]}

    monkeypatch.setattr(query_chembl, "_get", fake_get)
    classes = query_chembl.get_drug_classes(["SALT", "OWN", "MISSING"])
    assert classes == {
        "SALT": {"atc_codes": ["L01CE02"], "atc_from": "PARENT"},
        "OWN": {"atc_codes": ["L01XA01"], "atc_from": "OWN"},
    }
    assert asked == [["MISSING", "OWN", "SALT"], ["PARENT"]]


def _modality_ctx():
    board = {"resolved_drug": {"d1": {"id": "C1", "name": "A", "entity_type": "drug"},
                               "d2": {"id": "C2", "name": "B", "entity_type": "drug"}}}
    return StepContext(step_id="s", operation="retrieve_mechanisms_and_modalities",
                       entities={}, board=board)


def test_modality_step_carries_atc_codes(monkeypatch):
    monkeypatch.setattr(more, "get_drug_targets_by_id", lambda i: {**_drug("Small molecule"), "drug_id": i, "mechanism_count": 0})
    monkeypatch.setattr(more, "get_drug_classes", lambda ids: {"C1": {"atc_codes": ["L01XA01"], "atc_from": "C1"}})
    result = ADAPTERS["retrieve_mechanisms_and_modalities"].run(_modality_ctx())
    assert result.status == "success"
    assert result.payload["by_drug"]["C1"]["atc_codes"] == ["L01XA01"]
    # ChEMBL does not list C2: unknown, not an empty list.
    assert "atc_codes" not in result.payload["by_drug"]["C2"]


def test_a_chembl_outage_keeps_the_mechanisms_and_says_so(monkeypatch):
    monkeypatch.setattr(more, "get_drug_targets_by_id", lambda i: {**_drug("Small molecule", ["KRAS"]), "drug_id": i, "mechanism_count": 1})

    def down(ids):
        raise requests.HTTPError("500 Server Error")

    monkeypatch.setattr(more, "get_drug_classes", down)
    result = ADAPTERS["retrieve_mechanisms_and_modalities"].run(_modality_ctx())
    assert result.status == "partial_error"
    assert set(result.payload["by_drug"]) == {"C1", "C2"}
    assert "ATC lookup failed" in result.error
    assert "ATC codes are missing" in result.payload["limitations"][0]
    OUTPUT_MODELS["retrieve_mechanisms_and_modalities"].model_validate(result.payload)
