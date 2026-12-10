"""Trial interventions resolved to drug IDs, and the mechanism step reading them."""

import execution.external_source_adapters as trials_module
import execution.more_adapters as more
from execution.adapters import ADAPTERS
from execution.contracts import StepContext
from execution.records import OUTPUT_MODELS
from query_opentargets import OpenTargetsError

GEMCITABINE = {"id": "CHEMBL888", "name": "GEMCITABINE"}
NAB_PACLITAXEL = {"id": "CHEMBL3545252", "name": "PACLITAXEL ALBUMIN-BOUND"}


def _trial(nct_id, *interventions):
    return {
        "nct_id": nct_id,
        "title": nct_id,
        "status": "RECRUITING",
        "phases": ["PHASE2"],
        "arm_groups": [{"label": "A", "type": "EXPERIMENTAL"}],
        "interventions": [
            {"name": name, "type": kind, "arm_group_labels": ["A"]} for name, kind in interventions
        ],
    }


TRIALS = {
    "queries": {
        "disease": {
            "items": [
                _trial("NCT1", ("Gemcitabine", "DRUG"), ("Nab-paclitaxel", "DRUG")),
                _trial("NCT2", ("Gemcitabine Hydrochloride", "DRUG"), ("FOLFIRINOX", "DRUG")),
                _trial("NCT3", ("Gemcitabine", "DRUG"), ("Stereotactic radiation", "RADIATION")),
                _trial("NCT4", ("Placebo", "DRUG")),
            ]
        }
    },
    "truncated": False,
}

# Search hits as Open Targets returns them: a hit that carries the name, or
# hits whose exact synonyms list it.
HITS = {
    "Gemcitabine": [GEMCITABINE],
    "Gemcitabine Hydrochloride": [{**GEMCITABINE, "synonyms": ["Gemcitabine hydrochloride"]}],
    "Nab-paclitaxel": [{**NAB_PACLITAXEL, "synonyms": ["nab-paclitaxel"]}],
    "FOLFIRINOX": [{"id": "CHEMBL1", "name": "FLUOROURACIL", "synonyms": []}],
    "Placebo": [],
}


def _search(name, entity, limit=5):
    assert entity == "drug"
    return [dict(hit) for hit in HITS[name]]


def _ctx(operation, board=None, inputs=None):
    return StepContext(
        step_id="s", operation=operation, entities={}, board=board or {}, inputs=inputs or {}
    )


def _run_interventions(monkeypatch, search=_search):
    monkeypatch.setattr(trials_module, "search_entity_candidates", search)
    return ADAPTERS["retrieve_interventions"].run(
        _ctx("retrieve_interventions", inputs={"trials": TRIALS})
    )


def test_interventions_are_resolved_to_drug_ids(monkeypatch):
    result = _run_interventions(monkeypatch)

    assert result.status == "success"
    assert result.provides == ["intervention_evidence"]
    OUTPUT_MODELS["retrieve_interventions"].model_validate(result.payload)
    drugs = result.payload["drugs"]
    # Two spellings of gemcitabine are one drug, in three trials.
    assert drugs[0] == {
        "id": "CHEMBL888",
        "name": "GEMCITABINE",
        "intervention_names": ["Gemcitabine", "Gemcitabine Hydrochloride"],
        "trial_count": 3,
        "tested_trial_count": 3,
    }
    assert [d["id"] for d in drugs] == ["CHEMBL888", "CHEMBL3545252"]
    lookup = result.payload["drug_lookup"]
    # A regimen and a placebo are listed, never guessed; radiation is not a drug.
    assert sorted(lookup["unresolved"]) == ["FOLFIRINOX", "Placebo"]
    assert lookup["intervention_names"] == 5 and lookup["resolved"] == 3
    assert "Stereotactic radiation" not in str(lookup)


def test_a_failed_lookup_is_a_partial_error(monkeypatch):
    def search(name, entity, limit=5):
        if name == "Nab-paclitaxel":
            raise OpenTargetsError("timeout")
        return _search(name, entity, limit)

    result = _run_interventions(monkeypatch, search)

    assert result.status == "partial_error"
    assert result.payload["drug_lookup"]["failed"] == {"Nab-paclitaxel": "timeout"}
    assert [d["id"] for d in result.payload["drugs"]] == ["CHEMBL888"]


def test_names_past_the_cap_are_listed_as_not_searched(monkeypatch):
    monkeypatch.setattr(trials_module, "MAX_INTERVENTION_LOOKUPS", 1)
    result = _run_interventions(monkeypatch)

    assert result.status == "partial_truncated" and result.truncated
    lookup = result.payload["drug_lookup"]
    assert lookup["searched"] == 1  # the most-used name: Gemcitabine, two trials
    assert len(lookup["not_searched"]) == 4


def test_mechanisms_read_the_drugs_resolved_from_interventions(monkeypatch):
    evidence = _run_interventions(monkeypatch).payload
    asked = []

    def targets(drug_id):
        asked.append(drug_id)
        return {"drug_id": drug_id, "drug_type": "Small molecule", "targets": []}

    monkeypatch.setattr(more, "get_drug_targets_by_id", targets)
    result = ADAPTERS["retrieve_mechanisms_and_modalities"].run(
        _ctx("retrieve_mechanisms_and_modalities", board={"intervention_evidence": evidence})
    )

    assert result.status == "success", result.error
    assert asked == ["CHEMBL888", "CHEMBL3545252"]
    assert result.payload["by_drug"]["CHEMBL888"]["modality"] == "Small molecule"


def test_target_drug_records_still_come_first(monkeypatch):
    evidence = _run_interventions(monkeypatch).payload
    asked = []
    monkeypatch.setattr(
        more,
        "get_drug_targets_by_id",
        lambda drug_id: asked.append(drug_id) or {"drug_id": drug_id, "targets": []},
    )
    board = {
        "intervention_evidence": evidence,
        "target_drug_evidence": {"by_target": {"T": {"drugs": [{"drug_id": "CHEMBL25"}]}}},
    }
    ADAPTERS["retrieve_mechanisms_and_modalities"].run(
        _ctx("retrieve_mechanisms_and_modalities", board=board)
    )
    assert asked == ["CHEMBL25"]


def _arm_trial(nct_id, arms, interventions):
    return {
        "nct_id": nct_id,
        "title": nct_id,
        "status": "RECRUITING",
        "phases": ["PHASE2"],
        "arm_groups": [{"label": label, "type": kind} for label, kind in arms],
        "interventions": [
            {"name": name, "type": "DRUG", "arm_group_labels": labels} for name, labels in interventions
        ],
    }


def test_comparator_and_background_drugs_are_not_drugs_the_trial_tests(monkeypatch):
    trials = {"queries": {"disease": {"items": [
        # Nab-paclitaxel plus gemcitabine against gemcitabine alone: gemcitabine
        # is background therapy, nab-paclitaxel is tested.
        _arm_trial("NCT9", [("A", "EXPERIMENTAL"), ("B", "ACTIVE_COMPARATOR")],
                   [("Nab-paclitaxel", ["A"]), ("Gemcitabine", ["A", "B"])]),
    ]}}, "truncated": False}
    monkeypatch.setattr(trials_module, "search_entity_candidates", _search)
    result = ADAPTERS["retrieve_interventions"].run(
        _ctx("retrieve_interventions", inputs={"trials": trials})
    )
    roles = {i["name"]: i["role"] for i in result.payload["trials"][0]["interventions"]}
    assert roles == {"Nab-paclitaxel": "experimental", "Gemcitabine": "background"}
    assert [d["name"] for d in result.payload["drugs"]] == ["PACLITAXEL ALBUMIN-BOUND"]
    assert [d["name"] for d in result.payload["comparator_only_drugs"]] == ["GEMCITABINE"]
    OUTPUT_MODELS["retrieve_interventions"].model_validate(result.payload)
