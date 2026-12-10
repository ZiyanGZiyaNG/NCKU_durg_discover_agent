from execution.adapters import _drugs_for_step
from execution.contracts import StepContext


def _ctx(board):
    return StepContext(
        step_id="s", operation="retrieve_approved_indications", entities={}, board=board
    )


def test_drugs_fall_back_to_target_drug_evidence():
    board = {
        "target_drug_evidence": {
            "by_target": {
                "T1": {"drugs": [{"drug_id": "D1", "drug_name": "a"}, {"drug_id": "D2"}]},
                "T2": {"drugs": [{"drug_id": "D1", "drug_name": "a"}]},
            }
        }
    }
    drugs = _drugs_for_step(_ctx(board))
    assert [d["id"] for d in drugs] == ["D1", "D2"]


def test_explicit_drugs_win():
    board = {
        "resolved_drug": {"entity_9": {"id": "X", "name": "x"}},
        "target_drug_evidence": {"by_target": {"T1": {"drugs": [{"drug_id": "D1"}]}}},
    }
    ctx = StepContext(
        step_id="s",
        operation="retrieve_approved_indications",
        entities={"entity_9": {"entity_type": "drug"}},
        board=board,
    )
    assert [d["id"] for d in _drugs_for_step(ctx)] == ["X"]


def test_no_drugs_gives_empty_list():
    assert _drugs_for_step(_ctx({})) == []


DISEASE_DRUGS = {"by_disease": {"MONDO_1": {"drugs": [{"drug_id": "D7", "drug_name": "seven"}]}}}
TARGET_DRUGS = {"by_target": {"T1": {"drugs": [{"drug_id": "D1", "drug_name": "one"}]}}}
INTERVENTION_DRUGS = {"drugs": [{"id": "D9", "name": "nine"}], "by_trial": {}}


def test_any_drug_list_gives_the_drugs():
    # However the plan reached the drugs: a disease's, a target's, or trial interventions'.
    for payload, capability, expected in (
        (DISEASE_DRUGS, "disease_drug_evidence", ["D7"]),
        (TARGET_DRUGS, "target_drug_evidence", ["D1"]),
        (INTERVENTION_DRUGS, "intervention_evidence", ["D9"]),
    ):
        assert [d["id"] for d in _drugs_for_step(_ctx({capability: payload}))] == expected


def test_the_drug_list_connected_to_the_step_wins():
    board = {"target_drug_evidence": TARGET_DRUGS, "disease_drug_evidence": DISEASE_DRUGS}
    ctx = StepContext(
        step_id="s", operation="retrieve_mechanisms_and_modalities", entities={},
        board=board, inputs={"retrieve_disease_drugs_2": DISEASE_DRUGS},
    )
    assert [d["id"] for d in _drugs_for_step(ctx)] == ["D7"]
    # Without a connected list, the first list on the board is used.
    assert [d["id"] for d in _drugs_for_step(_ctx(board))] == ["D1"]
