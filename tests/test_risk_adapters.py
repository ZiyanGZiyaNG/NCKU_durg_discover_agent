"""風險證據三個來源的 adapter：心肝腎表現、細胞內位置、同路徑藥物副作用。"""
from unittest.mock import patch

import pytest

from query_opentargets import (
    ORGAN_BIOSAMPLES,
    get_drug_adverse_events,
    get_target_pathways,
    get_target_subcellular_locations,
    map_ids_to_targets,
    organ_expression,
)
from query_reactome import get_pathway_participants, get_pathways_participants


def _expression(rows):
    return {"target_id": "ENSG1", "target_symbol": "SYM", "rows": rows}


def _row(tissue_id, datasource, unit, median, celltype=None):
    return {
        "datasource_id": datasource,
        "unit": unit,
        "tissue_id": tissue_id,
        "tissue_name": tissue_id,
        "celltype_name": celltype,
        "median": median,
        "min": None,
        "max": None,
    }


# --- 心肝腎表現 ---------------------------------------------------------


def test_organ_expression_keeps_datasources_apart():
    """單位不同的來源不可以被併成一組。"""
    result = organ_expression(
        _expression(
            [
                _row("UBERON_0002107", "gtex", "TPM", 13.6),
                _row("UBERON_0002107", "tabula_sapiens", "CPM", 9.6),
                _row("UBERON_0002107", "PRIDE", "PPB (iBAQ)", 10012),
            ]
        ),
        organs=["liver"],
    )
    liver = result["organs"][0]
    assert liver["measurement_count"] == 3
    assert [b["datasource_id"] for b in liver["by_datasource"]] == [
        "PRIDE",
        "gtex",
        "tabula_sapiens",
    ]
    assert {b["unit"] for b in liver["by_datasource"]} == {"TPM", "CPM", "PPB (iBAQ)"}


def test_organ_expression_matches_on_biosample_id_not_name():
    """adrenal gland 的名稱含有 renal，不可以被當成 kidney。"""
    rows = [_row("UBERON_0002369", "gtex", "TPM", 42.0)]
    rows[0]["tissue_name"] = "adrenal gland"
    result = organ_expression(_expression(rows), organs=["kidney"])
    assert result["organs"][0]["measurement_count"] == 0
    assert result["organs_without_data"] == ["kidney"]


def test_organ_expression_reports_empty_organ_rather_than_omitting_it():
    """查了沒有，與沒去查，是兩件事，輸出必須分得出來。"""
    result = organ_expression(_expression([_row("UBERON_0002107", "gtex", "TPM", 1.0)]))
    assert [o["organ"] for o in result["organs"]] == ["heart", "liver", "kidney"]
    assert result["organs_without_data"] == ["heart", "kidney"]


def test_organ_expression_rejects_unknown_organ():
    with pytest.raises(ValueError, match="Unknown organ"):
        organ_expression(_expression([]), organs=["spleen"])


def test_organ_biosamples_do_not_overlap():
    seen: set = set()
    for ids in ORGAN_BIOSAMPLES.values():
        assert not (seen & ids)
        seen |= ids


# --- 細胞內位置 ---------------------------------------------------------


@patch("query_opentargets._graphql")
def test_subcellular_locations_keep_sl_code_and_count_sources(graphql):
    graphql.return_value = {
        "target": {
            "id": "ENSG1",
            "approvedSymbol": "APP",
            "subcellularLocations": [
                {
                    "location": "Cell membrane ; Single-pass type I membrane protein",
                    "source": "uniprot",
                    "termSL": "SL-0039",
                    "labelSL": "Cellular component",
                    "targetModifier": None,
                },
                {
                    "location": "Nucleus",
                    "source": "HPA_main",
                    "termSL": None,
                    "labelSL": None,
                    "targetModifier": None,
                },
            ],
        }
    }
    result = get_target_subcellular_locations("ENSG1")
    assert result["location_count"] == 2
    assert result["sources"] == {"uniprot": 1, "HPA_main": 1}
    assert result["locations"][0]["term_sl"] == "SL-0039"
    assert result["limitations"]


# --- 路徑 ---------------------------------------------------------------


@patch("query_opentargets._graphql")
def test_target_pathways_deduplicate_and_drop_rows_without_id(graphql):
    graphql.return_value = {
        "target": {
            "id": "ENSG1",
            "approvedSymbol": "APP",
            "pathways": [
                {"pathway": "Platelet degranulation ", "pathwayId": "R-1", "topLevelTerm": "Hemostasis"},
                {"pathway": "Platelet degranulation", "pathwayId": "R-1", "topLevelTerm": "Hemostasis"},
                {"pathway": "No id", "pathwayId": None, "topLevelTerm": "X"},
            ],
        }
    }
    result = get_target_pathways("ENSG1")
    assert result["pathway_count"] == 1
    assert result["pathways"][0]["pathway"] == "Platelet degranulation"


# --- 同路徑藥物副作用 ---------------------------------------------------


@patch("query_reactome.get_json")
def test_pathway_participants_keep_only_uniprot(get_json):
    get_json.return_value = [
        {"databaseName": "UniProt", "identifier": "P1", "geneName": ["AAA"], "displayName": "UniProt:P1 AAA"},
        {"databaseName": "UniProt", "identifier": "P1", "geneName": ["AAA"], "displayName": "dup"},
        {"databaseName": "ChEBI", "identifier": "C1", "displayName": "ChEBI:C1"},
    ]
    result = get_pathway_participants("R-1")
    assert result["total_protein_count"] == 1
    assert result["proteins"][0]["primary_gene_name"] == "AAA"
    assert result["non_protein_entries_skipped"] == {"ChEBI": 1}


@patch("query_reactome.get_pathway_participants")
def test_pathways_participants_record_which_pathway_each_protein_came_from(single):
    single.side_effect = lambda pid: {
        "pathway_id": pid,
        "total_protein_count": 1,
        "returned_protein_count": 1,
        "truncated": False,
        "proteins": [{"uniprot_id": "P1", "gene_names": ["AAA"], "primary_gene_name": "AAA", "display_name": "d"}],
    }
    result = get_pathways_participants(["R-1", "R-2", "R-1"])
    assert result["requested_pathway_count"] == 2
    assert result["protein_count"] == 1
    assert result["proteins"][0]["from_pathway_ids"] == ["R-1", "R-2"]


@patch("query_reactome.get_pathway_participants")
def test_pathways_participants_separate_a_failed_pathway_from_an_empty_one(single):
    def fake(pid):
        if pid == "R-bad":
            raise RuntimeError("boom")
        return {
            "pathway_id": pid,
            "total_protein_count": 0,
            "returned_protein_count": 0,
            "truncated": False,
            "proteins": [],
        }

    single.side_effect = fake
    result = get_pathways_participants(["R-ok", "R-bad"])
    assert [p["pathway_id"] for p in result["per_pathway"]] == ["R-ok"]
    assert result["failed_pathways"][0]["pathway_id"] == "R-bad"


@patch("query_opentargets._graphql")
def test_adverse_events_carry_the_threshold_they_were_tested_against(graphql):
    graphql.return_value = {
        "drug": {
            "id": "CHEMBL1",
            "name": "TRASTUZUMAB",
            "adverseEvents": {
                "count": 2,
                "stats": {"criticalValue": 370.1},
                "rows": [
                    {"name": "cardiotoxicity", "count": 536, "logLR": 1239.0, "meddraCode": ""},
                    {"name": "ejection fraction decreased", "count": 1200, "logLR": 2997.4, "meddraCode": ""},
                ],
            },
        }
    }
    result = get_drug_adverse_events("CHEMBL1")
    assert result["total_event_count"] == 2
    assert result["critical_value"] == 370.1
    assert result["truncated"] is False
    assert result["events"][0]["meddra_code"] is None
    assert any("cutoff" in note for note in result["limitations"])


# --- id 對應 ------------------------------------------------------------


@patch("query_opentargets._graphql")
def test_map_ids_reports_unmapped_and_ambiguous_terms(graphql):
    graphql.return_value = {
        "mapIds": {
            "total": 3,
            "mappings": [
                {"term": "P1", "hits": [{"id": "ENSG1", "name": "AAA", "entity": "target"}]},
                {"term": "P2", "hits": []},
                {
                    "term": "P3",
                    "hits": [
                        {"id": "ENSG3", "name": "CCC", "entity": "target"},
                        {"id": "ENSG4", "name": "DDD", "entity": "target"},
                    ],
                },
            ],
        }
    }
    result = map_ids_to_targets(["P1", "P2", "P3", "P1"])
    assert result["requested_count"] == 3
    assert result["mapped"]["P1"]["target_symbol"] == "AAA"
    assert result["unmapped"] == ["P2"]
    assert len(result["ambiguous"]["P3"]) == 2


@patch("query_opentargets._graphql")
def test_map_ids_does_not_call_the_api_for_an_empty_list(graphql):
    assert map_ids_to_targets([])["requested_count"] == 0
    graphql.assert_not_called()
