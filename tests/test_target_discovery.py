import json
from unittest.mock import patch

from agent import discovery_output_path, run_target_discovery_as_json
from query_opentargets import discover_disease_targets


@patch("query_opentargets._graphql")
@patch(
    "query_opentargets._search",
    return_value={"id": "MONDO_0004975", "name": "Alzheimer disease"},
)
def test_discovery_sorts_targets_and_preserves_datasource_scores(_search, graphql):
    graphql.return_value = {
        "disease": {
            "id": "MONDO_0004975",
            "name": "Alzheimer disease",
            "associatedTargets": {
                "count": 50,
                "rows": [
                    {
                        "target": {
                            "id": "ENSG2",
                            "approvedSymbol": "B",
                            "approvedName": "Target B",
                        },
                        "score": 0.7,
                        "datasourceScores": [{"id": "eva", "score": 0.8}],
                    },
                    {
                        "target": {
                            "id": "ENSG1",
                            "approvedSymbol": "A",
                            "approvedName": "Target A",
                        },
                        "score": 0.9,
                        "datasourceScores": [],
                    },
                ],
            },
        }
    }
    result = discover_disease_targets("Alzheimer's disease", top_n=2)
    assert result["targets"][0]["target_symbol"] == "A"
    assert result["targets"][0]["rank"] == 1
    assert result["targets"][1]["datasource_scores"][0]["datasource_id"] == "eva"
    assert result["total_associated_target_count"] == 50


@patch("agent1.discover_disease_targets")
def test_discovery_cli_json_has_strict_agent1_metadata(discover):
    discover.return_value = {
        "disease_query": "Alzheimer's disease",
        "disease_id": "MONDO_0004975",
        "disease_name": "Alzheimer disease",
        "requested_target_count": 10,
        "returned_target_count": 1,
        "total_associated_target_count": 1,
        "targets": [
            {
                "rank": 1,
                "target_id": "ENSG1",
                "target_symbol": "APP",
                "target_name": "amyloid beta precursor protein",
                "overall_association_score": 0.8,
                "datasource_scores": [],
            }
        ],
        "limitations": [],
    }
    payload = json.loads(run_target_discovery_as_json("Alzheimer's disease", 10))
    assert payload["producer"] == "agent1"
    assert payload["target_discovery"]["targets"][0]["target_symbol"] == "APP"


def test_discovery_filename_uses_disease_even_with_old_filename():
    result = discovery_output_path(
        "pancreatic cancer",
        10,
        r"D:\NCKU_Drug_Discovery\outputs\Alzheimer_top10_targets.json",
    )
    assert result == (
        r"D:\NCKU_Drug_Discovery\outputs\pancreatic_cancer_top10_targets.json"
    )


def test_discovery_filename_sanitizes_apostrophe():
    result = discovery_output_path("Alzheimer's disease", 10, None)
    assert result == "Alzheimer_s_disease_top10_targets.json"


def test_discovery_existing_output_directory_is_not_replaced_by_parent():
    result = discovery_output_path(
        "pancreatic cancer",
        10,
        r"D:\NCKU_Drug_Discovery\outputs",
    )
    assert result == (
        r"D:\NCKU_Drug_Discovery\outputs\pancreatic_cancer_top10_targets.json"
    )


def test_discovery_filename_uses_disease_even_with_old_filename(tmp_path):
    old_output = tmp_path / "Alzheimer_top10_targets.json"
    result = discovery_output_path("pancreatic cancer", 10, str(old_output))
    assert result == str(tmp_path / "pancreatic_cancer_top10_targets.json")


def test_discovery_existing_output_directory_is_not_replaced_by_parent(tmp_path):
    result = discovery_output_path("pancreatic cancer", 10, str(tmp_path))
    assert result == str(tmp_path / "pancreatic_cancer_top10_targets.json")

def _fake_association(targets):
    """A fake _graphql for the association query over targets given as
    (id, overall, {datatype: score}); pages follow orderBy, like Open Targets."""

    def score(target, order):
        return target[1] if order == "score" else target[2].get(order, 0.0)

    def graphql(query, variables):
        order = variables.get("orderBy", "score")
        ranked = sorted(targets, key=lambda target: -score(target, order))
        size, index = variables["pageSize"], variables.get("pageIndex", 0)
        return {
            "disease": {
                "id": "MONDO_1",
                "name": "a disease",
                "associatedTargets": {
                    "count": len(targets),
                    "rows": [
                        {
                            "target": {"id": tid, "approvedSymbol": tid, "approvedName": ""},
                            "score": overall,
                            "datasourceScores": [],
                            "datatypeScores": [{"id": k, "score": v} for k, v in types.items()],
                        }
                        for tid, overall, types in ranked[index * size:(index + 1) * size]
                    ],
                },
            }
        }

    return graphql


@patch("query_opentargets.resolve_entity", return_value={"id": "MONDO_1", "name": "a disease"})
@patch("query_opentargets._graphql")
def test_a_score_floor_takes_every_target_above_it(graphql, _resolve):
    targets = [(f"ENSG{n:04d}", 0.95 - 0.002 * n, {}) for n in range(250)]
    graphql.side_effect = _fake_association(targets)
    found = discover_disease_targets(
        "a disease", top_n=10, disease_id="MONDO_1", score_floor={"score": {"gt": 0.6}}
    )
    above = sum(1 for _, overall, _ in targets if overall > 0.6)
    assert found["returned_target_count"] == above > 100
    assert found["score_floor_complete"] is True
    assert all(t["overall_association_score"] > 0.6 for t in found["targets"])
    assert [t["rank"] for t in found["targets"]] == list(range(1, above + 1))
    assert "every target with overall score > 0.6" in found["limitations"][1]


@patch("query_opentargets.resolve_entity", return_value={"id": "MONDO_1", "name": "a disease"})
@patch("query_opentargets._graphql")
def test_a_floor_still_keeps_the_top_targets(graphql, _resolve):
    graphql.side_effect = _fake_association(
        [(f"T{n}", score, {}) for n, score in enumerate([0.5, 0.4, 0.3, 0.2])]
    )
    found = discover_disease_targets(
        "a disease", top_n=2, disease_id="MONDO_1", score_floor={"score": {"gte": 0.9}}
    )
    assert [t["overall_association_score"] for t in found["targets"]] == [0.5, 0.4]
    assert found["score_floor_complete"] is True


@patch("query_opentargets.resolve_entity", return_value={"id": "MONDO_1", "name": "a disease"})
@patch("query_opentargets._graphql")
def test_evidence_type_floors_take_targets_from_each_score_order(graphql, _resolve):
    targets = [
        ("TOP", 0.9, {}),
        ("GEN", 0.2, {"genetic_association": 0.8}),
        ("SOM", 0.1, {"somatic_mutation": 0.6}),
        ("BOTH", 0.3, {"genetic_association": 0.7, "somatic_mutation": 0.9}),
        ("LOW", 0.5, {"genetic_association": 0.4, "somatic_mutation": 0.3}),
    ]
    graphql.side_effect = _fake_association(targets)
    found = discover_disease_targets(
        "a disease", top_n=1, disease_id="MONDO_1",
        score_floor={"genetic_association": {"gte": 0.5}, "somatic_mutation": {"gte": 0.5}},
    )
    # Listed by overall score; LOW passes neither floor and is not in the top 1.
    assert [t["target_id"] for t in found["targets"]] == ["TOP", "BOTH", "GEN", "SOM"]
    assert found["score_floor_complete"] is True
    assert "genetic_association score >= 0.5 or somatic_mutation score >= 0.5" in (
        found["limitations"][1]
    )


@patch("query_opentargets.MAX_FLOOR_TARGETS", 150)
@patch("query_opentargets.resolve_entity", return_value={"id": "MONDO_1", "name": "a disease"})
@patch("query_opentargets._graphql")
def test_a_floor_that_passes_too_many_targets_stops_and_says_so(graphql, _resolve):
    graphql.side_effect = _fake_association([(f"T{n:03d}", 0.9, {}) for n in range(400)])
    found = discover_disease_targets(
        "a disease", top_n=10, disease_id="MONDO_1", score_floor={"score": {"gt": 0.1}}
    )
    assert found["returned_target_count"] == 150
    assert found["score_floor_complete"] is False
    assert "stopped at 150" in found["limitations"][1]
