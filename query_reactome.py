"""Reactome ContentService 查詢：由路徑取回該路徑的參與蛋白。

Open Targets 只給「標的 → 路徑」這一個方向，沒有「路徑 → 標的」。同路徑
藥物副作用這條證據鏈需要反方向，所以這一跳走 Reactome 自己的 REST API。

Reactome 回的是 UniProt accession，Open Targets 用的是 Ensembl gene id，
兩邊的對應由 query_opentargets.map_ids_to_targets() 負責，不在這裡做。
"""
from datetime import datetime, timezone
from typing import Any, Dict, List

from source_http import get_json

REACTOME_BASE_URL = "https://reactome.org/ContentService"

# 一條路徑的參與者數量差距極大（實測 R-HSA-114608「Platelet degranulation」
# 有 128 個 UniProt 參與者），而像「G alpha (q) signalling events」這種
# 高階路徑更多。展開多條路徑時筆數會相乘，所以兩層都設上限，且上限被觸發
# 時要在輸出裡說出來，不能悄悄截斷。
MAX_PARTICIPANTS_PER_PATHWAY = 200
MAX_PATHWAYS_PER_TARGET = 10


def get_pathway_participants(pathway_id: str) -> Dict[str, Any]:
    """一條 Reactome 路徑的蛋白參與者。

    referenceEntities 會混入 ChEBI 的小分子，這裡只留 UniProt 的蛋白。
    """
    url = f"{REACTOME_BASE_URL}/data/participants/{pathway_id}/referenceEntities"
    data = get_json(url)
    rows: List[Dict[str, Any]] = []
    other_databases: Dict[str, int] = {}
    for item in data or []:
        database = item.get("databaseName") or ""
        if database != "UniProt":
            other_databases[database] = other_databases.get(database, 0) + 1
            continue
        gene_names = item.get("geneName") or []
        rows.append(
            {
                "uniprot_id": item.get("identifier"),
                "gene_names": list(gene_names),
                "primary_gene_name": gene_names[0] if gene_names else None,
                "display_name": item.get("displayName"),
            }
        )

    seen: set = set()
    unique: List[Dict[str, Any]] = []
    for row in rows:
        key = row["uniprot_id"]
        if key and key not in seen:
            seen.add(key)
            unique.append(row)

    truncated = len(unique) > MAX_PARTICIPANTS_PER_PATHWAY
    kept = unique[:MAX_PARTICIPANTS_PER_PATHWAY]
    return {
        "source": "Reactome ContentService",
        "source_url": f"https://reactome.org/content/detail/{pathway_id}",
        "retrieved_at": datetime.now(timezone.utc).isoformat(),
        "pathway_id": pathway_id,
        "total_protein_count": len(unique),
        "returned_protein_count": len(kept),
        "truncated": truncated,
        "limit_applied": MAX_PARTICIPANTS_PER_PATHWAY if truncated else None,
        "non_protein_entries_skipped": other_databases,
        "proteins": kept,
    }


def get_pathways_participants(pathway_ids: List[str]) -> Dict[str, Any]:
    """多條路徑的蛋白參與者，依 UniProt accession 去重。

    每個蛋白記下它是從哪幾條路徑來的，之後要說明一筆風險證據的來路時，
    光有蛋白名稱不夠，必須能指回是哪條路徑把它帶進來的。
    """
    requested = list(dict.fromkeys(pathway_ids))
    pathways_truncated = len(requested) > MAX_PATHWAYS_PER_TARGET
    queried = requested[:MAX_PATHWAYS_PER_TARGET]

    proteins: Dict[str, Dict[str, Any]] = {}
    per_pathway: List[Dict[str, Any]] = []
    failed: List[Dict[str, str]] = []
    for pathway_id in queried:
        try:
            result = get_pathway_participants(pathway_id)
        except Exception as exc:  # noqa: BLE001 - 單條路徑失敗不該讓整批中斷
            # 查詢失敗與「這條路徑沒有參與者」是兩回事，分開記錄，讓上游
            # 能把它標成 NOT_RETRIEVABLE 而不是 NO_EVIDENCE。
            failed.append({"pathway_id": pathway_id, "error": repr(exc)})
            continue
        per_pathway.append(
            {
                "pathway_id": pathway_id,
                "total_protein_count": result["total_protein_count"],
                "returned_protein_count": result["returned_protein_count"],
                "truncated": result["truncated"],
            }
        )
        for protein in result["proteins"]:
            entry = proteins.setdefault(
                protein["uniprot_id"],
                {**protein, "from_pathway_ids": []},
            )
            entry["from_pathway_ids"].append(pathway_id)

    return {
        "source": "Reactome ContentService",
        "retrieved_at": datetime.now(timezone.utc).isoformat(),
        "requested_pathway_count": len(requested),
        "queried_pathway_count": len(queried),
        "pathways_truncated": pathways_truncated,
        "pathway_limit": MAX_PATHWAYS_PER_TARGET if pathways_truncated else None,
        "failed_pathways": failed,
        "per_pathway": per_pathway,
        "protein_count": len(proteins),
        "proteins": list(proteins.values()),
    }
