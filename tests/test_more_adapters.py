import json
from pathlib import Path

import pytest

import execution.more_adapters as more
from execution.adapters import ADAPTERS
from execution.compiler import compile_plan, run_plan
from execution.contracts import StepContext
from query_opentargets import OpenTargetsError
from schemas import QueryManifestV2
from execution.records import OUTPUT_MODELS

PLANS = Path(__file__).resolve().parent.parent / "outputs" / "plans"
KNOWN_TARGETS = PLANS / "phase2_pdac_known_targets_batched_v4.json"

PDAC = {"id": "EFO_0002518", "name": "pancreatic ductal adenocarcinoma", "symbol": "", "entity_type": "disease"}
CRC = {"id": "MONDO_0005575", "name": "colorectal cancer", "symbol": "", "entity_type": "disease"}
KRAS = {"id": "ENSG00000133703", "name": "KRAS proto-oncogene", "symbol": "KRAS", "entity_type": "target"}
TP53 = {"id": "ENSG00000141510", "name": "tumor protein p53", "symbol": "TP53", "entity_type": "target"}


def _ctx(operation, board=None, entities=None, **extra):
    return StepContext(
        step_id="s", operation=operation, entities=entities or {}, board=board or {}, **extra
    )


def _row(target_id, symbol, rank, score, datasources=()):
    return {
        "rank": rank,
        "target_id": target_id,
        "target_symbol": symbol,
        "target_name": symbol,
        "overall_association_score": score,
        "datasource_scores": [{"datasource_id": d, "score": s} for d, s in datasources],
    }


def _found(disease, rows, total=None):
    return {
        "disease_id": disease["id"],
        "disease_name": disease["name"],
        "requested_target_count": len(rows),
        "returned_target_count": len(rows),
        "total_associated_target_count": total if total is not None else len(rows),
        "targets": rows,
        "limitations": [],
    }


def _by_disease_board(pdac_total=None):
    pdac = _found(
        PDAC,
        [
            _row("T1", "KRAS", 1, 0.9, [("literature", 0.8), ("somatic_mutation", 0.7)]),
            _row("T2", "TP53", 2, 0.6, [("literature", 0.5)]),
        ],
        total=pdac_total,
    )
    crc = _found(
        CRC,
        [
            _row("T1", "KRAS", 1, 0.8, [("literature", 0.6)]),
            _row("T3", "APC", 2, 0.7, [("somatic_mutation", 0.4)]),
        ],
    )
    return {
        "disease_target_association": {
            "by_disease": {PDAC["id"]: pdac, CRC["id"]: crc},
            "failed_diseases": {},
        }
    }


# ---------- registration ----------

def test_all_stage_one_batch_one_operations_are_registered():
    for operation in (
        "resolve_disease_target",
        "resolve_disease_targets",
        "resolve_disease_and_drugs",
        "discover_targets_per_disease",
        "retrieve_exact_pairs",
        "retrieve_datasource_scores",
        "rank_datasource_contributions",
        "intersect_targets",
        "compare_association_evidence",
        "join_disease_target_drug",
        "rank_candidates",
        "retrieve_mechanisms",
        "retrieve_mechanisms_and_modalities",
        "retrieve_clinical_stage",
    ):
        assert operation in ADAPTERS


# ---------- resolution ----------

def test_disease_and_target_are_resolved_separately(monkeypatch):
    answers = {"PDAC": PDAC, "KRAS": KRAS}
    monkeypatch.setattr(
        more,
        "resolve_mention",
        lambda mention, entity_type, entity_id=None, resolver=None: {
            k: v for k, v in answers[mention].items() if k != "entity_type"
        },
    )
    entities = {
        "e1": {"entity_type": "disease", "mention": "PDAC"},
        "e2": {"entity_type": "target", "mention": "KRAS"},
    }
    result = ADAPTERS["resolve_disease_target"].run(_ctx("resolve_disease_target", entities=entities))
    assert result.status == "success"
    assert result.provides == ["resolved_disease", "resolved_target"]
    assert result.payload["e1"]["id"] == PDAC["id"] and result.payload["e1"]["entity_type"] == "disease"
    assert result.payload["e2"]["id"] == KRAS["id"] and result.payload["e2"]["entity_type"] == "target"


def test_resolution_without_a_target_is_an_error():
    entities = {"e1": {"entity_type": "disease", "mention": "PDAC"}}
    result = ADAPTERS["resolve_disease_target"].run(_ctx("resolve_disease_target", entities=entities))
    assert result.status == "error"
    assert "target" in result.error


def test_disease_and_drug_resolution_provides_drug_capability(monkeypatch):
    monkeypatch.setattr(
        more,
        "resolve_mention",
        lambda mention, entity_type, entity_id=None, resolver=None: {"id": f"id-{mention}", "name": mention, "symbol": ""},
    )
    entities = {
        "e1": {"entity_type": "disease", "mention": "PDAC"},
        "e2": {"entity_type": "drug", "mention": "Olaparib"},
        "e3": {"entity_type": "drug", "mention": "Gemcitabine"},
    }
    result = ADAPTERS["resolve_disease_and_drugs"].run(_ctx("resolve_disease_and_drugs", entities=entities))
    assert result.status == "success"
    assert result.provides == ["resolved_disease", "resolved_drug"]
    assert {result.payload[ref]["entity_type"] for ref in ("e2", "e3")} == {"drug"}


def test_resolution_failure_is_an_error(monkeypatch):
    def boom(*args, **kwargs):
        raise OpenTargetsError("no such disease")

    monkeypatch.setattr(more, "resolve_mention", boom)
    entities = {
        "e1": {"entity_type": "disease", "mention": "x"},
        "e2": {"entity_type": "target", "mention": "y"},
    }
    result = ADAPTERS["resolve_disease_target"].run(_ctx("resolve_disease_target", entities=entities))
    assert result.status == "error" and "no such disease" in result.error


# ---------- discover_targets_per_disease ----------

def _discover_stub(failing=()):
    found = {
        PDAC["id"]: _by_disease_board()["disease_target_association"]["by_disease"][PDAC["id"]],
        CRC["id"]: _by_disease_board()["disease_target_association"]["by_disease"][CRC["id"]],
    }

    def fake(disease_name, top_n=10, disease_id=None, indirect=True):
        if disease_id in failing:
            raise OpenTargetsError("timeout")
        return found[disease_id]

    return fake


def _two_diseases_board():
    return {"resolved_disease": {"d1": PDAC, "d2": CRC}}


def test_each_disease_keeps_its_own_targets(monkeypatch):
    monkeypatch.setattr(more, "discover_disease_targets", _discover_stub())
    result = ADAPTERS["discover_targets_per_disease"].run(
        _ctx("discover_targets_per_disease", board=_two_diseases_board())
    )
    assert result.status == "success"
    assert set(result.payload["by_disease"]) == {PDAC["id"], CRC["id"]}
    shared = next(t for t in result.payload["targets"] if t["target_id"] == "T1")
    assert shared["disease_ids"] == [PDAC["id"], CRC["id"]]
    assert "overall_association_score" not in shared  # a score belongs to one disease
    assert result.provides == ["disease_target_association", "target_candidates"]


def test_one_failed_disease_is_reported_not_hidden(monkeypatch):
    monkeypatch.setattr(more, "discover_disease_targets", _discover_stub(failing={CRC["id"]}))
    result = ADAPTERS["discover_targets_per_disease"].run(
        _ctx("discover_targets_per_disease", board=_two_diseases_board())
    )
    assert result.status == "partial_error"
    assert CRC["id"] in result.payload["failed_diseases"]
    assert PDAC["id"] in result.payload["by_disease"]


def test_all_diseases_failing_is_an_error(monkeypatch):
    monkeypatch.setattr(
        more, "discover_disease_targets", _discover_stub(failing={PDAC["id"], CRC["id"]})
    )
    result = ADAPTERS["discover_targets_per_disease"].run(
        _ctx("discover_targets_per_disease", board=_two_diseases_board())
    )
    assert result.status == "error"


def test_single_disease_keeps_the_old_payload_shape(monkeypatch):
    monkeypatch.setattr(more, "discover_disease_targets", _discover_stub())
    result = ADAPTERS["discover_targets_per_disease"].run(
        _ctx("discover_targets_per_disease", board={"resolved_disease": {"d1": PDAC}})
    )
    assert result.payload["targets"][0]["overall_association_score"] == 0.9
    assert result.payload["disease_id"] == PDAC["id"]


def test_top_n_filter_is_passed_through(monkeypatch):
    seen = {}

    def fake(disease_name, top_n=10, disease_id=None, indirect=True):
        seen["top_n"] = top_n
        return _found(PDAC, [_row("T1", "KRAS", 1, 0.9)])

    monkeypatch.setattr(more, "discover_disease_targets", fake)
    ADAPTERS["discover_targets_per_disease"].run(
        _ctx("discover_targets_per_disease", board={"resolved_disease": {"d1": PDAC}}, filters={"top_n": 3})
    )
    assert seen["top_n"] == 3


def test_no_resolved_disease_is_an_error():
    result = ADAPTERS["discover_targets_per_disease"].run(_ctx("discover_targets_per_disease"))
    assert result.status == "error"


# ---------- retrieve_exact_pairs ----------

def _pair(disease, target, score, *, truncated=False):
    return {
        "disease_id": disease["id"],
        "disease_name": disease["name"],
        "target_id": target["id"],
        "target_symbol": target["symbol"],
        "target_name": target["name"],
        "overall_association_score": score,
        "datasource_scores": [{"datasource_id": "literature", "score": 0.5}],
        "datasource_evidence": [
            {
                "datasource_id": "clinical_precedence",
                "total_evidence_count": 4,
                "fetched_evidence_count": 2 if truncated else 4,
                "truncated": truncated,
                "records": [],
            }
        ],
        "limitations": [],
    }


def test_exact_pairs_cover_every_disease_target_combination(monkeypatch):
    calls = []

    def fake(disease_id, target_id, disease_query="", target_query=""):
        calls.append((disease_id, target_id))
        disease = PDAC if disease_id == PDAC["id"] else CRC
        target = KRAS if target_id == KRAS["id"] else TP53
        return _pair(disease, target, 0.5)

    monkeypatch.setattr(more, "get_disease_target_evidence_by_ids", fake)
    board = {"resolved_disease": {"d1": PDAC, "d2": CRC}, "resolved_target": {"t1": KRAS, "t2": TP53}}
    result = ADAPTERS["retrieve_exact_pairs"].run(_ctx("retrieve_exact_pairs", board=board))
    assert result.status == "success"
    assert len(calls) == 4 and len(result.payload["pairs"]) == 4
    assert result.provides == ["disease_target_association"]


def test_failed_pair_makes_the_step_partial(monkeypatch):
    def fake(disease_id, target_id, disease_query="", target_query=""):
        if disease_id == CRC["id"]:
            raise OpenTargetsError("bad gateway")
        return _pair(PDAC, KRAS, 0.5)

    monkeypatch.setattr(more, "get_disease_target_evidence_by_ids", fake)
    board = {"resolved_disease": {"d1": PDAC, "d2": CRC}, "resolved_target": {"t1": KRAS}}
    result = ADAPTERS["retrieve_exact_pairs"].run(_ctx("retrieve_exact_pairs", board=board))
    assert result.status == "partial_error"
    assert f"{CRC['id']}|{KRAS['id']}" in result.payload["failed_pairs"]


def test_truncated_evidence_is_flagged(monkeypatch):
    monkeypatch.setattr(
        more,
        "get_disease_target_evidence_by_ids",
        lambda *a, **k: _pair(PDAC, KRAS, 0.5, truncated=True),
    )
    board = {"resolved_disease": {"d1": PDAC}, "resolved_target": {"t1": KRAS}}
    result = ADAPTERS["retrieve_exact_pairs"].run(_ctx("retrieve_exact_pairs", board=board))
    assert result.status == "partial_truncated" and result.truncated
    assert (result.total_count, result.fetched_count) == (4, 2)


def test_exact_pairs_need_both_entity_types():
    result = ADAPTERS["retrieve_exact_pairs"].run(
        _ctx("retrieve_exact_pairs", board={"resolved_disease": {"d1": PDAC}})
    )
    assert result.status == "error"


def test_pair_without_an_association_is_no_records(monkeypatch):
    monkeypatch.setattr(
        more,
        "get_disease_target_evidence_by_ids",
        lambda *a, **k: {**_pair(PDAC, KRAS, None), "datasource_scores": [], "datasource_evidence": []},
    )
    board = {"resolved_disease": {"d1": PDAC}, "resolved_target": {"t1": KRAS}}
    result = ADAPTERS["retrieve_exact_pairs"].run(_ctx("retrieve_exact_pairs", board=board))
    assert result.status == "no_records"


# ---------- datasource scores and their ranking ----------

def test_datasource_scores_are_flattened_per_pair():
    result = ADAPTERS["retrieve_datasource_scores"].run(
        _ctx("retrieve_datasource_scores", board=_by_disease_board())
    )
    assert result.status == "success" and result.provides == ["datasource_scores"]
    assert result.payload["pair_count"] == 4
    assert len(result.payload["rows"]) == 5
    assert any("not record counts" in text for text in result.payload["limitations"])


def test_datasource_scores_need_association_data():
    result = ADAPTERS["retrieve_datasource_scores"].run(_ctx("retrieve_datasource_scores"))
    assert result.status == "error"


def test_datasources_are_ranked_inside_each_pair():
    scores = ADAPTERS["retrieve_datasource_scores"].run(
        _ctx("retrieve_datasource_scores", board=_by_disease_board())
    )
    board = {"datasource_scores": scores.payload}
    result = ADAPTERS["rank_datasource_contributions"].run(
        _ctx("rank_datasource_contributions", board=board)
    )
    assert result.status == "success"
    ranked = result.payload["by_pair"][f"{PDAC['id']}|T1"]
    assert [row["datasource_id"] for row in ranked] == ["literature", "somatic_mutation"]
    assert [row["ranked_position"] for row in ranked] == [1, 2]


def test_ranking_datasources_without_scores_is_an_error():
    result = ADAPTERS["rank_datasource_contributions"].run(_ctx("rank_datasource_contributions"))
    assert result.status == "error"


def test_ranking_spec_can_override_the_default():
    scores = ADAPTERS["retrieve_datasource_scores"].run(
        _ctx("retrieve_datasource_scores", board=_by_disease_board())
    )
    result = ADAPTERS["rank_datasource_contributions"].run(
        _ctx(
            "rank_datasource_contributions",
            board={"datasource_scores": scores.payload},
            ranking={"primary_metric": "score", "direction": "ascending", "secondary_metrics": []},
        )
    )
    ranked = result.payload["by_pair"][f"{PDAC['id']}|T1"]
    assert [row["datasource_id"] for row in ranked] == ["somatic_mutation", "literature"]


def _kras_pdac_scores():
    # Live Open Targets 26.09 datasource scores for KRAS-PDAC (2026-11-24).
    raw = {"europepmc": 0.996, "cancer_gene_census": 0.811, "clinical_precedence": 0.091, "eva": 0.0}
    rows = [
        {"disease_id": "MONDO_0005184", "target_id": "ENSG00000133703",
         "datasource_id": name, "score": score}
        for name, score in raw.items()
    ]
    return {"datasource_scores": {"rows": rows, "pair_count": 1, "limitations": []}}


def test_the_largest_contribution_is_weighted_not_raw():
    # europepmc has the highest raw score (0.996) but weighs 0.2 in the
    # association score, so cancer_gene_census contributes most (0.811).
    result = ADAPTERS["rank_datasource_contributions"].run(
        _ctx(
            "rank_datasource_contributions",
            board=_kras_pdac_scores(),
            ranking={"primary_metric": "datasource_score", "direction": "descending",
                     "secondary_metrics": []},
        )
    )
    assert result.status == "success", result.error
    ranked = result.payload["by_pair"]["MONDO_0005184|ENSG00000133703"]
    assert [row["datasource_id"] for row in ranked] == [
        "cancer_gene_census", "europepmc", "clinical_precedence", "eva"
    ]
    europepmc = ranked[1]
    assert europepmc["score"] == 0.996 and europepmc["weight"] == 0.2
    assert abs(europepmc["weighted_contribution"] - 0.1992) < 1e-9
    assert result.payload["ranking_spec"]["ranked_by"] == "weighted_contribution"


def test_datasource_weights_reproduce_the_association_score():
    import math
    from query_opentargets import datasource_weight

    raw = {"europepmc": 0.996, "cancer_gene_census": 0.811, "clinical_precedence": 0.091, "eva": 0.0}
    terms = sorted((score * datasource_weight(name) for name, score in raw.items()), reverse=True)
    harmonic = sum(term / i ** 2 for i, term in enumerate(terms, 1)) / (math.pi ** 2 / 6)
    assert round(harmonic, 3) == 0.529  # Open Targets indirect score for KRAS-PDAC
    assert datasource_weight("impc") == 0.2 and datasource_weight("cancer_biomarkers") == 0.5


def test_ranking_datasources_by_another_metric_is_refused():
    result = ADAPTERS["rank_datasource_contributions"].run(
        _ctx(
            "rank_datasource_contributions",
            board=_kras_pdac_scores(),
            ranking={"primary_metric": "overall_association_score", "direction": "descending",
                     "secondary_metrics": []},
        )
    )
    assert result.status == "error"


# ---------- intersection and comparison ----------

def test_intersection_keeps_each_diseases_own_scores():
    result = ADAPTERS["intersect_targets"].run(_ctx("intersect_targets", board=_by_disease_board()))
    assert result.status == "success" and result.provides == ["target_intersection"]
    shared = result.payload["shared_targets"]
    assert [t["target_id"] for t in shared] == ["T1"]
    assert shared[0]["per_disease"][PDAC["id"]]["overall_association_score"] == 0.9
    assert shared[0]["per_disease"][CRC["id"]]["overall_association_score"] == 0.8
    assert result.payload["not_shared_target_ids"][PDAC["id"]] == ["T2"]
    assert result.payload["not_shared_target_ids"][CRC["id"]] == ["T3"]
    assert any("top" in text or "fetched" in text for text in result.payload["limitations"])


def test_intersection_reports_truncation_of_the_fetched_lists():
    result = ADAPTERS["intersect_targets"].run(
        _ctx("intersect_targets", board=_by_disease_board(pdac_total=500))
    )
    assert result.truncated is True


def test_empty_intersection_is_no_records_not_an_error():
    board = _by_disease_board()
    board["disease_target_association"]["by_disease"][CRC["id"]]["targets"] = [
        _row("T9", "OTHER", 1, 0.3)
    ]
    result = ADAPTERS["intersect_targets"].run(_ctx("intersect_targets", board=board))
    assert result.status == "no_records"
    assert result.payload["shared_targets"] == []


def test_intersection_needs_two_diseases():
    board = _by_disease_board()
    del board["disease_target_association"]["by_disease"][CRC["id"]]
    result = ADAPTERS["intersect_targets"].run(_ctx("intersect_targets", board=board))
    assert result.status == "error"


def test_comparison_uses_null_for_missing_values_not_zero():
    result = ADAPTERS["compare_association_evidence"].run(
        _ctx("compare_association_evidence", board=_by_disease_board())
    )
    assert result.status == "success"
    by_symbol = {row["target_symbol"]: row for row in result.payload["rows"]}
    assert by_symbol["APC"]["overall_association_score"][PDAC["id"]] is None
    assert by_symbol["KRAS"]["datasource_scores"]["somatic_mutation"][CRC["id"]] is None
    assert by_symbol["KRAS"]["datasource_scores"]["literature"][PDAC["id"]] == 0.8
    assert "overall_score" not in by_symbol["KRAS"]
    assert result.payload["datasource_ids"] == ["literature", "somatic_mutation"]


def test_comparison_is_limited_to_the_intersection_when_there_is_one():
    board = _by_disease_board()
    intersection = ADAPTERS["intersect_targets"].run(_ctx("intersect_targets", board=board))
    board["target_intersection"] = intersection.payload
    result = ADAPTERS["compare_association_evidence"].run(
        _ctx("compare_association_evidence", board=board)
    )
    assert [row["target_symbol"] for row in result.payload["rows"]] == ["KRAS"]


def test_comparison_works_on_exact_pair_data():
    board = {
        "disease_target_association": {
            "pairs": [_pair(PDAC, KRAS, 0.7), _pair(CRC, KRAS, 0.4)],
            "failed_pairs": {},
        }
    }
    result = ADAPTERS["compare_association_evidence"].run(
        _ctx("compare_association_evidence", board=board)
    )
    row = result.payload["rows"][0]
    assert row["overall_association_score"] == {PDAC["id"]: 0.7, CRC["id"]: 0.4}


def test_comparison_needs_association_data():
    result = ADAPTERS["compare_association_evidence"].run(_ctx("compare_association_evidence"))
    assert result.status == "error"


# ---------- join and rank ----------

def _drug(drug_id, name, stage, mechanisms=("inhibitor",)):
    return {
        "drug_id": drug_id,
        "drug_name": name,
        "drug_type": "Small molecule",
        "max_clinical_stage": stage,
        "mechanisms_of_action": list(mechanisms),
        "disease_indications": [],
        "exact_disease_match": False,
    }


def _drug_board():
    board = _by_disease_board()
    board["target_drug_evidence"] = {
        "by_target": {
            "T1": {"drugs": [_drug("D1", "SOTORASIB", "APPROVAL"), _drug("D2", "ADAGRASIB", "PHASE_2")]},
            "T2": {"drugs": []},
        },
        "failed_targets": {},
    }
    return board


def test_join_makes_one_edge_per_disease_target_drug():
    result = ADAPTERS["join_disease_target_drug"].run(
        _ctx("join_disease_target_drug", board=_drug_board())
    )
    assert result.status == "success" and result.provides == ["disease_target_drug_edges"]
    edges = result.payload["edges"]
    assert len(edges) == 4  # T1 appears in two diseases x two drugs
    assert {edge["disease_id"] for edge in edges} == {PDAC["id"], CRC["id"]}
    assert result.payload["targets_without_drug_records"] == ["T2"]
    assert result.payload["targets_not_queried"] == ["T3"]
    assert any("does not show that the drug works" in text for text in result.payload["limitations"])


def test_join_reports_failed_targets():
    board = _drug_board()
    board["target_drug_evidence"]["failed_targets"] = {"T3": "timeout"}
    result = ADAPTERS["join_disease_target_drug"].run(_ctx("join_disease_target_drug", board=board))
    assert result.status == "partial_error"
    assert "T3" not in result.payload["targets_not_queried"]


def test_join_needs_both_inputs():
    result = ADAPTERS["join_disease_target_drug"].run(
        _ctx("join_disease_target_drug", board=_by_disease_board())
    )
    assert result.status == "error"


# A disease with one subtype below it and one broader term above it.
SUBTYPE = "MONDO_SUB"
BROADER = "MONDO_BROAD"


def _repurposing_board(drugs_by_target, rows=None):
    rows = rows or [
        _row("T1", "KRAS", 1, 0.9),
        _row("T2", "TP53", 2, 0.6),
        _row("T3", "MYC", 3, 0.6),
    ]
    return {
        "disease_target_association": {
            "by_disease": {PDAC["id"]: _found(PDAC, rows)},
            "failed_diseases": {},
        },
        "target_drug_evidence": {
            "by_target": {t: {"drugs": d} for t, d in drugs_by_target.items()},
            "failed_targets": {},
        },
    }


def _recorded(drug, *disease_ids, stage=None):
    names = {PDAC["id"]: "PDAC", SUBTYPE: "PDAC subtype", BROADER: "pancreatic neoplasm"}
    return {
        **drug,
        "drug_max_clinical_stage": stage or drug["max_clinical_stage"],
        "disease_names_by_id": {i: names.get(i, i) for i in disease_ids},
    }


@pytest.fixture
def pdac_lineage(monkeypatch):
    monkeypatch.setattr(
        more,
        "get_disease_lineage",
        lambda efo_id: {
            "disease_id": efo_id, "disease_name": "",
            "ancestor_ids": [BROADER], "descendant_ids": [SUBTYPE],
        },
    )


def test_new_use_candidates_follow_the_strongest_target_then_the_stage(pdac_lineage):
    board = _repurposing_board({
        # D1 reaches T2 (0.6) and T1 (0.9): its best target decides.
        "T1": [_recorded(_drug("D1", "ALPHA", "PHASE_1"))],
        "T2": [
            _recorded(_drug("D1", "ALPHA", "PHASE_1")),
            _recorded(_drug("D2", "BETA", "PHASE_2")),
        ],
        # Same best score as D2 (0.6), higher stage: before it.
        "T3": [_recorded(_drug("D3", "GAMMA", "APPROVAL"))],
    })
    result = ADAPTERS["join_disease_target_drug"].run(_ctx("join_disease_target_drug", board=board))
    assert result.status == "success"
    lines = result.payload["new_use_candidates"]
    assert [line.split(" (")[0] for line in lines] == ["ALPHA", "GAMMA", "BETA"]
    # One line per drug, its targets strongest first.
    assert lines[0] == "ALPHA (PHASE_1) via KRAS 0.90, TP53 0.60"
    assert result.payload["already_tested_here"] == []
    assert any("not a ranking of efficacy" in text for text in result.payload["limitations"])


def test_a_record_on_the_disease_or_a_subtype_is_not_a_new_use(pdac_lineage):
    board = _repurposing_board({
        "T1": [
            _recorded(_drug("D1", "ON_DISEASE", "APPROVAL"), PDAC["id"]),
            _recorded(_drug("D2", "ON_SUBTYPE", "PHASE_3"), SUBTYPE),
            _recorded(_drug("D3", "ON_BROADER", "APPROVAL"), BROADER),
            _recorded(_drug("D4", "ELSEWHERE", "APPROVAL"), "MONDO_LUNG"),
        ],
    })
    result = ADAPTERS["join_disease_target_drug"].run(_ctx("join_disease_target_drug", board=board))
    new_use = result.payload["new_use_candidates"]
    here = result.payload["already_tested_here"]
    assert [line.split(" (")[0] for line in here] == ["ON_DISEASE", "ON_SUBTYPE"]
    assert here[0].endswith("record here: PDAC")
    assert here[1].endswith("record here: PDAC subtype")
    # Same score and stage: the name breaks the tie.
    assert [line.split(" (")[0] for line in new_use] == ["ELSEWHERE", "ON_BROADER"]
    # A broader term is named, never counted as this disease.
    assert new_use[1].endswith("record on a broader term: pancreatic neoplasm")
    assert "record" not in new_use[0]


# 胰臟癌 fits FIT (exocrine pancreatic carcinoma) and SIBLING; BETWEEN
# (pancreatic adenocarcinoma) lies between FIT and PDAC; GENERIC ("cancer")
# is broader than all of them.
FIT, BETWEEN, SIBLING, GENERIC = "MONDO_FIT", "MONDO_BETWEEN", "MONDO_SIBLING", "MONDO_GENERIC"
NAMES = {FIT: "exocrine pancreatic carcinoma", BETWEEN: "pancreatic adenocarcinoma",
         SIBLING: "pancreatic carcinoma", GENERIC: "cancer"}


def _named_drug(drug_id, name, disease_id):
    return {**_drug(drug_id, name, "APPROVAL"), "drug_max_clinical_stage": "APPROVAL",
            "disease_names_by_id": {disease_id: NAMES[disease_id]}}


def _same_name_board():
    board = _repurposing_board({
        "T1": [
            _named_drug("D1", "ON_FIT", FIT),
            _named_drug("D2", "ON_BETWEEN", BETWEEN),
            _named_drug("D3", "ON_SIBLING", SIBLING),
            _named_drug("D4", "ON_GENERIC", GENERIC),
        ],
    })
    board["resolved_disease"] = {
        "disease_1": {"id": PDAC["id"], "name": PDAC["name"],
                      "same_name_ids": [FIT, SIBLING, PDAC["id"]]},
    }
    return board


def _same_name_lineage(fit_down=False):
    def lineage(efo_id):
        if efo_id == FIT and fit_down:
            raise OpenTargetsError("timed out")
        below = {PDAC["id"]: [SUBTYPE], FIT: [BETWEEN, PDAC["id"], SUBTYPE]}
        above = {PDAC["id"]: [BETWEEN, FIT, GENERIC]}
        return {"disease_id": efo_id, "disease_name": "",
                "ancestor_ids": above.get(efo_id, []), "descendant_ids": below.get(efo_id, [])}
    return lineage


def test_broader_terms_the_question_name_fits_count_as_this_disease(monkeypatch):
    monkeypatch.setattr(more, "get_disease_lineage", _same_name_lineage())
    result = ADAPTERS["join_disease_target_drug"].run(
        _ctx("join_disease_target_drug", board=_same_name_board())
    )
    assert result.status == "success"
    here = result.payload["already_tested_here"]
    # A term the name fits, one between it and the disease, and a fitting
    # term outside the lineage all count as this disease.
    assert [line.split(" (")[0] for line in here] == ["ON_BETWEEN", "ON_FIT", "ON_SIBLING"]
    assert here[0].endswith("record here: pancreatic adenocarcinoma")
    # A broader term the name does not fit is still only named.
    assert result.payload["new_use_candidates"] == [
        "ON_GENERIC (APPROVAL) via KRAS 0.90; record on a broader term: cancer"
    ]
    assert any("question's own name" in text for text in result.payload["limitations"])


def test_without_names_that_fit_broader_terms_are_only_named(monkeypatch):
    monkeypatch.setattr(more, "get_disease_lineage", _same_name_lineage())
    board = _same_name_board()
    del board["resolved_disease"]["disease_1"]["same_name_ids"]
    result = ADAPTERS["join_disease_target_drug"].run(_ctx("join_disease_target_drug", board=board))
    assert result.payload["already_tested_here"] == []
    assert [line.split(" (")[0] for line in result.payload["new_use_candidates"]] == [
        "ON_BETWEEN", "ON_FIT", "ON_GENERIC", "ON_SIBLING",
    ]
    assert not any("question's own name" in text for text in result.payload["limitations"])


def test_unread_terms_between_leave_only_the_terms_the_name_fits(monkeypatch):
    monkeypatch.setattr(more, "get_disease_lineage", _same_name_lineage(fit_down=True))
    result = ADAPTERS["join_disease_target_drug"].run(
        _ctx("join_disease_target_drug", board=_same_name_board())
    )
    assert result.status == "partial_error" and f"{FIT} lineage" in result.error
    assert [line.split(" (")[0] for line in result.payload["already_tested_here"]] == [
        "ON_FIT", "ON_SIBLING",
    ]
    assert [line.split(" (")[0] for line in result.payload["new_use_candidates"]] == [
        "ON_BETWEEN", "ON_GENERIC",
    ]
    limitations = result.payload["limitations"]
    assert any("terms between the disease" in text for text in limitations)
    assert not any("subtypes could not be read" in text for text in limitations)


def test_resolved_disease_keeps_the_diseases_its_names_fit(monkeypatch):
    import execution.adapters as adapters

    monkeypatch.setattr(
        adapters, "resolve_entity",
        lambda name, kind, entity_id=None: {"id": entity_id, "name": name, "symbol": ""},
    )
    entity = {"entity_ref": "disease_1", "entity_type": "disease", "mention": "胰臟癌",
              "entity_id": PDAC["id"], "same_name_ids": [FIT, PDAC["id"]]}
    result = ADAPTERS["resolve_disease"].run(
        _ctx("resolve_disease", entities={"disease_1": entity})
    )
    assert result.payload["disease_1"]["same_name_ids"] == [FIT, PDAC["id"]]
    plain = {**entity, "same_name_ids": []}
    result = ADAPTERS["resolve_disease"].run(_ctx("resolve_disease", entities={"disease_1": plain}))
    assert "same_name_ids" not in result.payload["disease_1"]


def test_without_disease_ids_the_exact_match_flag_decides():
    plain = _drug("D1", "OLD_RECORD", "APPROVAL")
    board = _repurposing_board({
        "T1": [{**plain, "exact_disease_match": True}, _drug("D2", "NEW", "PHASE_2")],
    })
    result = ADAPTERS["join_disease_target_drug"].run(_ctx("join_disease_target_drug", board=board))
    assert [line.split(" (")[0] for line in result.payload["already_tested_here"]] == ["OLD_RECORD"]
    assert [line.split(" (")[0] for line in result.payload["new_use_candidates"]] == ["NEW"]


def test_unread_subtypes_count_only_the_disease_itself(monkeypatch):
    def down(efo_id):
        raise OpenTargetsError("timed out")

    monkeypatch.setattr(more, "get_disease_lineage", down)
    board = _repurposing_board({
        "T1": [
            _recorded(_drug("D1", "ON_DISEASE", "APPROVAL"), PDAC["id"]),
            _recorded(_drug("D2", "ON_SUBTYPE", "PHASE_3"), SUBTYPE),
        ],
    })
    result = ADAPTERS["join_disease_target_drug"].run(_ctx("join_disease_target_drug", board=board))
    assert result.status == "partial_error" and "lineage" in result.error
    assert [line.split(" (")[0] for line in result.payload["already_tested_here"]] == ["ON_DISEASE"]
    assert [line.split(" (")[0] for line in result.payload["new_use_candidates"]] == ["ON_SUBTYPE"]
    assert any("subtypes could not be read" in text for text in result.payload["limitations"])


def test_several_diseases_name_the_disease_on_each_line():
    result = ADAPTERS["join_disease_target_drug"].run(
        _ctx("join_disease_target_drug", board=_drug_board())
    )
    lines = result.payload["new_use_candidates"]
    # SOTORASIB and ADAGRASIB reach KRAS in both diseases: one line per disease.
    assert len(lines) == 4
    assert lines[0] == f"{PDAC['name']}: SOTORASIB (APPROVAL) via KRAS 0.90"
    assert {line.split(": ")[0] for line in lines} == {PDAC["name"], CRC["name"]}


def test_candidates_are_ranked_by_the_requested_metric():
    joined = ADAPTERS["join_disease_target_drug"].run(
        _ctx("join_disease_target_drug", board=_drug_board())
    )
    result = ADAPTERS["rank_candidates"].run(
        _ctx(
            "rank_candidates",
            board={"disease_target_drug_edges": joined.payload},
            ranking={
                "primary_metric": "overall_association_score",
                "direction": "descending",
                "secondary_metrics": [],
            },
        )
    )
    assert result.status == "success"
    assert result.payload["source_capability"] == "disease_target_drug_edges"
    scores = [c["overall_association_score"] for c in result.payload["candidates"]]
    assert scores == sorted(scores, reverse=True)


def test_ranking_without_a_spec_is_an_error():
    result = ADAPTERS["rank_candidates"].run(_ctx("rank_candidates", board=_drug_board()))
    assert result.status == "error" and "ranking" in result.error


def test_ranking_by_a_text_metric_is_refused():
    joined = ADAPTERS["join_disease_target_drug"].run(
        _ctx("join_disease_target_drug", board=_drug_board())
    )
    result = ADAPTERS["rank_candidates"].run(
        _ctx(
            "rank_candidates",
            board={"disease_target_drug_edges": joined.payload},
            ranking={"primary_metric": "max_clinical_stage", "direction": "descending", "secondary_metrics": []},
        )
    )
    assert result.status == "error" and "not numeric" in result.error


def test_ranking_falls_back_to_target_candidates():
    board = {
        "target_candidates": {
            "targets": [
                {"target_id": "T1", "overall_association_score": 0.2},
                {"target_id": "T2", "overall_association_score": 0.9},
            ]
        }
    }
    result = ADAPTERS["rank_candidates"].run(
        _ctx(
            "rank_candidates",
            board=board,
            ranking={"primary_metric": "overall_association_score", "direction": "descending", "secondary_metrics": []},
        )
    )
    assert [c["target_id"] for c in result.payload["candidates"]] == ["T2", "T1"]
    assert result.payload["source_capability"] == "target_candidates"


def test_ranking_with_nothing_to_rank_is_an_error():
    result = ADAPTERS["rank_candidates"].run(
        _ctx(
            "rank_candidates",
            ranking={"primary_metric": "overall_association_score", "direction": "descending", "secondary_metrics": []},
        )
    )
    assert result.status == "error"


# ---------- mechanisms and clinical stage ----------

def _mechanism(drug_id):
    return {
        "drug_id": drug_id,
        "drug_name": drug_id,
        "drug_type": "Small molecule",
        "mechanism_count": 1,
        "mechanisms": [],
        "targets": [],
    }


def test_mechanisms_for_explicit_drugs(monkeypatch):
    monkeypatch.setattr(more, "get_drug_targets_by_id", lambda drug_id: _mechanism(drug_id))
    drugs = {"d1": {"id": "CHEMBL1", "name": "A", "entity_type": "drug"}, "d2": {"id": "CHEMBL2", "name": "B", "entity_type": "drug"}}
    result = ADAPTERS["retrieve_mechanisms"].run(_ctx("retrieve_mechanisms", board={"resolved_drug": drugs}))
    assert result.status == "success" and result.provides == ["mechanism_evidence"]
    assert set(result.payload["by_drug"]) == {"CHEMBL1", "CHEMBL2"}


def test_mechanisms_for_the_drugs_found_on_targets(monkeypatch):
    monkeypatch.setattr(more, "get_drug_targets_by_id", lambda drug_id: _mechanism(drug_id))
    result = ADAPTERS["retrieve_mechanisms"].run(
        _ctx("retrieve_mechanisms", board=_drug_board())
    )
    assert set(result.payload["by_drug"]) == {"D1", "D2"}


def test_modality_comes_from_the_drug_type(monkeypatch):
    monkeypatch.setattr(more, "get_drug_targets_by_id", lambda drug_id: _mechanism(drug_id))
    result = ADAPTERS["retrieve_mechanisms_and_modalities"].run(
        _ctx("retrieve_mechanisms_and_modalities", board=_drug_board())
    )
    assert result.payload["by_drug"]["D1"]["modality"] == "Small molecule"


def test_mechanism_lookup_is_capped_and_says_so(monkeypatch):
    monkeypatch.setattr(more, "get_drug_targets_by_id", lambda drug_id: _mechanism(drug_id))
    result = ADAPTERS["retrieve_mechanisms"].run(
        _ctx("retrieve_mechanisms", board=_drug_board(), filters={"max_drugs": 1})
    )
    assert result.status == "partial_truncated" and result.truncated
    assert (result.total_count, result.fetched_count) == (2, 1)


def test_one_failed_drug_is_partial(monkeypatch):
    def fake(drug_id):
        if drug_id == "D2":
            raise OpenTargetsError("not found")
        return _mechanism(drug_id)

    monkeypatch.setattr(more, "get_drug_targets_by_id", fake)
    result = ADAPTERS["retrieve_mechanisms"].run(_ctx("retrieve_mechanisms", board=_drug_board()))
    assert result.status == "partial_error"
    assert "D2" in result.payload["failed_drugs"]


def test_mechanisms_need_drugs():
    result = ADAPTERS["retrieve_mechanisms"].run(_ctx("retrieve_mechanisms"))
    assert result.status == "error"


def test_clinical_stage_reports_stages_without_ranking_them():
    result = ADAPTERS["retrieve_clinical_stage"].run(
        _ctx("retrieve_clinical_stage", board=_drug_board())
    )
    assert result.status == "success" and result.provides == ["clinical_stage_evidence"]
    t1 = result.payload["by_target"]["T1"]
    assert set(t1["stages_present"]) == {"APPROVAL", "PHASE_2"}
    assert t1["drug_record_count"] == 2
    assert result.payload["by_target"]["T2"]["drug_record_count"] == 0
    assert any("not an approval" in text for text in result.payload["limitations"])


def test_clinical_stage_with_no_drugs_is_no_records():
    board = {"target_drug_evidence": {"by_target": {"T2": {"drugs": []}}, "failed_targets": {}}}
    result = ADAPTERS["retrieve_clinical_stage"].run(_ctx("retrieve_clinical_stage", board=board))
    assert result.status == "no_records"


def test_clinical_stage_needs_drug_evidence():
    result = ADAPTERS["retrieve_clinical_stage"].run(_ctx("retrieve_clinical_stage"))
    assert result.status == "error"


def test_clinical_stage_reads_a_diseases_drugs_grouped_by_disease():
    disease_drugs = {
        "by_disease": {"MONDO_1": {"drugs": [
            {"drug_id": "D7", "drug_name": "seven", "max_clinical_stage": "PHASE_2"},
        ]}},
        "failed_diseases": {},
    }
    board = {**_drug_board(), "disease_drug_evidence": disease_drugs}
    # The drug list connected to the step is read, however the plan reached it.
    result = ADAPTERS["retrieve_clinical_stage"].run(
        _ctx("retrieve_clinical_stage", board=board, inputs={"retrieve_disease_drugs_2": disease_drugs})
    )
    assert result.status == "success"
    assert result.payload["by_disease"]["MONDO_1"]["stages_present"] == ["PHASE_2"]
    assert "by_target" not in result.payload


# ---------- a whole plan through run_plan ----------

def _entity(ref, mention):
    return {
        "entity_ref": ref,
        "entity_type": "disease",
        "mention": mention,
        "entity_id": None,
        "canonical_name": None,
        "resolution_status": "unresolved",
    }


def _step(step_id, operation, depends_on, entity_refs, outputs, **extra):
    return {
        "step_id": step_id,
        "operation": operation,
        "description": operation,
        "depends_on": depends_on,
        "entity_refs": entity_refs,
        "outputs": outputs,
        **extra,
    }


def _two_disease_plan():
    data = json.loads(KNOWN_TARGETS.read_text())
    data["original_question"] = "胰臟癌與大腸直腸癌共同的標的有哪些？"
    data["research_objective"] = "找出兩個疾病共有的標的並並列比較證據。"
    data["entities"] = [_entity("entity_1", "胰臟癌"), _entity("entity_2", "大腸直腸癌")]
    data["plan_steps"] = [
        _step("resolve_diseases_1", "resolve_diseases", [], ["entity_1", "entity_2"], ["resolved_disease_1"]),
        _step("per_disease_1", "discover_targets_per_disease", ["resolve_diseases_1"], ["entity_1", "entity_2"], ["disease_target_association_1", "target_candidates_1"]),
        _step("intersect_1", "intersect_targets", ["per_disease_1"], [], ["target_intersection_1"]),
        _step("compare_1", "compare_association_evidence", ["intersect_1"], [], ["association_comparison_1"]),
    ]
    return QueryManifestV2.model_validate(data)


def test_two_disease_plan_runs_end_to_end_on_stubbed_data(monkeypatch):
    import execution.adapters as adapters

    ids = {"胰臟癌": PDAC, "大腸直腸癌": CRC}
    monkeypatch.setattr(
        adapters,
        "resolve_mention",
        lambda mention, entity_type, entity_id=None, resolver=None: {
            k: v for k, v in ids[mention].items() if k != "entity_type"
        },
    )
    monkeypatch.setattr(more, "discover_disease_targets", _discover_stub())
    plan = _two_disease_plan()
    assert [call.adapter for call in compile_plan(plan)] == [
        "ResolveEntityAdapter",
        "DiscoverTargetsPerDiseaseAdapter",
        "IntersectTargetsAdapter",
        "CompareAssociationEvidenceAdapter",
    ]
    trace = run_plan(plan)
    assert [r.status for r in trace] == ["success"] * 4
    compare = trace[-1].payload
    assert [row["target_symbol"] for row in compare["rows"]] == ["KRAS"]


def test_a_failed_first_disease_stops_the_chain_honestly(monkeypatch):
    import execution.adapters as adapters

    def boom(*args, **kwargs):
        raise OpenTargetsError("down")

    monkeypatch.setattr(adapters, "resolve_mention", boom)
    trace = run_plan(_two_disease_plan())
    assert [r.status for r in trace] == ["error", "not_executed", "not_executed", "not_executed"]


def _plan_from(question, entities, steps):
    data = json.loads(KNOWN_TARGETS.read_text())
    data["original_question"] = question
    data["research_objective"] = question
    data["entities"] = entities
    data["plan_steps"] = steps
    return QueryManifestV2.model_validate(data)


def test_drug_repurposing_chain_runs_end_to_end_on_stubbed_data(monkeypatch):
    import execution.adapters as adapters

    monkeypatch.setattr(
        adapters,
        "resolve_entity",
        lambda name, kind, entity_id=None: {"id": PDAC["id"], "name": PDAC["name"], "symbol": ""},
    )
    monkeypatch.setattr(
        adapters,
        "discover_disease_targets",
        lambda *a, **k: _found(
            PDAC, [_row("T1", "KRAS", 1, 0.5), _row("T2", "TP53", 2, 0.9)]
        ),
    )

    def drugs(target_id, efo_id):
        found = [_drug("D1", "SOTORASIB", "APPROVAL")] if target_id == "T1" else []
        return {
            "ensembl_id": target_id,
            "efo_id": efo_id,
            "total_drug_count": len(found),
            "fetched_drug_count": len(found),
            "drugs": found,
        }

    monkeypatch.setattr(adapters, "get_target_drug_evidence_by_ids", drugs)
    plan = _plan_from(
        "胰臟癌有哪些標的已有藥物？",
        [_entity("entity_1", "胰臟癌")],
        [
            _step("resolve_disease_1", "resolve_disease", [], ["entity_1"], ["resolved_disease_1"]),
            _step("discover_1", "discover_targets", ["resolve_disease_1"], ["entity_1"], ["disease_target_association_1", "target_candidates_1"]),
            _step("drugs_1", "retrieve_target_drugs", ["discover_1"], ["entity_1"], ["target_drug_evidence_1"]),
            _step("join_1", "join_disease_target_drug", ["discover_1", "drugs_1"], [], ["disease_target_drug_edges_1"]),
            _step(
                "rank_1",
                "rank_candidates",
                ["join_1"],
                [],
                ["ranked_candidates_1"],
                ranking={"primary_metric": "overall_association_score", "direction": "descending", "secondary_metrics": []},
            ),
        ],
    )
    trace = run_plan(plan)
    assert [r.status for r in trace] == ["success"] * 5
    candidates = trace[-1].payload["candidates"]
    assert [c["drug_id"] for c in candidates] == ["D1"]
    assert trace[3].payload["targets_without_drug_records"] == ["T2"]


def test_datasource_contribution_chain_runs_end_to_end_on_stubbed_data(monkeypatch):
    import execution.adapters as adapters

    answers = {"胰臟癌": PDAC, "KRAS": KRAS}
    monkeypatch.setattr(
        more,
        "resolve_mention",
        lambda mention, entity_type, entity_id=None, resolver=None: {
            k: v for k, v in answers[mention].items() if k != "entity_type"
        },
    )
    monkeypatch.setattr(
        adapters,
        "get_disease_target_evidence_by_ids",
        lambda *a, **k: _pair(PDAC, KRAS, 0.7)
        | {
            "datasource_scores": [
                {"datasource_id": "literature", "score": 0.4},
                {"datasource_id": "somatic_mutation", "score": 0.9},
            ]
        },
    )
    target_entity = {**_entity("entity_2", "KRAS"), "entity_type": "target"}
    plan = _plan_from(
        "KRAS 與胰臟癌的證據主要來自哪些資料來源？",
        [_entity("entity_1", "胰臟癌"), target_entity],
        [
            _step("resolve_1", "resolve_disease_target", [], ["entity_1", "entity_2"], ["resolved_disease_1", "resolved_target_1"]),
            _step("pair_1", "retrieve_exact_pair", ["resolve_1"], ["entity_1", "entity_2"], ["disease_target_association_1"]),
            _step("scores_1", "retrieve_datasource_scores", ["pair_1"], [], ["datasource_scores_1"]),
            _step("rank_1", "rank_datasource_contributions", ["scores_1"], [], ["ranked_datasources_1"]),
        ],
    )
    trace = run_plan(plan)
    assert [r.status for r in trace] == ["success"] * 4
    ranked = next(iter(trace[-1].payload["by_pair"].values()))
    assert [row["datasource_id"] for row in ranked] == ["somatic_mutation", "literature"]


# ---------- rank_diseases ----------

_DISEASE_RANKING = {
    "primary_metric": "overall_association_score",
    "direction": "descending",
    "secondary_metrics": [],
}


def _pairs_board():
    def pair(disease_id, name, score):
        return {
            "disease_id": disease_id,
            "disease_name": name,
            "target_id": KRAS["id"],
            "target_symbol": "KRAS",
            "overall_association_score": score,
        }

    return {
        "disease_target_association": {
            "pairs": [
                pair("D_NONE", "no score disease", None),
                pair(CRC["id"], "colorectal cancer", 0.8),
                pair(PDAC["id"], "pancreatic ductal adenocarcinoma", 0.9),
            ]
        }
    }


def test_rank_diseases_orders_by_score_and_keeps_missing_last():
    result = ADAPTERS["rank_diseases"].run(
        _ctx("rank_diseases", board=_pairs_board(), ranking=_DISEASE_RANKING)
    )
    assert result.status == "success"
    assert [d["disease_id"] for d in result.payload["diseases"]] == [
        PDAC["id"], CRC["id"], "D_NONE",
    ]
    assert result.payload["diseases"][-1]["overall_association_score"] is None
    assert result.provides == ["disease_ranking"]


def test_rank_diseases_payload_matches_its_output_model():
    result = ADAPTERS["rank_diseases"].run(
        _ctx("rank_diseases", board=_pairs_board(), ranking=_DISEASE_RANKING)
    )
    OUTPUT_MODELS["rank_diseases"].model_validate(result.payload)


def test_rank_diseases_without_a_ranking_spec_is_an_error():
    result = ADAPTERS["rank_diseases"].run(_ctx("rank_diseases", board=_pairs_board()))
    assert result.status == "error" and "ranking" in result.error


def test_rank_diseases_without_association_data_is_an_error():
    result = ADAPTERS["rank_diseases"].run(_ctx("rank_diseases", ranking=_DISEASE_RANKING))
    assert result.status == "error" and "disease_target_association" in result.error


def test_rank_diseases_by_a_text_metric_is_refused():
    board = _pairs_board()
    board["disease_target_association"]["pairs"][0]["disease_name"] = "text"
    result = ADAPTERS["rank_diseases"].run(
        _ctx(
            "rank_diseases",
            board=board,
            ranking={"primary_metric": "disease_name", "direction": "ascending", "secondary_metrics": []},
        )
    )
    assert result.status == "error" and "not numeric" in result.error


# ---------- retrieve_associated_diseases ----------

def _target_diseases(target, rows, total=None):
    diseases = [
        {
            "rank": rank,
            "disease_id": disease_id,
            "disease_name": name,
            "target_id": target["id"],
            "target_symbol": target["symbol"],
            "target_name": target["name"],
            "overall_association_score": score,
            "datasource_scores": [],
        }
        for rank, (disease_id, name, score) in enumerate(rows, start=1)
    ]
    return {
        "target_id": target["id"],
        "target_symbol": target["symbol"],
        "requested_disease_count": 10,
        "returned_disease_count": len(diseases),
        "total_associated_disease_count": total or len(diseases),
        "diseases": diseases,
    }


def _fake_associated_diseases(found, failing=()):
    def fake(ensembl_id, top_n=10, indirect=False):
        if ensembl_id in failing:
            raise OpenTargetsError("timeout")
        return found[ensembl_id]

    return fake


def _targets_board(*targets):
    return {"resolved_target": {f"e{i}": t for i, t in enumerate(targets, start=1)}}


KRAS_DISEASES = _target_diseases(
    KRAS, [(PDAC["id"], PDAC["name"], 0.9), (CRC["id"], CRC["name"], 0.8)]
)
TP53_DISEASES = _target_diseases(TP53, [(CRC["id"], CRC["name"], 0.7)])


def _run_associated(monkeypatch, board, found=None, failing=(), **extra):
    monkeypatch.setattr(
        more,
        "get_target_associated_diseases",
        _fake_associated_diseases(
            found or {KRAS["id"]: KRAS_DISEASES, TP53["id"]: TP53_DISEASES}, failing
        ),
    )
    return ADAPTERS["retrieve_associated_diseases"].run(
        _ctx("retrieve_associated_diseases", board=board, **extra)
    )


def test_associated_diseases_are_collected_for_the_resolved_target(monkeypatch):
    result = _run_associated(monkeypatch, _targets_board(KRAS))
    assert result.status == "success"
    assert result.provides == ["disease_target_association"]
    assert [p["disease_id"] for p in result.payload["pairs"]] == [PDAC["id"], CRC["id"]]
    assert result.truncated is False
    OUTPUT_MODELS["retrieve_associated_diseases"].model_validate(result.payload)


def test_associated_diseases_report_truncation(monkeypatch):
    found = {KRAS["id"]: _target_diseases(KRAS, [(PDAC["id"], PDAC["name"], 0.9)], total=500)}
    result = _run_associated(monkeypatch, _targets_board(KRAS), found=found)
    assert result.truncated is True
    assert (result.total_count, result.fetched_count) == (500, 1)


def test_one_failing_target_gives_a_partial_error(monkeypatch):
    result = _run_associated(
        monkeypatch, _targets_board(KRAS, TP53), failing={TP53["id"]}
    )
    assert result.status == "partial_error"
    assert TP53["id"] in result.payload["failed_targets"]
    assert len(result.payload["pairs"]) == 2


def test_all_targets_failing_is_an_error(monkeypatch):
    result = _run_associated(monkeypatch, _targets_board(KRAS), failing={KRAS["id"]})
    assert result.status == "error" and "timeout" in result.error


def test_associated_diseases_need_a_resolved_target(monkeypatch):
    result = _run_associated(monkeypatch, {})
    assert result.status == "error" and "resolved target" in result.error


def test_associated_diseases_refuse_a_bad_top_n(monkeypatch):
    result = _run_associated(monkeypatch, _targets_board(KRAS), filters={"top_n": 0})
    assert result.status == "error" and "top_n" in result.error


def test_associated_diseases_feed_rank_diseases(monkeypatch):
    got = _run_associated(monkeypatch, _targets_board(KRAS))
    ranked = ADAPTERS["rank_diseases"].run(
        _ctx(
            "rank_diseases",
            board={"disease_target_association": got.payload},
            ranking=_DISEASE_RANKING,
        )
    )
    assert ranked.status == "success"
    assert [d["disease_id"] for d in ranked.payload["diseases"]] == [PDAC["id"], CRC["id"]]



# ---------- compare_disease_rank ----------

def _ranked_diseases_board():
    got = ADAPTERS["rank_diseases"].run(
        _ctx("rank_diseases", board=_pairs_board(), ranking=_DISEASE_RANKING)
    )
    return {"disease_ranking": got.payload}


def _compare(board, **extra):
    return ADAPTERS["compare_disease_rank"].run(
        _ctx("compare_disease_rank", board=board, **extra)
    )


def test_disease_rank_is_found_and_marked_top():
    result = _compare({**_ranked_diseases_board(), "resolved_disease": {"e1": PDAC}})
    assert result.status == "success"
    assert result.provides == ["disease_rank_comparison"]
    assert result.payload["found_in_ranking"] is True
    assert result.payload["ranked_position"] == 1 and result.payload["is_top"] is True
    OUTPUT_MODELS["compare_disease_rank"].model_validate(result.payload)


def test_disease_rank_reports_a_lower_position():
    result = _compare({**_ranked_diseases_board(), "resolved_disease": {"e1": CRC}})
    assert result.payload["ranked_position"] == 2
    assert result.payload["is_top"] is False
    assert result.payload["top_disease_id"] == PDAC["id"]


def _own_position(score, rank):
    def position(target_id, disease_id, indirect=False):
        return {
            "target_id": target_id, "disease_id": disease_id,
            "association_scope": "indirect" if indirect else "direct",
            "associated": score is not None, "overall_association_score": score,
            "datasource_scores": [], "rank_among_all": rank,
            "total_associated_disease_count": 2262, "rank_complete": True,
        }
    return position


def test_disease_missing_from_the_ranking_is_not_called_unassociated(monkeypatch):
    import execution.adapters as adapters

    monkeypatch.setattr(adapters, "get_target_disease_position", _own_position(None, None))
    other = {"id": "EFO_9999999", "name": "other", "symbol": "", "entity_type": "disease"}
    result = _compare({**_ranked_diseases_board(), "resolved_disease": {"e1": other}})
    assert result.status == "success"
    assert result.payload["found_in_ranking"] is False
    assert result.payload["ranked_position"] is None
    assert result.payload["own_position"][0]["associated"] is False
    assert any("not evidence of no association" in t for t in result.payload["limitations"])


def test_a_disease_outside_the_ranking_gets_its_own_score_and_rank(monkeypatch):
    # KRAS and malignant pancreatic neoplasm: not in the fetched top 10, but
    # the reader is told its own score, its rank among all diseases and how
    # far it is from the top.
    import execution.adapters as adapters

    calls = []

    def position(target_id, disease_id, indirect=False):
        calls.append((target_id, disease_id, indirect))
        return _own_position(0.45, 47)(target_id, disease_id, indirect)

    monkeypatch.setattr(adapters, "get_target_disease_position", position)
    other = {"id": "MONDO_0009831", "name": "malignant pancreatic neoplasm", "symbol": "", "entity_type": "disease"}
    result = _compare({**_ranked_diseases_board(), "resolved_disease": {"e1": other}})
    assert calls == [(KRAS["id"], "MONDO_0009831", False)]
    own = result.payload["own_position"][0]
    assert own["rank_among_all"] == 47 and own["overall_association_score"] == 0.45
    assert own["score_gap_to_top"] == round(result.payload["top_overall_association_score"] - 0.45, 4)
    OUTPUT_MODELS["compare_disease_rank"].model_validate(result.payload)


def test_a_failed_own_position_lookup_is_a_partial_error(monkeypatch):
    import execution.adapters as adapters

    def boom(*args, **kwargs):
        raise OpenTargetsError("timeout")

    monkeypatch.setattr(adapters, "get_target_disease_position", boom)
    other = {"id": "MONDO_0009831", "name": "malignant pancreatic neoplasm", "symbol": "", "entity_type": "disease"}
    result = _compare({**_ranked_diseases_board(), "resolved_disease": {"e1": other}})
    assert result.status == "partial_error"
    assert result.payload["own_position"] == [] and "timeout" in result.error


def test_disease_rank_needs_a_ranking():
    result = _compare({"resolved_disease": {"e1": PDAC}})
    assert result.status == "error" and "disease_ranking" in result.error


def test_disease_rank_needs_exactly_one_disease():
    result = _compare(
        {**_ranked_diseases_board(), "resolved_disease": {"e1": PDAC, "e2": CRC}}
    )
    assert result.status == "error" and "one disease" in result.error


# ---------- genetic evidence without a clinical drug ----------

def _candidates_board():
    return {
        "resolved_disease": {"d": PDAC},
        "target_candidates": {
            "targets": [
                {"target_id": tid, "target_symbol": tid, "target_name": tid}
                for tid in ("T1", "T2", "T3")
            ]
        },
    }


def _fake_datatype_scores(monkeypatch, by_target):
    monkeypatch.setattr(
        more,
        "get_disease_targets_datatype_scores",
        lambda disease_id, target_ids: {
            "disease_id": disease_id,
            "disease_name": PDAC["name"],
            "requested_target_count": len(target_ids),
            "returned_target_count": len(by_target),
            "by_target": by_target,
        },
    )


def test_genetic_evidence_keeps_missing_scores_missing(monkeypatch):
    _fake_datatype_scores(
        monkeypatch,
        {
            "T1": {"datatype_scores": [
                {"datatype_id": "genetic_association", "score": 0.7},
                {"datatype_id": "literature", "score": 0.9},
            ]},
            "T2": {"datatype_scores": [{"datatype_id": "literature", "score": 0.5}]},
        },
    )
    result = ADAPTERS["retrieve_genetic_evidence"].run(
        _ctx("retrieve_genetic_evidence", board=_candidates_board())
    )
    scores = {r["target_id"]: r["genetic_evidence_score"] for r in result.payload["targets"]}
    assert scores == {"T1": 0.7, "T2": None, "T3": None}
    assert result.status == "success"
    assert result.provides == ["genetic_evidence"]
    OUTPUT_MODELS["retrieve_genetic_evidence"].model_validate(result.payload)


def test_genetic_evidence_needs_one_disease():
    board = _candidates_board()
    del board["resolved_disease"]
    result = ADAPTERS["retrieve_genetic_evidence"].run(
        _ctx("retrieve_genetic_evidence", board=board)
    )
    assert result.status == "error" and "one resolved disease" in result.error


def test_genetic_evidence_api_failure_is_an_error(monkeypatch):
    def boom(disease_id, target_ids):
        raise OpenTargetsError("timeout")

    monkeypatch.setattr(more, "get_disease_targets_datatype_scores", boom)
    result = ADAPTERS["retrieve_genetic_evidence"].run(
        _ctx("retrieve_genetic_evidence", board=_candidates_board())
    )
    assert result.status == "error" and "timeout" in result.error


def _genetic_and_stage_board():
    def stage(count):
        return {
            "drug_record_count": count,
            "stages_present": ["PHASE_2"] if count else [],
            "drugs": [],
        }

    scores = [("T1", 0.7), ("T2", 0.4), ("T3", None), ("T4", 0.9), ("T5", 0.8)]
    return {
        "genetic_evidence": {
            "disease_id": PDAC["id"],
            "datatype_id": "genetic_association",
            "targets": [
                {
                    "target_id": tid,
                    "target_symbol": tid,
                    "target_name": tid,
                    "genetic_evidence_score": score,
                }
                for tid, score in scores
            ],
            "limitations": [],
        },
        "clinical_stage_evidence": {
            "by_target": {"T1": stage(0), "T2": stage(2), "T3": stage(0), "T5": stage(0)},
            "failed_targets": {"T4": "timeout"},
        },
    }


def test_supported_without_drug_separates_none_from_unknown():
    result = ADAPTERS["filter_supported_without_clinical_drug"].run(
        _ctx("filter_supported_without_clinical_drug", board=_genetic_and_stage_board())
    )
    assert [t["target_id"] for t in result.payload["targets"]] == ["T1", "T5"]
    assert sorted(result.payload["excluded_target_ids"]) == ["T2", "T3"]
    assert result.payload["unevaluable_target_ids"] == ["T4"]
    assert result.status == "partial_error"
    OUTPUT_MODELS["filter_supported_without_clinical_drug"].model_validate(result.payload)


def test_supported_without_drug_excludes_a_zero_genetic_score():
    board = _genetic_and_stage_board()
    board["genetic_evidence"]["targets"][0]["genetic_evidence_score"] = 0  # T1
    result = ADAPTERS["filter_supported_without_clinical_drug"].run(
        _ctx("filter_supported_without_clinical_drug", board=board)
    )
    assert [t["target_id"] for t in result.payload["targets"]] == ["T5"]
    assert sorted(result.payload["excluded_target_ids"]) == ["T1", "T2", "T3"]


def test_supported_without_drug_applies_an_extra_score_filter():
    result = ADAPTERS["filter_supported_without_clinical_drug"].run(
        _ctx(
            "filter_supported_without_clinical_drug",
            board=_genetic_and_stage_board(),
            filters={"genetic_evidence_score": {"gte": 0.75}},
        )
    )
    assert [t["target_id"] for t in result.payload["targets"]] == ["T5"]
    assert "T1" in result.payload["excluded_target_ids"]


def test_supported_without_drug_rejects_an_unknown_filter_field():
    result = ADAPTERS["filter_supported_without_clinical_drug"].run(
        _ctx(
            "filter_supported_without_clinical_drug",
            board=_genetic_and_stage_board(),
            filters={"not_a_field": {"gte": 1}},
        )
    )
    assert result.status == "error" and "not_a_field" in result.error


def test_supported_without_drug_needs_both_inputs():
    result = ADAPTERS["filter_supported_without_clinical_drug"].run(
        _ctx("filter_supported_without_clinical_drug", board={})
    )
    assert result.status == "error" and "clinical_stage_evidence" in result.error


# ---------- first-in-class opportunity ----------

def test_genetic_and_somatic_evidence_stay_separate(monkeypatch):
    _fake_datatype_scores(
        monkeypatch,
        {
            "T1": {"datatype_scores": [
                {"datatype_id": "genetic_association", "score": 0.7},
                {"datatype_id": "somatic_mutation", "score": 0.9},
            ]},
            "T2": {"datatype_scores": [{"datatype_id": "somatic_mutation", "score": 0.4}]},
        },
    )
    result = ADAPTERS["retrieve_genetic_and_somatic_evidence"].run(
        _ctx("retrieve_genetic_and_somatic_evidence", board=_candidates_board())
    )
    rows = {
        r["target_id"]: (r["genetic_evidence_score"], r["somatic_evidence_score"])
        for r in result.payload["targets"]
    }
    assert rows == {"T1": (0.7, 0.9), "T2": (None, 0.4), "T3": (None, None)}
    assert result.provides == ["genetic_somatic_evidence"]
    OUTPUT_MODELS["retrieve_genetic_and_somatic_evidence"].model_validate(result.payload)


def _first_in_class_board():
    def drugs(count):
        return {"total_drug_count": count, "fetched_drug_count": count, "drugs": []}

    rows = [
        ("T1", 0.9, None),
        ("T2", 0.2, 0.3),
        ("T3", None, None),
        ("T4", None, 0.8),
        ("T5", 0.7, 0.6),
        ("T6", 0.95, 0.9),
    ]
    return {
        "genetic_somatic_evidence": {
            "disease_id": PDAC["id"],
            "datatype_ids": ["genetic_association", "somatic_mutation"],
            "targets": [
                {
                    "target_id": tid,
                    "target_symbol": tid,
                    "target_name": tid,
                    "genetic_evidence_score": g,
                    "somatic_evidence_score": s,
                }
                for tid, g, s in rows
            ],
            "limitations": [],
        },
        "target_drug_evidence": {
            "by_target": {
                "T1": drugs(0), "T2": drugs(0), "T3": drugs(0), "T5": drugs(3), "T6": drugs(0),
            },
            "failed_targets": {"T4": "timeout"},
        },
    }


_STRONG = {"max_genetic_somatic_score": {"gte": 0.6}}


def test_first_in_class_keeps_strong_evidence_with_no_drug_record():
    result = ADAPTERS["filter_first_in_class_candidates"].run(
        _ctx("filter_first_in_class_candidates", board=_first_in_class_board(), filters=_STRONG)
    )
    assert [t["target_id"] for t in result.payload["targets"]] == ["T1", "T6"]
    assert sorted(result.payload["excluded_target_ids"]) == ["T2", "T3", "T5"]
    assert result.payload["unevaluable_target_ids"] == ["T4"]
    assert result.status == "partial_error"
    OUTPUT_MODELS["filter_first_in_class_candidates"].model_validate(result.payload)


def test_first_in_class_without_a_stated_number_keeps_all_evidence_above_zero():
    # "Strong" with no number becomes the order (rank_opportunities), not a cutoff.
    board = _first_in_class_board()
    board["genetic_somatic_evidence"]["targets"].append(
        {"target_id": "T7", "target_symbol": "T7", "target_name": "T7",
         "genetic_evidence_score": 0.0, "somatic_evidence_score": 0.0}
    )
    board["target_drug_evidence"]["by_target"]["T7"] = {
        "total_drug_count": 0, "fetched_drug_count": 0, "drugs": [],
    }
    result = ADAPTERS["filter_first_in_class_candidates"].run(
        _ctx("filter_first_in_class_candidates", board=board)
    )
    assert [t["target_id"] for t in result.payload["targets"]] == ["T1", "T2", "T6"]
    assert sorted(result.payload["excluded_target_ids"]) == ["T3", "T5", "T7"]
    assert result.payload["unevaluable_target_ids"] == ["T4"]
    assert any("no cutoff" in text for text in result.payload["limitations"])
    OUTPUT_MODELS["filter_first_in_class_candidates"].model_validate(result.payload)


def test_first_in_class_rejects_an_unknown_filter_field():
    result = ADAPTERS["filter_first_in_class_candidates"].run(
        _ctx(
            "filter_first_in_class_candidates",
            board=_first_in_class_board(),
            filters={"not_a_field": {"gte": 1}},
        )
    )
    assert result.status == "error" and "not_a_field" in result.error


def test_first_in_class_needs_both_inputs():
    result = ADAPTERS["filter_first_in_class_candidates"].run(
        _ctx("filter_first_in_class_candidates", board={}, filters=_STRONG)
    )
    assert result.status == "error" and "target_drug_evidence" in result.error


def _opportunity_board():
    def candidate(tid, score):
        return {
            "target_id": tid,
            "target_symbol": tid,
            "max_genetic_somatic_score": score,
            "known_drug_count": 0,
        }

    def assessed(*values):
        return {
            "assessment_count": len(values),
            "assessments": [
                {"modality": f"M{i}", "value": value, "label": ""}
                for i, value in enumerate(values)
            ],
        }

    return {
        "first_in_class_candidates": {
            "targets": [candidate("T1", 0.9), candidate("T6", 0.95), candidate("T7", 0.8)]
        },
        "tractability_evidence": {
            "by_target": {"T1": assessed(True, False), "T6": assessed(False)},
            "failed_targets": {},
        },
    }


_OPPORTUNITY_RANKING = {
    "primary_metric": "max_genetic_somatic_score",
    "direction": "descending",
    "secondary_metrics": [],
}


def test_opportunities_are_ranked_by_the_metric_and_warn_about_tractability():
    result = ADAPTERS["rank_opportunities"].run(
        _ctx("rank_opportunities", board=_opportunity_board(), ranking=_OPPORTUNITY_RANKING)
    )
    ranked = {o["target_id"]: o for o in result.payload["opportunities"]}
    assert [o["target_id"] for o in result.payload["opportunities"]] == ["T6", "T1", "T7"]
    assert ranked["T1"]["warnings"] == []
    assert any("No tractability bucket" in w for w in ranked["T6"]["warnings"])
    assert any("not assessed" in w for w in ranked["T7"]["warnings"])
    OUTPUT_MODELS["rank_opportunities"].model_validate(result.payload)


def test_opportunity_ranking_needs_a_spec_and_candidates():
    no_spec = ADAPTERS["rank_opportunities"].run(
        _ctx("rank_opportunities", board=_opportunity_board())
    )
    assert no_spec.status == "error" and "ranking" in no_spec.error
    no_candidates = ADAPTERS["rank_opportunities"].run(
        _ctx("rank_opportunities", board={}, ranking=_OPPORTUNITY_RANKING)
    )
    assert no_candidates.status == "error" and "first_in_class_candidates" in no_candidates.error


def test_empty_candidate_list_gives_no_records():
    result = ADAPTERS["rank_opportunities"].run(
        _ctx(
            "rank_opportunities",
            board={"first_in_class_candidates": {"targets": []}},
            ranking=_OPPORTUNITY_RANKING,
        )
    )
    assert result.status == "no_records"


def test_opportunity_ranking_refuses_a_text_metric():
    result = ADAPTERS["rank_opportunities"].run(
        _ctx(
            "rank_opportunities",
            board=_opportunity_board(),
            ranking={"primary_metric": "target_symbol", "direction": "ascending", "secondary_metrics": []},
        )
    )
    assert result.status == "error" and "not numeric" in result.error
def _evidence_board():
    def pair(target, score, datasources):
        return {
            "disease_id": PDAC["id"],
            "disease_name": PDAC["name"],
            "target_id": target["id"],
            "target_symbol": target["symbol"],
            "overall_association_score": score,
            "datasource_scores": [{"datasource_id": d, "score": s} for d, s in datasources],
        }

    return {
        "disease_target_association": {
            "pairs": [
                pair(KRAS, 0.8, [("cancer_gene_census", 0.9), ("europepmc", 0.4)]),
                pair(TP53, 0.5, [("europepmc", 0.4), ("mystery_source", 0.1)]),
            ]
        }
    }


def _stub_datatypes(monkeypatch):
    monkeypatch.setattr(
        more,
        "get_association_datasource_types",
        lambda: {"cancer_gene_census": "somatic_mutation", "europepmc": "literature"},
    )
    monkeypatch.setattr(
        more,
        "get_disease_targets_datatype_scores",
        lambda disease_id, target_ids: {
            "by_target": {
                KRAS["id"]: {
                    "datatype_scores": [
                        {"datatype_id": "somatic_mutation", "score": 0.9},
                        {"datatype_id": "literature", "score": 0.4},
                    ]
                },
                TP53["id"]: {"datatype_scores": [{"datatype_id": "literature", "score": 0.4}]},
            }
        },
    )


def test_datasource_evidence_groups_datasources_by_datatype(monkeypatch):
    _stub_datatypes(monkeypatch)
    result = ADAPTERS["retrieve_datasource_evidence"].run(
        _ctx("retrieve_datasource_evidence", board=_evidence_board())
    )
    assert result.status == "success"
    assert result.provides == ["datasource_evidence"]
    kras, tp53 = result.payload["pairs"]
    by_type = {e["datatype_id"]: e for e in kras["datatypes"]}
    assert by_type["somatic_mutation"]["datatype_score"] == 0.9
    [census] = by_type["somatic_mutation"]["datasources"]
    assert census["datasource_id"] == "cancer_gene_census" and census["score"] == 0.9
    assert census["weight"] == 1.0 and census["contribution"] > 0
    # The types' shares add up to the pair's harmonic sum.
    shares = [e["weighted_contribution"] or 0 for e in kras["datatypes"]]
    assert all(share >= 0 for share in shares)
    tp53_types = {e["datatype_id"]: e for e in tp53["datatypes"]}
    assert tp53_types["unknown"]["datatype_score"] is None
    assert any("mystery_source" in text for text in result.payload["limitations"])
    OUTPUT_MODELS["retrieve_datasource_evidence"].model_validate(result.payload)


def test_evidence_type_filter_keeps_only_requested_types_and_missing_is_null(monkeypatch):
    _stub_datatypes(monkeypatch)
    result = ADAPTERS["retrieve_evidence_by_type"].run(
        _ctx(
            "retrieve_evidence_by_type",
            board=_evidence_board(),
            filters={"evidence_type": {"in": ["somatic_mutation", "Literature"]}},
        )
    )
    assert result.payload["evidence_type_filter"] == ["literature", "somatic_mutation"]
    tp53 = result.payload["pairs"][1]
    scores = {e["datatype_id"]: e["datatype_score"] for e in tp53["datatypes"]}
    assert scores == {"literature": 0.4, "somatic_mutation": None}
    OUTPUT_MODELS["retrieve_evidence_by_type"].model_validate(result.payload)


def test_evidence_by_type_needs_a_type_filter(monkeypatch):
    _stub_datatypes(monkeypatch)
    result = ADAPTERS["retrieve_evidence_by_type"].run(
        _ctx("retrieve_evidence_by_type", board=_evidence_board())
    )
    assert result.status == "error" and "evidence_type" in result.error


def test_datasource_evidence_refuses_unsupported_filters_and_missing_input(monkeypatch):
    _stub_datatypes(monkeypatch)
    bad_filter = ADAPTERS["retrieve_datasource_evidence"].run(
        _ctx("retrieve_datasource_evidence", board=_evidence_board(), filters={"top_n": 3})
    )
    assert bad_filter.status == "error" and "unsupported" in bad_filter.error
    no_pairs = ADAPTERS["retrieve_datasource_evidence"].run(
        _ctx("retrieve_datasource_evidence", board={})
    )
    assert no_pairs.status == "error" and "disease_target_association" in no_pairs.error


def test_datasource_evidence_reports_a_failed_lookup(monkeypatch):
    def boom():
        raise OpenTargetsError("metadata down")

    monkeypatch.setattr(more, "get_association_datasource_types", boom)
    result = ADAPTERS["retrieve_datasource_evidence"].run(
        _ctx("retrieve_datasource_evidence", board=_evidence_board())
    )
    assert result.status == "error" and "metadata down" in result.error


def _typed_board(shares=True):
    # weighted_contribution: the type's share of the association score.
    contribution = {
        ("KRAS", "literature"): 0.05, ("KRAS", "somatic_mutation"): 0.5,
        ("TP53", "literature"): 0.1, ("TP53", "somatic_mutation"): 0.1,
        ("TP53", "clinical"): 0.3,
    }

    def entry(name, score, symbol="KRAS"):
        share = contribution.get((symbol, name)) if shares else None
        return {"datatype_id": name, "datatype_score": score,
                "weighted_contribution": share, "datasources": []}

    return {
        "evidence_by_type": {
            "pairs": [
                {
                    "disease_id": PDAC["id"],
                    "target_id": KRAS["id"],
                    "target_symbol": "KRAS",
                    "datatypes": [
                        entry("literature", 0.4),
                        entry("somatic_mutation", 0.9),
                        entry("rna_expression", None),
                    ],
                },
                {
                    "disease_id": PDAC["id"],
                    "target_id": TP53["id"],
                    "target_symbol": "TP53",
                    "datatypes": [
                        entry("literature", 0.4, "TP53"),
                        entry("somatic_mutation", 0.4, "TP53"),
                        entry("clinical", 0.7, "TP53"),
                    ],
                },
            ]
        }
    }


_TYPE_RANKING = {
    "primary_metric": "datasource_contribution",
    "direction": "descending",
    "secondary_metrics": [],
}


def test_evidence_types_are_ranked_per_pair_with_missing_last_and_ties_flagged():
    result = ADAPTERS["compare_evidence_types"].run(
        _ctx("compare_evidence_types", board=_typed_board(), ranking=_TYPE_RANKING)
    )
    kras, tp53 = result.payload["pairs"]
    assert [e["datatype_id"] for e in kras["evidence_types"]] == [
        "somatic_mutation", "literature", "rna_expression",
    ]
    assert kras["top_evidence_type"] == "somatic_mutation" and not kras["top_is_tied"]
    assert tp53["top_evidence_type"] == "clinical"
    assert tp53["evidence_types"][1]["datatype_score"] == tp53["evidence_types"][2]["datatype_score"]
    OUTPUT_MODELS["compare_evidence_types"].model_validate(result.payload)


def test_evidence_types_rank_by_share_not_by_datatype_score():
    # KRAS-PDAC live (26.09): literature has the higher datatype score, but
    # europepmc weighs 0.2, so somatic mutation carries more of the score.
    board = _typed_board()
    kras = board["evidence_by_type"]["pairs"][0]
    for e in kras["datatypes"]:
        if e["datatype_id"] == "literature":
            e["datatype_score"], e["weighted_contribution"] = 0.996, 0.0303
        if e["datatype_id"] == "somatic_mutation":
            e["datatype_score"], e["weighted_contribution"] = 0.811, 0.4930
    result = ADAPTERS["compare_evidence_types"].run(
        _ctx("compare_evidence_types", board=board, ranking=_TYPE_RANKING)
    )
    ranked = result.payload["pairs"][0]
    assert ranked["ranked_by"] == "weighted_contribution"
    assert ranked["top_evidence_type"] == "somatic_mutation"
    raw = ADAPTERS["compare_evidence_types"].run(
        _ctx("compare_evidence_types", board=board,
             ranking={**_TYPE_RANKING, "primary_metric": "datatype_score"})
    )
    assert raw.payload["pairs"][0]["top_evidence_type"] == "literature"


def test_evidence_types_fall_back_to_datatype_score_without_shares():
    result = ADAPTERS["compare_evidence_types"].run(
        _ctx("compare_evidence_types", board=_typed_board(shares=False), ranking=_TYPE_RANKING)
    )
    kras = result.payload["pairs"][0]
    assert kras["ranked_by"] == "datatype_score"
    assert kras["top_evidence_type"] == "somatic_mutation"


def test_evidence_type_ranking_refuses_other_metrics_and_needs_input():
    other = ADAPTERS["compare_evidence_types"].run(
        _ctx(
            "compare_evidence_types",
            board=_typed_board(),
            ranking={"primary_metric": "overall_association_score", "direction": "descending", "secondary_metrics": []},
        )
    )
    assert other.status == "error" and "datatype_score" in other.error
    empty = ADAPTERS["compare_evidence_types"].run(_ctx("compare_evidence_types", board={}))
    assert empty.status == "error"


def test_normalized_dimensions_are_shared_and_gaps_stay_null():
    result = ADAPTERS["normalize_comparison_dimensions"].run(
        _ctx("normalize_comparison_dimensions", board=_typed_board())
    )
    assert result.payload["dimensions"] == ["clinical", "literature", "rna_expression", "somatic_mutation"]
    kras, tp53 = result.payload["rows"]
    assert kras["scores"]["clinical"] is None and tp53["scores"]["rna_expression"] is None
    assert kras["scores"]["somatic_mutation"] == 0.9
    OUTPUT_MODELS["normalize_comparison_dimensions"].model_validate(result.payload)


def test_compare_targets_names_a_leader_only_when_every_target_has_a_score():
    normalized = ADAPTERS["normalize_comparison_dimensions"].run(
        _ctx("normalize_comparison_dimensions", board=_typed_board())
    )
    result = ADAPTERS["compare_targets"].run(
        _ctx("compare_targets", board={"normalized_comparison": normalized.payload})
    )
    assert result.status == "success"
    by_type = {c["datatype_id"]: c for c in result.payload["comparisons"]}
    assert by_type["somatic_mutation"]["leader_target_id"] == KRAS["id"]
    assert by_type["somatic_mutation"]["complete"] is True
    assert by_type["literature"]["leader_target_id"] is None and by_type["literature"]["tied"]
    assert by_type["clinical"]["leader_target_id"] is None
    assert by_type["clinical"]["missing_target_ids"] == [KRAS["id"]]
    OUTPUT_MODELS["compare_targets"].model_validate(result.payload)


def test_compare_targets_needs_two_targets_in_one_disease():
    def board(rows):
        return {"normalized_comparison": {"dimensions": ["literature"], "rows": rows}}

    def row(disease, target):
        return {"disease_id": disease, "target_id": target, "scores": {"literature": 0.5}}

    one_target = ADAPTERS["compare_targets"].run(
        _ctx("compare_targets", board=board([row("D1", "T1")]))
    )
    assert one_target.status == "error" and "two targets" in one_target.error
    two_diseases = ADAPTERS["compare_targets"].run(
        _ctx("compare_targets", board=board([row("D1", "T1"), row("D2", "T2")]))
    )
    assert two_diseases.status == "error" and "one disease" in two_diseases.error
    nothing = ADAPTERS["compare_targets"].run(_ctx("compare_targets", board={}))
    assert nothing.status == "error"


ERLOTINIB = {"id": "CHEMBL553", "name": "ERLOTINIB", "symbol": "", "entity_type": "drug"}
OLAPARIB = {"id": "CHEMBL521686", "name": "OLAPARIB", "symbol": "", "entity_type": "drug"}
CANCER_AREA = [{"id": "MONDO_0045024", "name": "cancer or benign tumor"}]


def _drug_row(drug_id, name, stage):
    return {"drug_id": drug_id, "drug_name": name, "drug_type": "Small molecule", "max_clinical_stage": stage}


def _stub_disease_drugs(monkeypatch, drugs, total=None):
    monkeypatch.setattr(
        more,
        "get_disease_drug_records",
        lambda efo_id: {
            "disease_id": efo_id,
            "disease_name": PDAC["name"],
            "total_drug_count": len(drugs) if total is None else total,
            "fetched_drug_count": len(drugs),
            "drugs": [dict(d) for d in drugs],
        },
    )


def _disease_drug_board(with_drugs=True):
    board = {"resolved_disease": {"d": PDAC}}
    if with_drugs:
        board["resolved_drug"] = {"e": ERLOTINIB, "o": OLAPARIB}
    return board


def test_disease_drugs_are_limited_to_named_drugs_and_gaps_are_listed(monkeypatch):
    _stub_disease_drugs(
        monkeypatch,
        [_drug_row("CHEMBL553", "ERLOTINIB", "APPROVAL"), _drug_row("CHEMBL9", "OTHER", "PHASE_1")],
    )
    result = ADAPTERS["retrieve_disease_drugs"].run(
        _ctx("retrieve_disease_drugs", board=_disease_drug_board())
    )
    found = result.payload["by_disease"][PDAC["id"]]
    assert result.status == "success" and result.provides == ["disease_drug_evidence"]
    assert [d["drug_id"] for d in found["drugs"]] == ["CHEMBL553"]
    assert found["named_drugs_not_found"] == [{"drug_id": "CHEMBL521686", "drug_name": "OLAPARIB"}]
    OUTPUT_MODELS["retrieve_disease_drugs"].model_validate(result.payload)


def test_disease_drugs_without_named_drugs_list_every_record(monkeypatch):
    _stub_disease_drugs(
        monkeypatch,
        [_drug_row("CHEMBL553", "ERLOTINIB", "APPROVAL"), _drug_row("CHEMBL9", "OTHER", "PHASE_1")],
    )
    result = ADAPTERS["retrieve_disease_drugs"].run(
        _ctx("retrieve_disease_drugs", board=_disease_drug_board(with_drugs=False))
    )
    assert len(result.payload["by_disease"][PDAC["id"]]["drugs"]) == 2


def test_disease_drugs_report_truncation_and_no_records(monkeypatch):
    _stub_disease_drugs(monkeypatch, [_drug_row("CHEMBL553", "ERLOTINIB", "APPROVAL")], total=5)
    truncated = ADAPTERS["retrieve_disease_drugs"].run(
        _ctx("retrieve_disease_drugs", board=_disease_drug_board())
    )
    assert truncated.status == "partial_truncated" and truncated.truncated is True
    _stub_disease_drugs(monkeypatch, [])
    empty = ADAPTERS["retrieve_disease_drugs"].run(
        _ctx("retrieve_disease_drugs", board=_disease_drug_board())
    )
    assert empty.status == "no_records"


def test_disease_drugs_errors(monkeypatch):
    no_disease = ADAPTERS["retrieve_disease_drugs"].run(_ctx("retrieve_disease_drugs", board={}))
    assert no_disease.status == "error" and "resolved disease" in no_disease.error
    bad_filter = ADAPTERS["retrieve_disease_drugs"].run(
        _ctx("retrieve_disease_drugs", board=_disease_drug_board(), filters={"top_n": 3})
    )
    assert bad_filter.status == "error" and "unsupported" in bad_filter.error

    def boom(efo_id):
        raise OpenTargetsError("down")

    monkeypatch.setattr(more, "get_disease_drug_records", boom)
    failed = ADAPTERS["retrieve_disease_drugs"].run(
        _ctx("retrieve_disease_drugs", board=_disease_drug_board())
    )
    assert failed.status == "error" and "down" in failed.error


def _assoc_row(disease_id, name, score, areas):
    return {
        "disease_id": disease_id,
        "disease_name": name,
        "overall_association_score": score,
        "therapeutic_areas": areas,
    }


_ASSOC_ROWS = [
    _assoc_row(PDAC["id"], PDAC["name"], 0.9, CANCER_AREA),
    _assoc_row("D_PANC_CA", "pancreatic carcinoma", 0.85, CANCER_AREA),
    _assoc_row("D_LUNG", "lung carcinoma", 0.7, CANCER_AREA),
    _assoc_row("D_NOONAN", "Noonan syndrome", 0.8, [{"id": "EFO_0000508", "name": "genetic disorder"}]),
    _assoc_row("D_UNKNOWN", "unclassified disease", 0.1, []),
]


def _stub_assoc(monkeypatch, failing=()):
    def fake(target_id, top_n=10, indirect=False):
        if target_id in failing:
            raise OpenTargetsError("down")
        return {
            "target_id": target_id,
            "target_symbol": "SYM",
            "requested_disease_count": top_n,
            "returned_disease_count": len(_ASSOC_ROWS),
            "total_associated_disease_count": 2262,
            "diseases": [dict(row) for row in _ASSOC_ROWS],
        }

    monkeypatch.setattr(more, "get_target_associated_diseases", fake)
    monkeypatch.setattr(
        more,
        "get_disease_lineage",
        lambda efo_id: {
            "disease_id": efo_id,
            "disease_name": PDAC["name"],
            "ancestor_ids": ["D_PANC_CA"],
            "descendant_ids": [],
        },
    )


def _cancer_board(*target_ids):
    return {
        "resolved_disease": {"d": PDAC},
        "target_drug_evidence": {
            "by_drug": {
                "CHEMBL553": {
                    "drug_id": "CHEMBL553",
                    "drug_name": "ERLOTINIB",
                    "targets": [
                        {"target_id": t, "target_symbol": "SYM", "target_name": "n"}
                        for t in target_ids
                    ],
                }
            },
            "failed_drugs": {},
        },
    }


def test_target_cancers_keep_other_cancers_and_count_what_was_left_out(monkeypatch):
    _stub_assoc(monkeypatch)
    result = ADAPTERS["retrieve_target_cancers"].run(
        _ctx(
            "retrieve_target_cancers",
            board=_cancer_board("T1"),
            filters={"cancer_only": True, "exclude_index_disease": True},
        )
    )
    found = result.payload["by_target"]["T1"]
    assert [d["disease_id"] for d in found["diseases"]] == ["D_LUNG"]
    assert (found["excluded_index_count"], found["non_cancer_count"], found["unclassified_count"]) == (2, 1, 1)
    assert result.status == "partial_truncated" and result.truncated is True
    assert result.provides == ["target_cancer_evidence"]
    OUTPUT_MODELS["retrieve_target_cancers"].model_validate(result.payload)


def test_target_cancers_without_cancer_only_keep_everything_with_a_flag(monkeypatch):
    _stub_assoc(monkeypatch)
    result = ADAPTERS["retrieve_target_cancers"].run(
        _ctx("retrieve_target_cancers", board=_cancer_board("T1"), filters={"cancer_only": False})
    )
    flags = [d["is_cancer"] for d in result.payload["by_target"]["T1"]["diseases"]]
    assert flags == [True, True, True, False, None]


def test_target_cancers_use_resolved_targets_when_no_drug_targets_exist(monkeypatch):
    _stub_assoc(monkeypatch)
    result = ADAPTERS["retrieve_target_cancers"].run(
        _ctx("retrieve_target_cancers", board={"resolved_target": {"t": KRAS}})
    )
    assert list(result.payload["by_target"]) == [KRAS["id"]]


def test_one_failed_target_makes_target_cancers_partial(monkeypatch):
    _stub_assoc(monkeypatch, failing=("T_BAD",))
    result = ADAPTERS["retrieve_target_cancers"].run(
        _ctx("retrieve_target_cancers", board=_cancer_board("T_OK", "T_BAD"))
    )
    assert result.status == "partial_error"
    assert list(result.payload["failed_targets"]) == ["T_BAD"]
    assert "T_OK" in result.payload["by_target"]


def test_target_cancers_refuse_bad_input(monkeypatch):
    _stub_assoc(monkeypatch)

    def run(board, **filters):
        return ADAPTERS["retrieve_target_cancers"].run(
            _ctx("retrieve_target_cancers", board=board, filters=filters)
        )

    assert "unsupported" in run(_cancer_board("T1"), score={"gt": 0.5}).error
    assert "top_n" in run(_cancer_board("T1"), top_n=101).error
    assert "true or false" in run(_cancer_board("T1"), cancer_only="yes").error
    no_index = run({"target_drug_evidence": _cancer_board("T1")["target_drug_evidence"]}, exclude_index_disease=True)
    assert no_index.status == "error" and "resolved disease" in no_index.error
    assert run({}).status == "error"


def _join_board():
    def disease(disease_id, name, score):
        return {"disease_id": disease_id, "disease_name": name, "overall_association_score": score, "is_cancer": True}

    return {
        "disease_drug_evidence": {
            "by_disease": {
                PDAC["id"]: {
                    "disease_id": PDAC["id"],
                    "disease_name": PDAC["name"],
                    "drugs": [_drug_row("CHEMBL553", "ERLOTINIB", "APPROVAL")],
                }
            },
            "failed_diseases": {},
        },
        "target_drug_evidence": {
            "by_drug": {
                "CHEMBL553": {
                    "drug_id": "CHEMBL553",
                    "drug_name": "ERLOTINIB",
                    "targets": [{"target_id": "T_EGFR", "target_symbol": "EGFR"}],
                },
                "CHEMBL521686": {
                    "drug_id": "CHEMBL521686",
                    "drug_name": "OLAPARIB",
                    "targets": [{"target_id": "T_PARP1", "target_symbol": "PARP1"}],
                },
            },
            "failed_drugs": {},
        },
        "target_cancer_evidence": {
            "by_target": {
                "T_EGFR": {"diseases": [disease("D_LUNG", "lung carcinoma", 0.8), disease("D_GBM", "glioblastoma", 0.6)]},
                "T_PARP1": {"diseases": [disease("D_OVARY", "ovarian carcinoma", 0.7)]},
            },
            "failed_targets": {},
            "truncated": False,
        },
    }


def test_cross_indication_paths_join_drug_target_and_other_disease():
    result = ADAPTERS["join_cross_indication_paths"].run(
        _ctx("join_cross_indication_paths", board=_join_board())
    )
    assert result.status == "success" and result.provides == ["cross_indication_paths"]
    assert [(p["drug_id"], p["disease_id"]) for p in result.payload["paths"]] == [
        ("CHEMBL553", "D_LUNG"), ("CHEMBL553", "D_GBM"), ("CHEMBL521686", "D_OVARY"),
    ]
    assert {(g["target_id"], g["other_disease_count"]) for g in result.payload["groups"]} == {
        ("T_EGFR", 2), ("T_PARP1", 1),
    }
    records = {d["drug_id"]: d["index_disease_records"][0] for d in result.payload["drugs"]}
    assert records["CHEMBL553"]["found_in_source"] is True
    assert records["CHEMBL553"]["max_clinical_stage"] == "APPROVAL"
    assert records["CHEMBL521686"]["found_in_source"] is False
    assert records["CHEMBL521686"]["max_clinical_stage"] is None
    OUTPUT_MODELS["join_cross_indication_paths"].model_validate(result.payload)


def test_cross_indication_paths_flag_targets_without_disease_data():
    board = _join_board()
    del board["target_cancer_evidence"]["by_target"]["T_PARP1"]
    result = ADAPTERS["join_cross_indication_paths"].run(
        _ctx("join_cross_indication_paths", board=board)
    )
    assert result.status == "partial_error"
    assert "target:T_PARP1" in result.payload["incomplete"]
    assert len(result.payload["paths"]) == 2


def test_cross_indication_paths_need_all_three_inputs():
    result = ADAPTERS["join_cross_indication_paths"].run(
        _ctx("join_cross_indication_paths", board={})
    )
    assert result.status == "error" and "disease_drug_evidence" in result.error


def _cand_row(target_id, symbol):
    return {
        "rank": 1,
        "target_id": target_id,
        "target_symbol": symbol,
        "target_name": symbol,
        "overall_association_score": 0.5,
        "datasource_scores": [],
    }


def _kinase_candidates():
    def disease(disease_id, name, targets, total):
        return {
            "disease_id": disease_id,
            "disease_name": name,
            "targets": [_cand_row(t, s) for t, s in targets],
            "returned_target_count": len(targets),
            "total_associated_target_count": total,
        }

    def union(target_id, symbol, disease_ids):
        return {"target_id": target_id, "target_symbol": symbol, "target_name": symbol, "disease_ids": disease_ids}

    both = [PDAC["id"], "D_LUNG"]
    return {
        "targets": [
            union("T_EGFR", "EGFR", both),
            union("T_KRAS", "KRAS", both),
            union("T_BRAF", "BRAF", [PDAC["id"]]),
            union("T_NOCLASS", "NOCLASS", ["D_LUNG"]),
        ],
        "by_disease": {
            PDAC["id"]: disease(PDAC["id"], PDAC["name"], [("T_EGFR", "EGFR"), ("T_KRAS", "KRAS"), ("T_BRAF", "BRAF")], 500),
            "D_LUNG": disease("D_LUNG", "lung carcinoma", [("T_EGFR", "EGFR"), ("T_KRAS", "KRAS"), ("T_NOCLASS", "NOCLASS")], 400),
        },
        "failed_diseases": {},
    }


_KINASE_CLASSES = [{"id": 1, "label": "Enzyme", "level": "l1"}, {"id": 2, "label": "Kinase", "level": "l2"}]
_TARGET_CLASSES = {
    "T_EGFR": ("EGFR", _KINASE_CLASSES),
    "T_BRAF": ("BRAF", _KINASE_CLASSES),
    "T_KRAS": ("KRAS", [{"id": 1, "label": "Enzyme", "level": "l1"}, {"id": 3, "label": "Hydrolase", "level": "l2"}]),
    "T_NOCLASS": ("NOCLASS", []),
}


def _stub_classes(monkeypatch):
    monkeypatch.setattr(
        more,
        "get_target_classes",
        lambda ids: {
            tid: {"target_id": tid, "target_symbol": sym, "classes": classes}
            for tid, (sym, classes) in _TARGET_CLASSES.items()
            if tid in ids
        },
    )


def _classify(monkeypatch, **filters):
    _stub_classes(monkeypatch)
    return ADAPTERS["classify_kinase_targets"].run(
        _ctx("classify_kinase_targets", board={"target_candidates": _kinase_candidates()}, filters=filters)
    )


def test_kinase_filter_keeps_kinases_and_counts_the_rest(monkeypatch):
    result = _classify(monkeypatch, target_family_kinase=True)
    assert result.status == "success"
    assert result.provides == ["target_family_classification", "target_candidates"]
    assert [t["target_id"] for t in result.payload["targets"]] == ["T_EGFR", "T_BRAF"]
    pdac = result.payload["by_disease"][PDAC["id"]]
    lung = result.payload["by_disease"]["D_LUNG"]
    assert [t["target_id"] for t in pdac["targets"]] == ["T_EGFR", "T_BRAF"]
    assert (lung["kinase_count"], lung["non_kinase_count"], lung["unclassified_count"]) == (1, 1, 1)
    assert lung["total_associated_target_count"] == 400
    assert result.payload["classification"]["T_NOCLASS"]["is_kinase"] is None
    OUTPUT_MODELS["classify_kinase_targets"].model_validate(result.payload)


def test_classification_without_the_filter_drops_nothing(monkeypatch):
    result = _classify(monkeypatch)
    lung = result.payload["by_disease"]["D_LUNG"]["targets"]
    assert [t["is_kinase"] for t in lung] == [True, False, None]
    assert len(result.payload["targets"]) == 4


def test_classification_of_explicitly_resolved_targets(monkeypatch):
    _stub_classes(monkeypatch)
    egfr = {"id": "T_EGFR", "name": "EGFR", "symbol": "EGFR", "entity_type": "target"}
    result = ADAPTERS["classify_kinase_targets"].run(
        _ctx("classify_kinase_targets", board={"resolved_target": {"t": egfr}})
    )
    assert [t["is_kinase"] for t in result.payload["targets"]] == [True]
    assert result.payload["by_disease"] == {}


def test_classification_refuses_bad_input_and_reports_lookup_failure(monkeypatch):
    _stub_classes(monkeypatch)
    bad = _classify(monkeypatch, score=1)
    assert bad.status == "error" and "unsupported" in bad.error
    empty = ADAPTERS["classify_kinase_targets"].run(_ctx("classify_kinase_targets", board={}))
    assert empty.status == "error"

    def boom(ids):
        raise OpenTargetsError("down")

    monkeypatch.setattr(more, "get_target_classes", boom)
    failed = ADAPTERS["classify_kinase_targets"].run(
        _ctx("classify_kinase_targets", board={"target_candidates": _kinase_candidates()})
    )
    assert failed.status == "error" and "down" in failed.error


def _drugs(total, fetched, *stages):
    return {
        "total_drug_count": total,
        "fetched_drug_count": fetched,
        "drugs": [{"drug_id": f"D{i}", "max_clinical_stage": s} for i, s in enumerate(stages)],
    }


def _coverage_board(monkeypatch, failed=None, egfr=None):
    return {
        "target_candidates": _classify(monkeypatch, target_family_kinase=True).payload,
        "target_drug_evidence": {
            "by_target": {"T_EGFR": egfr or _drugs(3, 3, "APPROVAL"), "T_BRAF": _drugs(0, 0)},
            "failed_targets": failed or {},
        },
    }


def _define(board, **filters):
    return ADAPTERS["define_coverage_denominators"].run(
        _ctx("define_coverage_denominators", board=board, filters=filters)
    )


def test_coverage_denominators_use_kinase_targets_of_each_disease(monkeypatch):
    result = _define(_coverage_board(monkeypatch))
    groups = result.payload["by_disease"]
    assert groups[PDAC["id"]]["denominator_target_ids"] == ["T_EGFR", "T_BRAF"]
    assert groups[PDAC["id"]]["numerator_target_ids"] == ["T_EGFR"]
    assert groups["D_LUNG"]["denominator_target_ids"] == ["T_EGFR"]
    assert groups["D_LUNG"]["numerator_target_ids"] == ["T_EGFR"]
    assert result.status == "partial_truncated" and result.truncated is True
    assert "any indication" in result.payload["definition"]["scope"]
    OUTPUT_MODELS["define_coverage_denominators"].model_validate(result.payload)


def test_stage_filter_changes_the_numerator_only(monkeypatch):
    board = _coverage_board(monkeypatch, egfr=_drugs(3, 3, "PHASE_1"))
    result = _define(board, max_clinical_stage={"in": ["APPROVAL"]})
    group = result.payload["by_disease"][PDAC["id"]]
    assert group["numerator_target_ids"] == []
    assert group["denominator_target_ids"] == ["T_EGFR", "T_BRAF"]
    assert result.payload["definition"]["max_clinical_stage_filter"] == ["APPROVAL"]


def test_truncated_drug_list_without_a_qualifying_record_is_unevaluable(monkeypatch):
    board = _coverage_board(monkeypatch, egfr=_drugs(5, 3, "PHASE_1"))
    result = _define(board, max_clinical_stage={"in": ["APPROVAL"]})
    group = result.payload["by_disease"][PDAC["id"]]
    assert group["unevaluable_target_ids"] == ["T_EGFR"]
    assert group["denominator_target_ids"] == ["T_BRAF"]
    assert result.status == "partial_error"


def test_failed_drug_retrieval_is_unevaluable_not_uncovered(monkeypatch):
    result = _define(_coverage_board(monkeypatch, failed={"T_BRAF": "down"}))
    group = result.payload["by_disease"][PDAC["id"]]
    assert group["unevaluable_target_ids"] == ["T_BRAF"]
    assert group["denominator_target_ids"] == ["T_EGFR"]
    assert result.status == "partial_error"


def test_coverage_definition_needs_classified_targets_and_drug_evidence(monkeypatch):
    assert _define({}).status == "error"
    board = _coverage_board(monkeypatch)
    del board["target_drug_evidence"]
    assert "target_drug_evidence" in _define(board).error
    bad = _define(_coverage_board(monkeypatch), top_n=3)
    assert bad.status == "error" and "unsupported" in bad.error


def test_rates_divide_the_defined_numerator_by_the_defined_denominator(monkeypatch):
    definition = _define(_coverage_board(monkeypatch))
    result = ADAPTERS["calculate_coverage_rates"].run(
        _ctx("calculate_coverage_rates", board={"coverage_definition": definition.payload})
    )
    by_disease = {r["disease_id"]: r for r in result.payload["rates"]}
    pdac = by_disease[PDAC["id"]]
    assert (pdac["numerator"], pdac["denominator"], pdac["rate"]) == (1, 2, 0.5)
    assert by_disease["D_LUNG"]["rate"] == 1.0
    assert result.status == "partial_truncated"
    OUTPUT_MODELS["calculate_coverage_rates"].model_validate(result.payload)


def test_empty_denominator_gives_no_rate_not_zero():
    board = {
        "coverage_definition": {
            "definition": {},
            "by_disease": {
                "D1": {"disease_id": "D1", "denominator_count": 0, "numerator_count": 0, "unevaluable_target_ids": []}
            },
        }
    }
    result = ADAPTERS["calculate_coverage_rates"].run(_ctx("calculate_coverage_rates", board=board))
    assert result.payload["rates"][0]["rate"] is None
    assert result.status == "no_records"
    assert ADAPTERS["calculate_coverage_rates"].run(_ctx("calculate_coverage_rates", board={})).status == "error"


def _rate(disease_id, rate, denominator=4):
    return {
        "disease_id": disease_id,
        "disease_name": disease_id,
        "numerator": 0 if rate is None else int(rate * denominator),
        "denominator": denominator,
        "rate": rate,
        "unevaluable_count": 0,
    }


def _compare_rates(*rates, **extra):
    board = {"coverage_rates": {"definition": {"numerator": "x"}, "truncated": False, "rates": list(rates)}}
    return ADAPTERS["compare_disease_rates"].run(_ctx("compare_disease_rates", board=board, **extra))


def test_rates_are_compared_under_one_definition():
    result = _compare_rates(_rate("A", 0.5), _rate("B", 1.0))
    assert result.status == "success" and result.payload["comparable"] is True
    assert result.payload["differences"][0]["rate_difference"] == -0.5
    OUTPUT_MODELS["compare_disease_rates"].model_validate(result.payload)


def test_a_disease_without_a_rate_is_not_compared_as_zero():
    result = _compare_rates(_rate("A", 0.5), _rate("B", None))
    assert result.payload["comparable"] is False
    assert result.payload["differences"][0]["rate_difference"] is None
    assert result.status == "no_records"


def test_rate_comparison_needs_two_diseases_and_takes_no_filters():
    assert "two diseases" in _compare_rates(_rate("A", 0.5)).error
    bad = _compare_rates(_rate("A", 0.5), _rate("B", 1.0), filters={"top_n": 3})
    assert bad.status == "error" and "unsupported" in bad.error
    assert ADAPTERS["compare_disease_rates"].run(_ctx("compare_disease_rates", board={})).status == "error"


def _variant_entities(*mentions):
    return {f"e{i}": {"entity_type": "target", "mention": m} for i, m in enumerate(mentions, 1)}


def _stub_gene_resolution(monkeypatch, seen=None):
    def fake(mention, entity_type, entity_id=None, resolver=None):
        if seen is not None:
            seen.append(mention)
        return {"id": KRAS["id"], "name": KRAS["name"], "symbol": mention}

    monkeypatch.setattr(more, "resolve_mention", fake)


def test_variants_resolve_to_the_gene_and_keep_each_variant(monkeypatch):
    seen = []
    _stub_gene_resolution(monkeypatch, seen)
    result = ADAPTERS["resolve_target_variants"].run(
        _ctx(
            "resolve_target_variants",
            entities=_variant_entities("KRAS G12C", "KRAS p.G12D", "KRAS(Gly12Val)"),
        )
    )
    assert result.status == "success"
    assert result.provides == ["resolved_target", "resolved_target_variants"]
    assert seen == ["KRAS", "KRAS", "KRAS"]
    assert [e["variant"] for e in result.payload.values()] == ["G12C", "G12D", "Gly12Val"]
    assert all(e["variant_evidence_scope"] == "gene_level_only" for e in result.payload.values())
    OUTPUT_MODELS["resolve_target_variants"].model_validate(result.payload)


def test_a_mention_without_a_variant_is_refused(monkeypatch):
    _stub_gene_resolution(monkeypatch)
    result = ADAPTERS["resolve_target_variants"].run(
        _ctx("resolve_target_variants", entities=_variant_entities("KRAS"))
    )
    assert result.status == "error" and "variant" in result.error
    none = ADAPTERS["resolve_target_variants"].run(_ctx("resolve_target_variants"))
    assert none.status == "error"


def test_an_unresolvable_gene_is_an_error(monkeypatch):
    def boom(*args, **kwargs):
        raise OpenTargetsError("not found")

    monkeypatch.setattr(more, "resolve_mention", boom)
    result = ADAPTERS["resolve_target_variants"].run(
        _ctx("resolve_target_variants", entities=_variant_entities("KRAS G12C"))
    )
    assert result.status == "error" and "not found" in result.error


def test_variant_context_follows_the_drugs_and_mechanisms(monkeypatch):
    import execution.adapters as adapters_module

    _stub_gene_resolution(monkeypatch)
    resolved = ADAPTERS["resolve_target_variants"].run(
        _ctx("resolve_target_variants", entities=_variant_entities("KRAS G12C", "KRAS G12D"))
    ).payload
    monkeypatch.setattr(
        adapters_module,
        "get_target_drug_evidence_by_ids",
        lambda ensembl_id, efo_id: {
            "ensembl_id": ensembl_id,
            "efo_id": efo_id,
            "total_drug_count": 1,
            "fetched_drug_count": 1,
            "drugs": [
                {
                    "drug_id": "CHEMBL1",
                    "drug_name": "X",
                    "drug_type": "Small molecule",
                    "max_clinical_stage": "APPROVAL",
                    "mechanisms_of_action": [],
                    "disease_indications": [],
                    "exact_disease_match": False,
                }
            ],
        },
    )
    drugs = ADAPTERS["retrieve_target_drugs"].run(
        _ctx("retrieve_target_drugs", board={"resolved_target": resolved})
    )
    context = drugs.payload["variant_context"]
    # Drug variant groups come from ChEMBL mechanisms (stubbed: none recorded).
    assert context["evidence_scope"] == "drug_mechanism_variant_from_chembl"
    assert [d["drug_id"] for d in context["variant_groups"]["unannotated"]] == ["CHEMBL1"]
    assert [v["variant"] for v in context["requested_variants"]] == ["G12C", "G12D"]
    assert len(drugs.payload["by_target"]) == 1

    monkeypatch.setattr(
        more,
        "get_drug_targets_by_id",
        lambda chembl_id: {
            "drug_id": chembl_id,
            "drug_name": "X",
            "drug_type": "Small molecule",
            "mechanism_count": 1,
            "mechanisms": [
                {
                    "action_type": "INHIBITOR",
                    "mechanism_of_action": "GTPase KRas inhibitor",
                    "target_ids": [KRAS["id"]],
                }
            ],
            "targets": [{"target_id": KRAS["id"], "target_symbol": "KRAS", "target_name": "KRAS"}],
            "limitations": [],
        },
    )
    mechanisms = ADAPTERS["retrieve_mechanisms"].run(
        _ctx("retrieve_mechanisms", board={"target_drug_evidence": drugs.payload})
    )
    # The mechanism step carries the drug step's variant context forward.
    assert mechanisms.payload["variant_context"]["evidence_scope"] == "drug_mechanism_variant_from_chembl"


def test_plain_targets_get_no_variant_context(monkeypatch):
    import execution.adapters as adapters_module

    monkeypatch.setattr(
        adapters_module,
        "get_target_drug_evidence_by_ids",
        lambda ensembl_id, efo_id: {
            "ensembl_id": ensembl_id,
            "efo_id": efo_id,
            "total_drug_count": 0,
            "fetched_drug_count": 0,
            "drugs": [],
        },
    )
    result = ADAPTERS["retrieve_target_drugs"].run(
        _ctx("retrieve_target_drugs", board={"resolved_target": {"t": KRAS}})
    )
    assert "variant_context" not in result.payload


T1 = {"id": "T1", "name": "n1", "symbol": "S1", "entity_type": "target"}
T2 = {"id": "T2", "name": "n2", "symbol": "S2", "entity_type": "target"}
_TWO_TARGETS = {"resolved_target": {"t1": T1, "t2": T2}}


def _event(event, tissue_id=None, tissue_label=None):
    return {
        "event": event,
        "event_id": "EFO_1",
        "datasource": "ToxCast",
        "literature": "123",
        "url": None,
        "effects": [{"direction": "Inhibition/Decrease/Downregulation", "dosing": "general"}],
        "biosamples": (
            [
                {
                    "tissue_id": tissue_id,
                    "tissue_label": tissue_label,
                    "cell_label": None,
                    "cell_format": None,
                }
            ]
            if tissue_id
            else []
        ),
    }


def _stub_safety(monkeypatch, events_by_target, failing=()):
    def fake(target_id):
        if target_id in failing:
            raise OpenTargetsError("down")
        events = events_by_target.get(target_id, [])
        return {
            "target_id": target_id,
            "target_symbol": "S" + target_id[1:],
            "event_count": len(events),
            "events": events,
        }

    monkeypatch.setattr(more, "get_target_safety_liabilities", fake)


def test_safety_events_are_listed_per_target_and_none_is_not_an_error(monkeypatch):
    _stub_safety(monkeypatch, {"T1": [_event("liver toxicity", "UBERON_0002107", "liver")]})
    result = ADAPTERS["retrieve_safety_evidence"].run(
        _ctx("retrieve_safety_evidence", board=_TWO_TARGETS)
    )
    assert result.status == "success" and result.provides == ["safety_evidence"]
    assert result.payload["by_target"]["T1"]["event_count"] == 1
    assert result.payload["by_target"]["T2"]["events"] == []
    OUTPUT_MODELS["retrieve_safety_evidence"].model_validate(result.payload)


def test_safety_with_no_events_anywhere_is_no_records_and_failures_are_partial(monkeypatch):
    _stub_safety(monkeypatch, {})
    empty = ADAPTERS["retrieve_safety_evidence"].run(
        _ctx("retrieve_safety_evidence", board=_TWO_TARGETS)
    )
    assert empty.status == "no_records"
    _stub_safety(monkeypatch, {"T1": [_event("x")]}, failing=("T2",))
    partial = ADAPTERS["retrieve_safety_evidence"].run(
        _ctx("retrieve_safety_evidence", board=_TWO_TARGETS)
    )
    assert partial.status == "partial_error" and list(partial.payload["failed_targets"]) == ["T2"]


def test_safety_refuses_bad_input(monkeypatch):
    _stub_safety(monkeypatch, {})
    run = lambda board, **filters: ADAPTERS["retrieve_safety_evidence"].run(
        _ctx("retrieve_safety_evidence", board=board, filters=filters)
    )
    assert "unsupported" in run(_TWO_TARGETS, top_n=3).error
    assert "true" in run(_TWO_TARGETS, safety_evidence=False).error
    assert run({}).status == "error"
    assert run(_TWO_TARGETS, safety_evidence=True).status == "no_records"


def _report(report_id, status, why=None, categories=()):
    return {
        "report_id": report_id,
        "report_type": "INDICATION",
        "source": "ClinicalTrials.gov",
        "provider": "x",
        "url": f"https://example.org/{report_id}",
        "title": "t",
        "year": 2020,
        "phase": "PHASE2",
        "clinical_stage": "PHASE_2",
        "overall_status": status,
        "why_stopped": why,
        "stop_reason_categories": list(categories),
        "diseases": ["pancreatic neoplasm"],
        "drugs": [{"drug_id": "CHEMBL1", "drug_name": "X"}],
    }


def _stub_reports(monkeypatch, reports, total=None):
    monkeypatch.setattr(
        more,
        "get_target_clinical_reports",
        lambda target_id: {
            "target_id": target_id,
            "target_symbol": "S" + target_id[1:],
            "total_drug_row_count": 4 if total is None else total,
            "fetched_drug_row_count": 4,
            "reports": [dict(r) for r in reports],
        },
    )


_REPORTS = [
    _report("R1", "TERMINATED", "Sponsor decision", ["business_administrative"]),
    _report("R2", "TERMINATED"),
    _report("R3", "COMPLETED"),
    _report("R4", "WITHDRAWN", "No funding"),
]


def test_terminations_quote_the_reason_and_flag_missing_ones(monkeypatch):
    _stub_reports(monkeypatch, _REPORTS)
    result = ADAPTERS["retrieve_trial_terminations"].run(
        _ctx("retrieve_trial_terminations", board={"resolved_target": {"t1": T1}})
    )
    found = result.payload["by_target"]["T1"]
    assert [t["report_id"] for t in found["terminations"]] == ["R1", "R2"]
    assert found["terminations"][0]["why_stopped"] == "Sponsor decision"
    assert [t["reason_recorded"] for t in found["terminations"]] == [True, False]
    assert (
        found["report_count_scanned"],
        found["terminated_count"],
        found["without_reason_count"],
    ) == (4, 2, 1)
    assert result.provides == ["trial_termination_evidence"] and result.status == "success"
    OUTPUT_MODELS["retrieve_trial_terminations"].model_validate(result.payload)


def test_termination_status_filter_is_case_insensitive_and_truncation_is_flagged(monkeypatch):
    _stub_reports(monkeypatch, _REPORTS, total=9)
    result = ADAPTERS["retrieve_trial_terminations"].run(
        _ctx(
            "retrieve_trial_terminations",
            board={"resolved_target": {"t1": T1}},
            filters={"trial_status": {"in": ["withdrawn", "Terminated"]}},
        )
    )
    assert result.payload["status_filter"] == ["TERMINATED", "WITHDRAWN"]
    assert result.payload["by_target"]["T1"]["terminated_count"] == 3
    assert result.status == "partial_truncated" and result.truncated is True


def test_terminations_with_none_found_or_bad_input(monkeypatch):
    _stub_reports(monkeypatch, [_report("R3", "COMPLETED")])
    none = ADAPTERS["retrieve_trial_terminations"].run(
        _ctx("retrieve_trial_terminations", board={"resolved_target": {"t1": T1}})
    )
    assert none.status == "no_records"
    bad = ADAPTERS["retrieve_trial_terminations"].run(
        _ctx(
            "retrieve_trial_terminations",
            board={"resolved_target": {"t1": T1}},
            filters={"top_n": 1},
        )
    )
    assert bad.status == "error" and "unsupported" in bad.error
    assert ADAPTERS["retrieve_trial_terminations"].run(
        _ctx("retrieve_trial_terminations")
    ).status == "error"


def _warning(kind, year=None, country=None, toxicity=None, why=None):
    return {"warningType": kind, "year": year, "country": country,
            "toxicityClass": toxicity, "description": why}


def test_market_withdrawals_keep_each_distinct_record_once():
    from query_opentargets import market_withdrawals

    drug = {
        "id": "CHEMBL122",
        "name": "ROFECOXIB",
        "drugWarnings": [
            _warning("Black Box Warning", country="United States"),
            _warning("Withdrawn", 2004, "Worldwide", "cardiotoxicity", "Risk for heart attack and stroke"),
            _warning("Withdrawn", 2004, "Worldwide", "cardiotoxicity", "Risk for heart attack and stroke"),
            _warning("Withdrawn", 2004, "Worldwide", "neurotoxicity", "Increased risk of strokes"),
        ],
    }
    assert market_withdrawals(drug) == {
        "drug_id": "CHEMBL122",
        "drug_name": "ROFECOXIB",
        "countries": ["Worldwide"],
        "years": [2004],
        "toxicity_classes": ["cardiotoxicity", "neurotoxicity"],
        "reasons": ["Risk for heart attack and stroke", "Increased risk of strokes"],
    }
    # A black-box warning alone is not a withdrawal.
    assert market_withdrawals({"id": "D", "name": "X", "drugWarnings": drug["drugWarnings"][:1]}) is None
    assert market_withdrawals({"id": "D", "name": "X"}) is None


def _withdrawn(drug_id, name, why, toxicity=()):
    return {"drug_id": drug_id, "drug_name": name, "countries": ["Worldwide"], "years": [2004],
            "toxicity_classes": list(toxicity), "reasons": [why] if why else []}


def _stub_reports_with_withdrawals(monkeypatch, reports, drug_ids, withdrawals):
    monkeypatch.setattr(
        more,
        "get_target_clinical_reports",
        lambda target_id: {
            "target_id": target_id, "target_symbol": "S" + target_id[1:],
            "total_drug_row_count": 4, "fetched_drug_row_count": 4,
            "reports": [dict(r) for r in reports],
            "drug_ids_checked_for_withdrawal": list(drug_ids),
            "market_withdrawals": [dict(w) for w in withdrawals],
        },
    )


def test_terminations_also_say_which_drugs_left_the_market(monkeypatch):
    _stub_reports_with_withdrawals(
        monkeypatch, _REPORTS, ["D1", "D2", "D3"],
        [_withdrawn("D2", "ROFECOXIB", "Risk for heart attack", ["cardiotoxicity"])],
    )
    result = ADAPTERS["retrieve_trial_terminations"].run(
        _ctx("retrieve_trial_terminations", board={"resolved_target": {"t1": T1}})
    )
    payload = result.payload
    assert payload["market_withdrawal_check"] == (
        "3 drugs checked; 1 withdrawn from the market: ROFECOXIB"
    )
    assert payload["market_withdrawals"][0]["target_symbols"] == ["S1"]
    assert payload["by_target"]["T1"]["drugs_checked_for_withdrawal"] == 3
    assert any("separate from trial terminations" in t for t in payload["limitations"])
    OUTPUT_MODELS["retrieve_trial_terminations"].model_validate(payload)

    # None withdrawn still reads as checked; a withdrawal alone is a finding.
    _stub_reports_with_withdrawals(monkeypatch, [_report("R3", "COMPLETED")], ["D1"], [])
    none = ADAPTERS["retrieve_trial_terminations"].run(
        _ctx("retrieve_trial_terminations", board={"resolved_target": {"t1": T1}})
    )
    assert none.status == "no_records"
    assert none.payload["market_withdrawal_check"] == (
        "1 drugs checked; none has a market withdrawal record"
    )
    _stub_reports_with_withdrawals(
        monkeypatch, [_report("R3", "COMPLETED")], ["D1"], [_withdrawn("D1", "A", "x")],
    )
    alone = ADAPTERS["retrieve_trial_terminations"].run(
        _ctx("retrieve_trial_terminations", board={"resolved_target": {"t1": T1}})
    )
    assert alone.status == "success"


def test_withdrawals_are_classified_apart_from_trial_records(monkeypatch):
    _stub_reports_with_withdrawals(
        monkeypatch, _REPORTS, ["D1", "D2", "D3"],
        [
            _withdrawn("D2", "ROFECOXIB", "Risk for heart attack", ["cardiotoxicity"]),
            _withdrawn("D3", "OLDDRUG", "Lack of efficacy in confirmatory trial"),
            _withdrawn("D1", "QUIET", None),
        ],
    )
    stopped = ADAPTERS["retrieve_trial_terminations"].run(
        _ctx("retrieve_trial_terminations", board={"resolved_target": {"t1": T1}})
    )
    classified = ADAPTERS["classify_termination_reasons"].run(
        _ctx("classify_termination_reasons", inputs={"stopped": stopped.payload})
    )
    payload = classified.payload
    by_name = {w["drug_name"]: w for w in payload["market_withdrawals"]}
    assert by_name["ROFECOXIB"]["categories"] == ["safety"]
    assert by_name["OLDDRUG"]["categories"] == ["efficacy"]
    assert by_name["QUIET"]["categories"] == ["no_reason_recorded"]
    assert payload["market_withdrawal_check"].startswith("3 drugs checked; 3 withdrawn")
    # Trial records are counted as before, without the withdrawals.
    assert sum(payload["category_counts"].values()) == len(payload["records"]) == 2
    OUTPUT_MODELS["classify_termination_reasons"].model_validate(payload)

    programs = ADAPTERS["aggregate_failed_programs"].run(
        _ctx("aggregate_failed_programs", inputs={"classified": payload})
    )
    assert programs.payload["market_withdrawal_check"] == payload["market_withdrawal_check"]
    assert len(programs.payload["market_withdrawals"]) == 3


def test_classification_without_a_withdrawal_check_is_unchanged():
    payload = {"by_target": {"T1": {"terminations": [
        {**_report("R1", "TERMINATED", "Toxicity"), "reason_recorded": True},
    ]}}}
    classified = ADAPTERS["classify_termination_reasons"].run(
        _ctx("classify_termination_reasons", inputs={"stopped": payload})
    )
    assert "market_withdrawals" not in classified.payload
    assert classified.payload["category_counts"] == {"safety": 1}


def _expr_row(datasource, tissue_id, tissue, median, unit="TPM", datatype="rna", celltype=None):
    return {
        "datasource_id": datasource,
        "datatype_id": datatype,
        "unit": unit,
        "tissue_id": tissue_id,
        "tissue_name": tissue,
        "celltype_name": celltype,
        "median": median,
        "min": None,
        "max": None,
        "q1": None,
        "q3": None,
        "specificity_score": None,
        "distribution_score": 0.1,
    }


_EXPR_ROWS = [
    _expr_row("gtex", "UBERON_0002107", "liver", 50.0),
    _expr_row("gtex", "UBERON_0000955", "brain", 10.0),
    _expr_row("gtex", "UBERON_0000948", "heart", None),
    _expr_row("hpa", "UBERON_0002048", "lung", 3.0, unit="level", datatype="protein"),
    _expr_row(
        "hpa", "UBERON_0002107", "liver", 1.0, unit="level", datatype="protein", celltype="hepatocyte"
    ),
]


def _stub_expression(monkeypatch, total=5):
    monkeypatch.setattr(
        more,
        "get_target_baseline_expression",
        lambda target_id: {
            "target_id": target_id,
            "target_symbol": "S" + target_id[1:],
            "total_row_count": total,
            "fetched_row_count": len(_EXPR_ROWS),
            "rows": [dict(r) for r in _EXPR_ROWS],
        },
    )


def test_expression_is_grouped_by_source_and_unit_and_ranked_with_missing_last(monkeypatch):
    _stub_expression(monkeypatch)
    result = ADAPTERS["retrieve_normal_tissue_expression"].run(
        _ctx("retrieve_normal_tissue_expression", board={"resolved_target": {"t1": T1}})
    )
    groups = result.payload["by_target"]["T1"]["groups"]
    assert set(groups) == {
        "gtex|rna|TPM|tissue",
        "hpa|protein|level|tissue",
        "hpa|protein|level|cell_type",
    }
    assert [r["tissue_name"] for r in groups["gtex|rna|TPM|tissue"]["top"]] == [
        "liver",
        "brain",
        "heart",
    ]
    assert groups["gtex|rna|TPM|tissue"]["top"][-1]["median"] is None
    index = result.payload["by_target"]["T1"]["tissue_index"]
    assert [e["datasource_id"] for e in index["UBERON_0002107"]] == ["gtex"]
    assert result.status == "success"
    OUTPUT_MODELS["retrieve_normal_tissue_expression"].model_validate(result.payload)


def test_expression_top_n_tissue_filter_and_ranking_direction(monkeypatch):
    _stub_expression(monkeypatch)
    ranking = {
        "primary_metric": "expression_by_tissue",
        "direction": "ascending",
        "secondary_metrics": [],
    }
    result = ADAPTERS["retrieve_normal_tissue_expression"].run(
        _ctx(
            "retrieve_normal_tissue_expression",
            board={"resolved_target": {"t1": T1}},
            filters={"top_n": 1, "tissue": {"in": ["Liver", "brain"]}},
            ranking=ranking,
        )
    )
    top = result.payload["by_target"]["T1"]["groups"]["gtex|rna|TPM|tissue"]["top"]
    assert [r["tissue_name"] for r in top] == ["brain"]


def test_expression_refuses_bad_input_and_flags_truncation(monkeypatch):
    _stub_expression(monkeypatch, total=99)
    run = lambda **extra: ADAPTERS["retrieve_normal_tissue_expression"].run(
        _ctx("retrieve_normal_tissue_expression", board={"resolved_target": {"t1": T1}}, **extra)
    )
    assert run().status == "partial_truncated"
    assert "unsupported" in run(filters={"score": 1}).error
    assert "normal tissue" in run(filters={"normal_tissue": False}).error
    assert "top_n" in run(filters={"top_n": 0}).error
    bad_metric = {"primary_metric": "p_value", "direction": "descending", "secondary_metrics": []}
    assert "median" in run(ranking=bad_metric).error
    assert ADAPTERS["retrieve_normal_tissue_expression"].run(
        _ctx("retrieve_normal_tissue_expression")
    ).status == "error"


def _integration_board(monkeypatch):
    _stub_safety(
        monkeypatch,
        {
            "T1": [
                _event("liver toxicity", "UBERON_0002107", "liver"),
                _event("neurotoxicity", "UBERON_9999999", "unknown tissue"),
                _event("general event"),
            ]
        },
    )
    _stub_reports(monkeypatch, _REPORTS)
    _stub_expression(monkeypatch)
    board = {"resolved_target": {"t1": T1}}
    for operation in (
        "retrieve_safety_evidence",
        "retrieve_trial_terminations",
        "retrieve_normal_tissue_expression",
    ):
        result = ADAPTERS[operation].run(_ctx(operation, board=board))
        for capability in result.provides:
            board[capability] = result.payload
    return board


def test_integration_matches_event_tissues_to_expression_by_id_only(monkeypatch):
    result = ADAPTERS["integrate_safety_and_expression"].run(
        _ctx("integrate_safety_and_expression", board=_integration_board(monkeypatch))
    )
    assert result.status == "success" and result.provides == ["safety_expression_integration"]
    item = result.payload["targets"][0]
    liver, other, general = item["risks"]
    assert [e["median"] for e in liver["tissues"][0]["expression"]] == [50.0]
    assert other["tissues"][0]["expression"] == []
    assert general["tissues"] == []
    assert len(item["terminations"]) == 2 and item["expression_groups"]
    assert result.payload["sources_missing"] == []
    OUTPUT_MODELS["integrate_safety_and_expression"].model_validate(result.payload)


def test_integration_works_with_one_source_and_marks_gaps(monkeypatch):
    board = _integration_board(monkeypatch)
    result = ADAPTERS["integrate_safety_and_expression"].run(
        _ctx(
            "integrate_safety_and_expression",
            board={"safety_evidence": board["safety_evidence"]},
        )
    )
    item = result.payload["targets"][0]
    assert item["terminations"] is None and item["expression_groups"] is None
    assert item["risks"][0]["tissues"][0]["expression"] is None
    assert result.payload["sources_missing"] == [
        "trial_termination_evidence",
        "normal_tissue_expression",
    ]


def test_integration_carries_failures_and_needs_some_input(monkeypatch):
    board = _integration_board(monkeypatch)
    board["safety_evidence"] = {**board["safety_evidence"], "failed_targets": {"T2": "down"}}
    result = ADAPTERS["integrate_safety_and_expression"].run(
        _ctx("integrate_safety_and_expression", board=board)
    )
    assert result.status == "partial_error"
    assert result.payload["failed_targets"]["safety_evidence"] == {"T2": "down"}
    assert ADAPTERS["integrate_safety_and_expression"].run(
        _ctx("integrate_safety_and_expression", board={})
    ).status == "error"


def test_a_tumour_suppressor_like_target_is_not_a_first_in_class_opportunity():
    # Decision of 2026-11-22: a loss of function that raises risk means
    # inhibiting the target goes the wrong way, so "no drug" is no opportunity.
    board = _first_in_class_board()
    for row in board["genetic_somatic_evidence"]["targets"]:
        row["direction_of_effect"] = {"T6": "inhibition_inconsistent"}.get(row["target_id"], "unknown")
    result = ADAPTERS["filter_first_in_class_candidates"].run(
        _ctx("filter_first_in_class_candidates", board=board, filters=_STRONG)
    )
    assert [t["target_id"] for t in result.payload["targets"]] == ["T1"]
    assert result.payload["not_an_inhibition_opportunity_ids"] == ["T6"]
    OUTPUT_MODELS["filter_first_in_class_candidates"].model_validate(result.payload)


def test_genetic_evidence_carries_germline_scope_and_direction(monkeypatch):
    _fake_datatype_scores(monkeypatch, {
        "T1": {"datatype_scores": [{"datatype_id": "somatic_mutation", "score": 0.8}]},
        "T2": {"datatype_scores": [{"datatype_id": "genetic_association", "score": 0.5}]},
    })
    monkeypatch.setattr(more, "get_evidence_directions", lambda efo_id, ids: {
        "disease_id": efo_id, "fetched_rows": 3, "total_rows": 3,
        "by_target": {
            "T1": {"germline": {}, "somatic": {"GoF/risk": 3}},
            "T2": {"germline": {"LoF/risk": 1}, "somatic": {"LoF/risk": 2}},
        },
    })
    board = {"resolved_disease": {"d": PDAC}, "target_candidates": {
        "targets": [{"target_id": t, "target_symbol": t, "target_name": t} for t in ("T1", "T2", "T3")]}}
    result = ADAPTERS["retrieve_genetic_and_somatic_evidence"].run(
        _ctx("retrieve_genetic_and_somatic_evidence", board=board)
    )
    rows = {r["target_id"]: r for r in result.payload["targets"]}
    assert rows["T1"]["direction_of_effect"] == "inhibition_consistent"
    assert rows["T2"]["direction_of_effect"] == "inhibition_inconsistent"
    assert rows["T3"]["direction_of_effect"] == "unknown"
    assert "gwas_credible_sets" in result.payload["germline_datasources"]
    assert "cancer_gene_census" in result.payload["somatic_datasources"]
    assert any("germline" in note for note in result.payload["limitations"])


def test_direction_summary():
    from execution.analysis import direction_of_effect

    assert direction_of_effect({"germline": {"GoF/risk": 1}, "somatic": {"LoF/risk": 1}}) == "mixed"
    assert direction_of_effect({"germline": {"LoF/protect": 2}, "somatic": {}}) == "inhibition_consistent"
    assert direction_of_effect({"germline": {"unrecorded/risk": 4}, "somatic": {}}) == "unknown"


def test_variant_drugs_fall_into_three_groups(monkeypatch):
    # Decision of 2026-11-23: variant-specific, source-confirmed multi-variant
    # or pan-RAS, and unannotated (unknown, not assumed pan-RAS).
    import requests

    import execution.adapters as adapters_module

    _stub_gene_resolution(monkeypatch)
    resolved = ADAPTERS["resolve_target_variants"].run(
        _ctx("resolve_target_variants", entities=_variant_entities("KRAS G12C", "KRAS G12D"))
    ).payload

    def drug(drug_id, name):
        return {"drug_id": drug_id, "drug_name": name, "drug_type": "Small molecule",
                "max_clinical_stage": "APPROVAL", "mechanisms_of_action": [],
                "disease_indications": [], "exact_disease_match": False}

    monkeypatch.setattr(adapters_module, "get_target_drug_evidence_by_ids", lambda e, d: {
        "ensembl_id": e, "efo_id": d, "total_drug_count": 3, "fetched_drug_count": 3,
        "drugs": [drug("SOTO", "SOTORASIB"), drug("SALI", "SALIRASIB"), drug("PLAIN", "PLAIN")],
    })
    kras = {"accessions": ["P01116"], "target_type": "SINGLE PROTEIN"}
    monkeypatch.setattr(adapters_module, "get_mechanism_variants", lambda ids: {
        "SOTO": [{"mutation": "G12C", **kras}],
        "SALI": [{"mutation": None, "accessions": ["P01112", "P01111", "P01116"], "target_type": "PROTEIN FAMILY"}],
        "PLAIN": [{"mutation": None, **kras}],
    })
    result = ADAPTERS["retrieve_target_drugs"].run(
        _ctx("retrieve_target_drugs", board={"resolved_target": resolved})
    )
    groups = result.payload["variant_context"]["variant_groups"]
    assert [d["drug_name"] for d in groups["variant_specific"]] == ["SOTORASIB"]
    assert groups["variant_specific"][0]["matches_requested"] == ["G12C"]
    assert [d["drug_name"] for d in groups["multi_variant_or_pan_ras"]] == ["SALIRASIB"]
    assert groups["multi_variant_or_pan_ras"][0]["ras_proteins"] == ["HRAS", "KRAS", "NRAS"]
    assert [d["drug_name"] for d in groups["unannotated"]] == ["PLAIN"]

    def down(ids):
        raise requests.ConnectionError("chembl down")

    monkeypatch.setattr(adapters_module, "get_mechanism_variants", down)
    failed = ADAPTERS["retrieve_target_drugs"].run(
        _ctx("retrieve_target_drugs", board={"resolved_target": resolved})
    )
    context = failed.payload["variant_context"]
    assert context["variant_groups"] is None and "chembl down" in context["variant_error"]
    assert context["evidence_scope"] == "gene_level_only"


def test_comparison_uses_the_narrowest_evidence_type_filter():
    # CLDN18.2 plan: retrieve_evidence_by_type carries every type, while
    # retrieve_datasource_evidence is filtered to the three types named.
    wide = _typed_board()["evidence_by_type"]
    wide = {**wide, "evidence_type_filter": ["clinical", "literature", "rna_expression", "somatic_mutation"]}
    narrow = {**_typed_board()["evidence_by_type"], "evidence_type_filter": ["literature"]}
    narrow["pairs"] = [
        {**pair, "datatypes": [e for e in pair["datatypes"] if e["datatype_id"] == "literature"]}
        for pair in narrow["pairs"]
    ]
    result = ADAPTERS["compare_evidence_types"].run(
        _ctx("compare_evidence_types",
             board={"evidence_by_type": wide, "datasource_evidence": narrow},
             ranking=_TYPE_RANKING)
    )
    kras = result.payload["pairs"][0]
    assert [e["datatype_id"] for e in kras["evidence_types"]] == ["literature"]


def test_datasource_types_fall_back_to_the_checked_2609_mapping(monkeypatch):
    import query_opentargets as qot

    monkeypatch.setattr(qot, "_graphql", lambda query, variables: {"associationDatasources": []})
    types = qot.get_association_datasource_types()
    assert types["europepmc"] == "literature"
    assert types["cancer_biomarkers"] == "affected_pathway"
    assert "cancer_biomarkers" not in qot.SOMATIC_DATASOURCES


def test_disease_drugs_in_trials_still_under_way(monkeypatch):
    rows = [
        {**_drug_row("CHEMBL1", "ACTIVE", "PHASE_2"), "trials": [
            {"id": "NCT1", "status": "COMPLETED", "study_type": "INTERVENTIONAL"},
            {"id": "NCT2", "status": "RECRUITING", "study_type": "INTERVENTIONAL"},
        ]},
        {**_drug_row("CHEMBL2", "FINISHED", "APPROVAL"), "trials": [
            {"id": "NCT3", "status": "COMPLETED", "study_type": "INTERVENTIONAL"},
        ]},
        # A registry or expanded-access program is not a trial of the drug.
        {**_drug_row("CHEMBL3", "OBSERVED", "PHASE_2"), "trials": [
            {"id": "NCT4", "status": "RECRUITING", "study_type": "OBSERVATIONAL"},
        ]},
        {**_drug_row("CHEMBL4", "NO STATUS", "PHASE_1"), "trials": [
            {"id": "X1", "status": None, "study_type": None},
        ]},
    ]
    asked = {}

    def fake(efo_id, with_trials=False):
        asked["with_trials"] = with_trials
        return {"disease_id": PDAC["id"], "disease_name": PDAC["name"], "total_drug_count": 4,
                "fetched_drug_count": 4, "drugs": [dict(r) for r in rows]}

    monkeypatch.setattr(more, "get_disease_drug_records", fake)
    result = ADAPTERS["retrieve_disease_drugs"].run(
        _ctx("retrieve_disease_drugs", board=_disease_drug_board(with_drugs=False),
             filters={"trial_status": {"in": ["RECRUITING", "ACTIVE_NOT_RECRUITING"]}})
    )
    found = result.payload["by_disease"][PDAC["id"]]
    assert asked["with_trials"] is True
    assert found["drugs"] == [{**_drug_row("CHEMBL1", "ACTIVE", "PHASE_2"), "trials_in_status": 1}]
    assert found["trial_status_filter"] == {
        "statuses": ["ACTIVE_NOT_RECRUITING", "RECRUITING"], "kept": 1, "dropped": 3,
        "no_status": ["NO STATUS"],
    }
    assert any("comparator" in note for note in result.payload["limitations"])
    OUTPUT_MODELS["retrieve_disease_drugs"].model_validate(result.payload)


# ---------- stopped drugs by reason ----------

def test_stopped_drugs_are_listed_under_each_reason():
    from execution.trial_analysis_adapters import drugs_by_category

    records = [
        {"record_id": "n1", "status": "TERMINATED", "drug_names": ["A", "B"], "categories": ["safety"]},
        {"record_id": "n2", "status": "WITHDRAWN", "drug_names": ["A"], "categories": ["safety", "efficacy"]},
        {"record_id": "n3", "status": "TERMINATED", "drug_names": [], "categories": ["other"]},
    ]
    grouped = drugs_by_category(records)
    assert list(grouped) == ["safety", "efficacy", "other"]
    assert grouped["safety"][0] == {
        "drug_name": "A", "record_count": 2, "statuses": "TERMINATED, WITHDRAWN", "record_ids": ["n1", "n2"],
    }
    assert [d["drug_name"] for d in grouped["safety"]] == ["A", "B"]
    assert grouped["other"][0]["drug_name"] == "(no drug named)"


def test_phase2_pairs_are_also_laid_out_per_target():
    from execution.trial_analysis_adapters import kept_by_target

    records = [
        {"target_id": "T1", "drug_id": "D1", "drug_name": "A", "max_clinical_stage": "PHASE_2", "stage_rank": 2, "approval_state": "not_approved"},
        {"target_id": "T2", "drug_id": "D2", "drug_name": "B", "max_clinical_stage": "PHASE_3", "stage_rank": 3, "approval_state": "unknown"},
        {"target_id": "T1", "drug_id": "D3", "drug_name": "C", "max_clinical_stage": "PHASE_3", "stage_rank": 3, "approval_state": "unknown"},
    ]
    rows = kept_by_target(records, {"T1": "KRAS", "T2": "TP53"})
    assert [r["target_symbol"] for r in rows] == ["KRAS", "TP53"]
    assert rows[0]["drugs"] == [
        "C (PHASE_3, approval here: unknown)", "A (PHASE_2, approval here: not_approved)",
    ]


def test_highest_tissues_name_the_top_tissues_of_each_tissue_group():
    from execution.more_adapters import highest_tissues

    groups = {
        "gtex|bulk rna-seq|TPM|tissue": {
            "datasource_id": "gtex", "datatype_id": "bulk rna-seq", "unit": "TPM", "level": "tissue",
            "top": [{"tissue_name": f"t{i}", "median": 10 - i} for i in range(8)],
        },
        "tabula|scrna|CPM|cell_type": {
            "datasource_id": "tabula", "datatype_id": "scrna", "unit": "CPM", "level": "cell_type",
            "top": [{"tissue_name": "x", "median": 1}],
        },
    }
    summary = highest_tissues("PTPN11", groups)
    assert len(summary) == 1 and summary[0]["source"] == "gtex bulk rna-seq (TPM)"
    assert summary[0]["target_symbol"] == "PTPN11"
    assert summary[0]["tissues"] == ["t0 (10 TPM)", "t1 (9 TPM)", "t2 (8 TPM)", "t3 (7 TPM)", "t4 (6 TPM)"]


def test_baseline_expression_reads_every_row_by_offset(monkeypatch):
    import query_opentargets as ot

    total = 7
    calls = []

    def fake(query, variables):
        calls.append(variables["index"])
        start, size = variables["index"], variables["size"]
        rows = [
            {"datasourceId": "gtex", "datatypeId": "rna", "unit": "TPM", "median": i,
             "tissueBiosample": {"biosampleId": f"T{i}", "biosampleName": f"t{i}"}}
            for i in range(start, min(start + size, total))
        ]
        return {"target": {"id": "E1", "approvedSymbol": "X", "baselineExpression": {"count": total, "rows": rows}}}

    monkeypatch.setattr(ot, "_graphql", fake)
    monkeypatch.setattr(ot, "EXPRESSION_PAGE_SIZE", 3)
    found = ot.get_target_baseline_expression("E1")
    assert calls == [0, 3, 6]
    assert found["fetched_row_count"] == found["total_row_count"] == 7
    assert [r["tissue_id"] for r in found["rows"]] == [f"T{i}" for i in range(7)]
