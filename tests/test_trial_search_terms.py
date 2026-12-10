"""Trial searches use a disease's exact synonyms and fetch every trial found."""

import execution.external_source_adapters as external
import query_clinicaltrials
from execution.adapters import ADAPTERS
from execution.contracts import StepContext
from query_opentargets import OpenTargetsError

PDAC = {"id": "MONDO_0005192", "name": "exocrine pancreatic carcinoma", "symbol": "", "entity_type": "disease"}


def _ctx(filters=None):
    return StepContext(
        step_id="s", operation="retrieve_clinical_trials", entities={},
        board={"resolved_disease": {"d": PDAC}}, filters=filters or {},
    )


def test_a_disease_is_searched_by_its_name_and_exact_synonyms(monkeypatch):
    monkeypatch.setattr(external, "get_disease_exact_synonyms", lambda efo_id: [
        "pancreatic carcinoma",
        "Exocrine Pancreatic Carcinoma",  # the name again
        "pancreatic cancer (not islets)",  # brackets break the OR syntax
        "胰臟癌",
    ])
    assert external._disease_term_groups(_ctx()) == [
        ["exocrine pancreatic carcinoma", "pancreatic carcinoma"]
    ]


def test_without_synonyms_the_name_alone_is_searched(monkeypatch):
    def down(efo_id):
        raise OpenTargetsError("timeout")

    monkeypatch.setattr(external, "get_disease_exact_synonyms", down)
    assert external._disease_term_groups(_ctx()) == [["exocrine pancreatic carcinoma"]]


def test_the_trial_step_asks_for_every_trial_with_or_joined_terms(monkeypatch):
    monkeypatch.setattr(external, "get_disease_exact_synonyms", lambda efo_id: ["pancreatic carcinoma"])
    asked = {}

    def fake_search(statuses=None, max_results=0, **kwargs):
        asked.update(kwargs, statuses=statuses, max_results=max_results)
        return {"total_count": 0, "returned_count": 0, "truncated": False, "items": []}

    monkeypatch.setattr(external, "search_trials", fake_search)
    ADAPTERS["retrieve_clinical_trials"].run(_ctx({"trial_status": {"in": ["RECRUITING"]}}))
    assert asked == {
        "condition": "(exocrine pancreatic carcinoma) OR (pancreatic carcinoma)",
        "statuses": ["RECRUITING"],
        "max_results": external.MAX_TRIALS_PER_QUERY,
    }
    assert external.MAX_TRIALS_PER_QUERY >= 1000


def test_trial_pages_carry_only_the_parsed_fields(monkeypatch):
    calls = []

    def fake_get(url, params):
        calls.append(dict(params))
        return {"totalCount": 0, "studies": []}

    monkeypatch.setattr(query_clinicaltrials, "get_json", fake_get)
    query_clinicaltrials.search_trials(condition="x", max_results=2000)
    assert calls[0]["pageSize"] == 1000
    assert "protocolSection.armsInterventionsModule" in calls[0]["fields"]
