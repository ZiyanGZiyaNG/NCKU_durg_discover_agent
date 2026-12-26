"""Open Targets GraphQL queries with timeouts and predictable errors."""

from __future__ import annotations

import json
import math
import os
import re
from functools import lru_cache
from typing import Any

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


# OpenTargets 26.12
OPEN_TARGETS_RELEASE = os.environ.get("OPEN_TARGETS_RELEASE", "2612")
ENDPOINT = (
    f"https://api.{OPEN_TARGETS_RELEASE}.platform.opentargets.org/graphql"
    if OPEN_TARGETS_RELEASE
    else "https://api.platform.opentargets.org/graphql"
)
DEFAULT_TIMEOUT_SECONDS = 30


def _indirect_weight(indirect: bool) -> float:
    """The 26.12 weight for a scope the old API took as a boolean.

    `enableIndirect` became `indirectWeight`, a 0-to-1 weight on evidence from
    descendant diseases, and its default flipped: the boolean defaulted to
    false (direct only), the weight defaults to 1.0 (indirect included). Every
    call therefore passes a value rather than relying on the default. Verified
    against the old API: false and 0.0 agree, true and 1.0 agree.
    """
    return 1.0 if indirect else 0.0

SEARCH_QUERY = """
query Search($queryString: String!, $entityNames: [String!]) {
  search(queryString: $queryString, entityNames: $entityNames) {
    hits { id name }
  }
}
"""

DISEASE_IDENTITY_QUERY = """
query DiseaseIdentity($efoId: String!) {
  disease(efoId: $efoId) { id name }
}
"""

TARGET_IDENTITY_QUERY = """
query TargetIdentity($ensemblId: String!) {
  target(ensemblId: $ensemblId) { id approvedSymbol approvedName }
}
"""

DISEASE_TARGET_ASSOCIATION_QUERY = """
query DiseaseAssociatedTargets(
  $efoId: String!, $pageSize: Int!, $indirectWeight: Float! = 1.0, $pageIndex: Int = 0, $orderBy: String = "score"
) {
  disease(efoId: $efoId) {
    id
    name
    associatedTargets(
      indirectWeight: $indirectWeight,
      sort: {key: $orderBy, direction: DESCENDING},
      page: {index: $pageIndex, size: $pageSize}
    ) {
      count
      rows {
        target { id approvedSymbol approvedName }
        score
        datasourceScores { id score }
        datatypeScores { id score }
      }
    }
  }
}
"""

DISEASE_TARGET_PAIR_QUERY = """
query DiseaseTargetPair($efoId: String!, $ensemblId: String!, $indirectWeight: Float! = 1.0) {
  disease(efoId: $efoId) {
    id
    name
    associatedTargets(Bs: [$ensemblId], indirectWeight: $indirectWeight, page: {index: 0, size: 1}) {
      count
      rows {
        target { id approvedSymbol approvedName }
        score
        datasourceScores { id score }
      }
    }
  }
}
"""


DISEASE_TARGETS_DATATYPE_QUERY = """
query DiseaseTargetsDatatype($efoId: String!, $targetIds: [String!]!, $pageSize: Int!, $indirectWeight: Float! = 1.0) {
  disease(efoId: $efoId) {
    id
    name
    associatedTargets(Bs: $targetIds, indirectWeight: $indirectWeight, page: {index: 0, size: $pageSize}) {
      count
      rows {
        target { id approvedSymbol approvedName }
        score
        datatypeScores { id score }
      }
    }
  }
}
"""


KNOWN_DRUGS_QUERY = """
query KnownDrugs($ensemblId: String!) {
  target(ensemblId: $ensemblId) {
    drugAndClinicalCandidates {
      count
      rows {
        drug {
          id name drugType maximumClinicalStage
          mechanismsOfAction { rows { actionType mechanismOfAction } }
        }
        maxClinicalStage
        diseases { disease { id name } }
      }
    }
  }
}
"""

TRACTABILITY_QUERY = """
query Tractability($ensemblId: String!) {
    target(ensemblId: $ensemblId) {
        id
        approvedSymbol
        tractability { label modality value}
    }
}
"""


TARGET_ASSOCIATED_DISEASES_QUERY = """
query TargetAssociatedDiseases($ensemblId: String!, $pageSize: Int!, $indirectWeight: Float!) {
    target(ensemblId: $ensemblId) {
        id
        approvedSymbol
        approvedName
        associatedDiseases(indirectWeight: $indirectWeight, page: {index: 0, size: $pageSize}) {
            count
            rows {
                disease { id name therapeuticAreas { id name } }
                score
                datasourceScores { id score }
            }
        }
    }
}
"""


DRUG_INDICATIONS_QUERY = """
query DrugIndications($chemblId: String!) {
  drug(chemblId: $chemblId) {
    id
    name
    parentMolecule { id name }
    indications {
      count
      rows { maxClinicalStage disease { id name } }
    }
    childMolecules {
      id
      name
      indications {
        count
        rows { maxClinicalStage disease { id name } }
      }
    }
  }
}
"""

DISEASE_ANCESTORS_QUERY = """
query DiseaseAncestors($efoId: String!) {
  disease(efoId: $efoId) { id name ancestors }
}
"""

DRUG_IDENTITY_QUERY = """
query DrugIdentity($chemblId: String!) {
  drug(chemblId: $chemblId) { id name }
}
"""

DRUG_TARGETS_QUERY = """
query DrugTargets($chemblId: String!) {
  drug(chemblId: $chemblId) {
    id
    name
    drugType
    mechanismsOfAction {
      rows {
        actionType
        mechanismOfAction
        targets { id approvedSymbol approvedName }
      }
    }
    parentMolecule {
      id
      mechanismsOfAction {
        rows {
          actionType
          mechanismOfAction
          targets { id approvedSymbol approvedName }
        }
      }
    }
  }
}
"""

TYPE_INTROSPECTION_QUERY = """
query TypeFields($typeName: String!) {
  __type(name: $typeName) {
    kind
    name
    fields {
      name
      args { name }
      type {
        kind name
        ofType { kind name ofType { kind name ofType { kind name } } }
      }
    }
  }
}
"""


class OpenTargetsError(RuntimeError):
    """Raised when Open Targets cannot return a usable response."""


class EntityNotFoundError(OpenTargetsError):
    """Raised when no Open Targets entity matches the query."""


def _session() -> requests.Session:
    retry = Retry(
        total=2,
        backoff_factor=0.5,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset({"POST"}),
    )
    session = requests.Session()
    session.mount("https://", HTTPAdapter(max_retries=retry))
    return session


def _graphql(query: str, variables: dict[str, Any]) -> dict[str, Any]:
    try:
        response = _session().post(
            ENDPOINT,
            json={"query": query, "variables": variables},
            headers={"Content-Type": "application/json"},
            timeout=DEFAULT_TIMEOUT_SECONDS,
        )
        try:
            payload = response.json()
        except ValueError:
            payload = None
        if isinstance(payload, dict) and payload.get("errors"):
            message = "; ".join(
                error.get("message", "GraphQL error")
                for error in payload["errors"]
            )
            raise OpenTargetsError(
                f"Open Targets GraphQL error (HTTP {response.status_code}): {message}"
            )
        response.raise_for_status()
        if not isinstance(payload, dict):
            raise OpenTargetsError(
                "Open Targets returned a non-JSON response "
                f"(HTTP {response.status_code}): {response.text[:500]}"
            )
    except OpenTargetsError:
        raise
    except requests.HTTPError as exc:
        detail = exc.response.text[:1000] if exc.response is not None else ""
        raise OpenTargetsError(
            f"Open Targets request failed: {exc}; response: {detail}"
        ) from exc
    except (requests.RequestException, ValueError) as exc:
        raise OpenTargetsError(f"Open Targets request failed: {exc}") from exc
    return payload.get("data") or {}


def _named_type(type_ref: dict[str, Any] | None) -> tuple[str | None, str | None]:
    """Unwrap GraphQL NON_NULL/LIST wrappers and return the named kind/type."""
    current = type_ref or {}
    while current.get("ofType"):
        current = current["ofType"]
    return current.get("kind"), current.get("name")


@lru_cache(maxsize=64)
def _introspect_type(type_name: str) -> dict[str, Any]:
    return _graphql(TYPE_INTROSPECTION_QUERY, {"typeName": type_name}).get("__type") or {}


def _selection_for_type(
    type_name: str,
    *,
    depth: int = 2,
    visited: frozenset[str] = frozenset(),
) -> list[str]:
    """Build a schema-aware selection of all fields that require no arguments.

    Scalar/enum fields are retained at every level. Nested objects are expanded
    to a bounded depth so current API fields are collected without hard-coding a
    release-specific evidence schema or following recursive entity links forever.
    """
    if type_name in visited:
        return []
    type_info = _introspect_type(type_name)
    selections: list[str] = []
    for field in type_info.get("fields") or []:
        if field.get("args"):
            continue
        kind, child_name = _named_type(field.get("type"))
        name = field.get("name")
        if not name or not child_name:
            continue
        if kind in {"SCALAR", "ENUM"}:
            selections.append(name)
        elif kind == "OBJECT" and depth > 0:
            children = _selection_for_type(
                child_name,
                depth=depth - 1,
                visited=visited | {type_name},
            )
            if children:
                selections.append(f"{name} {{ {' '.join(children)} }}")
        # Interfaces and unions require type-specific fragments. They are listed
        # in evidence_fields as unavailable rather than guessed here.
    return selections


def _flatten_selection_names(selections: list[str]) -> list[str]:
    return [selection.split(" ", 1)[0] for selection in selections]


def get_datasource_evidence_records(
    efo_id: str,
    ensembl_id: str,
    datasource_id: str,
    *,
    max_records: int = 500,
) -> dict[str, Any]:
    """Return raw underlying evidence for one datasource and pair.

    The evidence field selection is generated from the live Open Targets
    GraphQL schema. This preserves release-specific fields, including new
    clinical report attributes, instead of asking an LLM to reconstruct them.
    """
    if max_records < 1:
        raise ValueError("max_records must be at least 1")
    nested_selections = _selection_for_type("Evidence", depth=2)
    scalar_selections = _selection_for_type("Evidence", depth=0)
    if not scalar_selections:
        raise OpenTargetsError("Open Targets Evidence schema has no queryable fields.")

    def query_rows(selections: list[str]) -> dict[str, Any]:
        query = f"""
    query DatasourceEvidence(
      $efoId: String!,
      $ensemblId: String!,
      $datasourceIds: [String!]!,
      $size: Int!
    ) {{
      disease(efoId: $efoId) {{
        evidences(
          ensemblIds: [$ensemblId],
          datasourceIds: $datasourceIds,
          size: $size
        ) {{
          count
          rows {{ {' '.join(selections)} }}
        }}
      }}
    }}
    """
        return _graphql(
            query,
            {
                "efoId": efo_id,
                "ensemblId": ensembl_id,
                "datasourceIds": [datasource_id],
                "size": max_records,
            },
        )

    warnings: list[str] = []
    selections = nested_selections or scalar_selections
    try:
        data = query_rows(selections)
    except OpenTargetsError as nested_error:
        if selections == scalar_selections:
            raise
        warnings.append(
            "The API rejected the expanded nested evidence selection; Agent 1 "
            "retried with every top-level scalar/enum field. Original error: "
            f"{nested_error}"
        )
        selections = scalar_selections
        data = query_rows(selections)
    evidences = ((data.get("disease") or {}).get("evidences") or {})
    records = evidences.get("rows") or []
    total = int(evidences.get("count") or 0)
    fetched_bytes = len(
        json.dumps(records, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    )
    estimated = None
    if records:
        estimated = round(fetched_bytes / len(records) * total)
    return {
        "datasource_id": datasource_id,
        "total_evidence_count": total,
        "fetched_evidence_count": len(records),
        "truncated": len(records) < total,
        "estimated_complete_size_bytes": estimated,
        "evidence_fields": _flatten_selection_names(selections),
        "collection_warnings": warnings,
        "records": records,
    }


def _search(name: str, entity: str) -> dict[str, str] | None:
    data = _graphql(SEARCH_QUERY, {"queryString": name, "entityNames": [entity]})
    hits = (data.get("search") or {}).get("hits") or []
    return hits[0] if hits else None


class EntityResolutionError(OpenTargetsError):
    """Raised when a free-text entity query cannot be selected uniquely."""

    def __init__(self, query: str, entity: str, candidates: list[dict[str, str]]):
        self.query = query
        self.entity = entity
        self.candidates = candidates
        choices = ", ".join(f"{item['id']} ({item['name']})" for item in candidates)
        super().__init__(
            f"Ambiguous {entity} query {query!r}. Supply --{entity}-id. "
            f"Candidates: {choices or 'none'}"
        )


def _normalized_entity_name(value: str) -> str:
    value = value.casefold().replace("’", "'").replace("'s", "")
    return "".join(character for character in value if character.isalnum())


# Exact synonyms of search hits, one query per entity type. Diseases keep only
# ontology exact synonyms (not broad or related ones); targets keep symbol and
# name synonyms; drugs keep synonyms and trade names.
CANDIDATE_SYNONYM_QUERIES = {
    "disease": """
query DiseaseSynonyms($ids: [String!]!) {
  diseases(efoIds: $ids) { id synonyms { relation terms } }
}
""",
    "target": """
query TargetSynonyms($ids: [String!]!) {
  targets(ensemblIds: $ids) { id approvedName symbolSynonyms { label } nameSynonyms { label } }
}
""",
    "drug": """
query DrugSynonyms($ids: [String!]!) {
  drugs(chemblIds: $ids) { id synonyms { label } tradeNames { label } }
}
""",
}


def candidate_synonyms(entity: str, ids: list[str]) -> dict[str, list[str]]:
    """Exact synonyms of the given Open Targets records, by ID."""
    if not ids:
        return {}
    data = _graphql(CANDIDATE_SYNONYM_QUERIES[entity], {"ids": ids})
    records = data.get({"disease": "diseases", "target": "targets", "drug": "drugs"}[entity]) or []
    found: dict[str, list[str]] = {}
    for record in records:
        if entity == "disease":
            terms = [
                term
                for group in record.get("synonyms") or []
                if group.get("relation") == "hasExactSynonym"
                for term in group.get("terms") or []
            ]
        elif entity == "target":
            terms = [record.get("approvedName") or ""] + [
                item["label"]
                for key in ("symbolSynonyms", "nameSynonyms")
                for item in record.get(key) or []
            ]
        else:
            terms = [
                item["label"] for key in ("synonyms", "tradeNames") for item in record.get(key) or []
            ]
        found[record["id"]] = list(dict.fromkeys(term for term in terms if term))
    return found


def broad_synonym_carriers(hits: list[dict], name: str) -> list[dict]:
    """The diseases among search hits that list `name` as a broad synonym:
    narrower diseases the name is commonly used for. Exocrine pancreatic
    carcinoma lists "pancreatic cancer" this way, while "pancreatic cancer"
    is not its name or an exact synonym."""
    ids = [hit["id"] for hit in hits if hit.get("id")]
    if not ids:
        return []
    data = _graphql(CANDIDATE_SYNONYM_QUERIES["disease"], {"ids": ids})
    key = _normalized_entity_name(name)
    broad = {
        record["id"]
        for record in data.get("diseases") or []
        if key in {
            _normalized_entity_name(term)
            for group in record.get("synonyms") or []
            if group.get("relation") == "hasBroadSynonym"
            for term in group.get("terms") or []
        }
    }
    return [{"id": hit["id"], "name": hit["name"]} for hit in hits if hit.get("id") in broad]


def search_entity_candidates(name: str, entity: str, limit: int = 5) -> list[dict]:
    """Search hits for a name, best first: {"id", "name"}, plus "synonyms" (the
    hits' exact synonyms) when no hit carries the name itself."""
    if entity not in {"disease", "target", "drug"}:
        raise ValueError("entity must be 'disease', 'target' or 'drug'")
    data = _graphql(SEARCH_QUERY, {"queryString": name, "entityNames": [entity]})
    hits = (data.get("search") or {}).get("hits") or []
    found = [{"id": hit["id"], "name": hit["name"]} for hit in hits[:limit]]
    key = _normalized_entity_name(name)
    if found and not any(_normalized_entity_name(hit["name"]) == key for hit in found):
        synonyms = candidate_synonyms(entity, [hit["id"] for hit in found])
        for hit in found:
            hit["synonyms"] = synonyms.get(hit["id"], [])
    return found


def exact_name_matches(candidates: list[dict], name: str) -> list[dict]:
    """Hits whose name is the searched name; if none, hits that list it as an
    exact synonym. One rule for every disease, target and drug: a name is
    taken only when exactly one hit matches (the caller checks), so a near
    hit or a shared synonym is never guessed."""
    key = _normalized_entity_name(name)
    by_name = [hit for hit in candidates if _normalized_entity_name(hit["name"]) == key]
    if by_name:
        return by_name
    return [
        hit
        for hit in candidates
        if key in {_normalized_entity_name(term) for term in hit.get("synonyms") or []}
    ]


def resolve_entity(
    name: str, entity: str, entity_id: str | None = None
) -> dict[str, str]:
    """Resolve a disease or target before any LLM planning occurs."""
    if entity not in {"disease", "target", "drug"}:
        raise ValueError("entity must be 'disease', 'target' or 'drug'")
    if entity_id:
        if entity == "disease":
            record = (_graphql(DISEASE_IDENTITY_QUERY, {"efoId": entity_id}).get("disease"))
            if not record:
                raise EntityNotFoundError(f"Disease ID not found: {entity_id}")
            return {"id": record["id"], "name": record["name"], "symbol": ""}
        if entity == "drug":
            record = _graphql(DRUG_IDENTITY_QUERY, {"chemblId": entity_id}).get("drug")
            if not record:
                raise EntityNotFoundError(f"Drug ID not found: {entity_id}")
            return {"id": record["id"], "name": record.get("name") or "", "symbol": ""}
        record = (_graphql(TARGET_IDENTITY_QUERY, {"ensemblId": entity_id}).get("target"))
        if not record:
            raise EntityNotFoundError(f"Target ID not found: {entity_id}")
        return {
            "id": record["id"],
            "name": record.get("approvedName") or record.get("approvedSymbol") or "",
            "symbol": record.get("approvedSymbol") or "",
        }
    candidates = search_entity_candidates(name, entity)
    exact = exact_name_matches(candidates, name)
    brief = [{"id": hit["id"], "name": hit["name"]} for hit in candidates]
    if len(exact) != 1:
        if not candidates:
            raise EntityNotFoundError(f"{entity.title()} not found: {name}")
        raise EntityResolutionError(name, entity, brief)
    hit = {"id": exact[0]["id"], "name": exact[0]["name"]}
    return {**hit, "symbol": hit["name"] if entity == "target" else ""}


def mention_variants(mention: str) -> list[str]:
    """Search strings for one mention: the whole text, then the names inside
    brackets, then the text outside them (Open Targets search is English)."""
    inside = [
        part.strip()
        for group in re.findall(r"[（(]([^）)]*)[）)]", mention)
        for part in re.split(r"[,，;；/]", group)
    ]
    outside = re.sub(r"[（(][^）)]*[）)]", " ", mention).strip()
    ordered = [mention.strip(), *inside, outside]
    return list(dict.fromkeys(item for item in ordered if item))


def resolve_mention(
    name: str,
    entity: str,
    entity_id: str | None = None,
    resolver=None,
) -> dict[str, str]:
    """Resolve a mention, trying its variants until one matches uniquely.

    An explicit ID is used as given. Ambiguous or missing matches are never
    guessed: candidates from every variant are reported instead.
    """
    if resolver is None:
        resolver = resolve_entity
    if entity_id:
        return resolver(name, entity, entity_id)
    candidates: list[dict[str, str]] = []
    tried: list[str] = []
    for variant in mention_variants(name):
        tried.append(variant)
        try:
            return resolver(variant, entity, None)
        except EntityResolutionError as exc:
            candidates.extend(exc.candidates)
        except EntityNotFoundError:
            continue
    if candidates:
        unique = list({item["id"]: item for item in candidates}.values())
        raise EntityResolutionError(name, entity, unique)
    raise EntityNotFoundError(
        f"{entity.title()} not found: {name} (tried: {', '.join(tried)})"
    )


def get_efo_id(disease_name: str) -> str | None:
    hit = _search(disease_name, "disease")
    return hit["id"] if hit else None


def get_ensembl_id(gene_symbol: str) -> str | None:
    hit = _search(gene_symbol, "target")
    return hit["id"] if hit else None


def get_disease_associated_targets(
    efo_id: str, page_size: int = 10
) -> list[dict[str, Any]]:
    data = _graphql(
        DISEASE_TARGET_ASSOCIATION_QUERY,
        {"efoId": efo_id, "pageSize": page_size},
    )
    disease = data.get("disease")
    if not disease:
        return []
    return (disease.get("associatedTargets") or {}).get("rows") or []


# Open Targets' defaults differ by direction (checked on 26.09): a disease's
# target list is indirect (evidence on its subtypes is propagated up), a
# target's disease list is direct. The scope is passed and reported explicitly.
SCOPE_NOTES = {
    "indirect": "Scores are indirect: evidence filed on the disease's subtypes counts toward "
    "it. Suitable for lists; rankings and comparisons use direct scores.",
    "direct": "Scores are direct: only evidence filed on the disease itself counts.",
}


def _scope(indirect: bool) -> str:
    return "indirect" if indirect else "direct"


# With score floors, targets are also read page by page in each floor's score
# order until the first one below it, up to MAX_FLOOR_TARGETS in all.
MAX_FLOOR_TARGETS = 500
FLOOR_PAGE_SIZE = 100
# The overall association score; any other floor key is an Open Targets
# datatype id (genetic_association, somatic_mutation, ...).
OVERALL_SCORE = "score"


def _by_score(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        rows,
        key=lambda row: (
            -(row.get("score") or 0.0),
            (row.get("target") or {}).get("id") or "",
        ),
    )


def _passes_floor(score: float, floor: dict[str, float]) -> bool:
    return all(
        (op == "gt" and score > value) or (op == "gte" and score >= value)
        for op, value in floor.items()
    )


def _row_score(row: dict[str, Any], score_id: str) -> float:
    if score_id == OVERALL_SCORE:
        return row.get("score") or 0.0
    return next(
        (item.get("score") or 0.0 for item in row.get("datatypeScores") or []
         if item.get("id") == score_id),
        0.0,
    )


def discover_disease_targets(
    disease_name: str,
    top_n: int = 10,
    disease_id: str | None = None,
    indirect: bool = True,
    score_floor: dict[str, dict[str, float]] | None = None,
) -> dict[str, Any]:
    """Resolve a disease and return its top targets by Open Targets score.

    score_floor maps a score ("score" for the overall association score, or a
    datatype id such as genetic_association) to a lower bound ({"gt": 0.6} or
    {"gte": 0.5}). The top_n targets are returned, and also every target whose
    score passes the bound for any of them, read in that score's order, at most
    MAX_FLOOR_TARGETS in all, so a later threshold filter sees every row it can
    keep. Targets are listed by overall score.
    """
    if not 1 <= top_n <= 100:
        raise ValueError("top_n must be between 1 and 100")
    for bound in (score_floor or {}).values():
        if not bound or set(bound) - {"gt", "gte"}:
            raise ValueError("score_floor bounds take gt or gte")
    disease_hit = (
        resolve_entity(disease_name, "disease", disease_id)
        if disease_id
        else _search(disease_name, "disease")
    )
    if not disease_hit:
        raise OpenTargetsError(f"Disease not found: {disease_name}")

    def page(index: int, size: int, order: str) -> tuple[dict[str, Any], dict[str, Any]]:
        data = _graphql(
            DISEASE_TARGET_ASSOCIATION_QUERY,
            {"efoId": disease_hit["id"], "pageSize": size,
             "indirectWeight": _indirect_weight(indirect),
             "pageIndex": index, "orderBy": order},
        )
        disease = data.get("disease")
        if not disease:
            raise OpenTargetsError(f"Disease record unavailable: {disease_hit['id']}")
        return disease, disease.get("associatedTargets") or {}

    disease, association = page(0, top_n, OVERALL_SCORE)
    rows = _by_score(association.get("rows") or [])[:top_n]
    floor_complete = None
    if score_floor:
        floor_complete = True
        seen = {(row.get("target") or {}).get("id") for row in rows}
        for score_id, bound in score_floor.items():
            index, done = 0, False
            while not done:
                _, block = page(index, FLOOR_PAGE_SIZE, score_id)
                fetched = block.get("rows") or []
                for row in fetched:
                    if not _passes_floor(_row_score(row, score_id), bound):
                        done = True
                        break
                    target_id = (row.get("target") or {}).get("id")
                    if target_id in seen:
                        continue
                    if len(rows) >= MAX_FLOOR_TARGETS:
                        floor_complete, done = False, True
                        break
                    seen.add(target_id)
                    rows.append(row)
                done = done or len(fetched) < FLOOR_PAGE_SIZE
                index += 1
        rows = _by_score(rows)
    targets = []
    for rank, row in enumerate(rows, start=1):
        target = row.get("target") or {}
        targets.append(
            {
                "rank": rank,
                "target_id": target.get("id") or "",
                "target_symbol": target.get("approvedSymbol") or "",
                "target_name": target.get("approvedName") or "",
                "overall_association_score": row.get("score") or 0.0,
                "datasource_scores": [
                    {"datasource_id": item["id"], "score": item["score"]}
                    for item in (row.get("datasourceScores") or [])
                ],
            }
        )
    total = int(association.get("count") or len(targets))
    if not score_floor:
        selection = f"Only the top {top_n} targets were selected for v1 discovery."
    else:
        floors = " or ".join(
            f"{'overall score' if score_id == OVERALL_SCORE else score_id + ' score'} "
            + " and ".join(f"{'>' if op == 'gt' else '>='} {value:g}" for op, value in bound.items())
            for score_id, bound in score_floor.items()
        )
        selection = (
            f"The top {top_n} targets and every target with {floors} were selected"
            + ("." if floor_complete else f"; the fetch stopped at {MAX_FLOOR_TARGETS} targets.")
        )
    found = {
        "disease_query": disease_name,
        "disease_id": disease["id"],
        "disease_name": disease["name"],
        "requested_target_count": top_n,
        "returned_target_count": len(targets),
        "total_associated_target_count": total,
        "association_scope": _scope(indirect),
        "targets": targets,
        "limitations": [
            SCOPE_NOTES[_scope(indirect)],
            selection,
            "No underlying evidence records were downloaded in discovery mode.",
            "The project has not yet defined its own target-selection score or threshold.",
        ],
    }
    if score_floor:
        found["score_floor"] = {score_id: dict(bound) for score_id, bound in score_floor.items()}
        found["score_floor_complete"] = floor_complete
    return found


def get_disease_target_evidence_by_ids(
    disease_id: str,
    target_id: str,
    disease_query: str = "",
    target_query: str = "",
    page_size: int = 100,
    max_evidence_records: int = 500,
) -> dict[str, Any]:
    """Query one already-resolved exact pair; performs no name search."""

    disease_name = disease_query or disease_id
    target_name = target_query or target_id
    disease_hit = {"id": disease_id, "name": disease_name}
    target_hit = {"id": target_id, "name": target_name}

    data = _graphql(
        DISEASE_TARGET_PAIR_QUERY,
        {"efoId": disease_hit["id"], "ensemblId": target_hit["id"]},
    )
    disease = data.get("disease")
    if not disease:
        raise OpenTargetsError(f"Disease record unavailable: {disease_hit['id']}")
    rows = (disease.get("associatedTargets") or {}).get("rows") or []

    match = next(
        (row for row in rows if (row.get("target") or {}).get("id") == target_hit["id"]),
        None,
    )
    target = (match or {}).get("target") or {}
    limitations = [
        "The verified disease ID and target ID were queried as an exact pair.",
        "Datasource scores are Open Targets association scores, not clinical confidence scores.",
    ]
    if not match:
        limitations.append("Open Targets returned no association row for the exact pair.")

    datasource_scores = [
        {"datasource_id": item["id"], "score": item["score"]}
        for item in ((match or {}).get("datasourceScores") or [])
    ]
    datasource_evidence = []
    clinical_score = next(
        (
            item["score"]
            for item in datasource_scores
            if item["datasource_id"] == "clinical_precedence"
        ),
        None,
    )
    if clinical_score is not None:
        clinical = get_datasource_evidence_records(
            disease["id"],
            target_hit["id"],
            "clinical_precedence",
            max_records=max_evidence_records,
        )
        clinical["aggregated_score"] = clinical_score
        datasource_evidence.append(clinical)
        if clinical["truncated"]:
            limitations.append(
                "Clinical precedence evidence was truncated at "
                f"{max_evidence_records} records; the output includes an estimated "
                "complete JSON size."
            )

    return {
        "disease_query": disease_name,
        "target_query": target_name,
        "disease_id": disease["id"],
        "disease_name": disease["name"],
        "target_id": target_hit["id"],
        "target_symbol": target.get("approvedSymbol") or target_name.upper(),
        "target_name": target.get("approvedName") or target_hit["name"],
        "overall_association_score": match.get("score") if match else None,
        "datasource_scores": datasource_scores,
        "datasource_evidence": datasource_evidence,
        "rank_within_fetched_targets": None,
        "fetched_target_count": len(rows),
        "limitations": limitations,
    }


def get_disease_target_evidence(
    disease_name: str,
    target_name: str,
    page_size: int = 100,
    max_evidence_records: int = 500,
) -> dict[str, Any]:
    """Resolve IDs by name, then query that exact pair."""

    disease_hit = _search(disease_name, "disease")
    if not disease_hit:
        raise OpenTargetsError(f"Disease not found: {disease_name}")
    target_hit = _search(target_name, "target")
    if not target_hit:
        raise OpenTargetsError(f"Target not found: {target_name}")
    return get_disease_target_evidence_by_ids(
        disease_hit["id"],
        target_hit["id"],
        disease_query=disease_name,
        target_query=target_name,
        page_size=page_size,
        max_evidence_records=max_evidence_records,
    )


def get_target_drug_evidence_by_ids(ensembl_id: str, efo_id: str) -> dict[str, Any]:
    data = _graphql(KNOWN_DRUGS_QUERY, {"ensemblId": ensembl_id})
    candidates = (data.get("target") or {}).get("drugAndClinicalCandidates") or {}
    rows = candidates.get("rows") or []

    def format_row(row: dict[str, Any], matched: bool) -> dict[str, Any]:
        drug = row["drug"]
        return {
            "drug_id": drug["id"],
            "drug_name": drug["name"],
            "drug_type": drug.get("drugType"),
            "max_clinical_stage": row.get("maxClinicalStage"),
            # The drug's highest stage in any indication, not just this row's.
            "drug_max_clinical_stage": drug.get("maximumClinicalStage"),
            "mechanisms_of_action": [
                item["mechanismOfAction"]
                for item in (drug.get("mechanismsOfAction") or {}).get("rows", [])
            ],
            "disease_indications": list(
                dict.fromkeys(
                    d["disease"]["name"]
                    for d in row.get("diseases", [])
                    if d.get("disease")
                )
            ),
            # The same diseases by ID, so a join can tell this disease and its
            # subtypes from a broader term.
            "disease_names_by_id": {
                d["disease"]["id"]: d["disease"].get("name")
                for d in row.get("diseases", [])
                if d.get("disease") and d["disease"].get("id")
            },
            "exact_disease_match": matched,
        }

    drugs = []
    for row in rows:
        disease_ids = {
            d["disease"]["id"] for d in row.get("diseases", []) if d.get("disease")
        }
        drugs.append(format_row(row, efo_id in disease_ids))
    return {
        "ensembl_id": ensembl_id,
        "efo_id": efo_id,
        "total_drug_count": int(candidates.get("count") or len(rows)),
        "fetched_drug_count": len(rows),
        "drugs": drugs,
    }


def get_known_drugs_associated_with_target(
    ensembl_id: str, efo_id: str
) -> list[dict[str, Any]]:
    drugs = get_target_drug_evidence_by_ids(ensembl_id, efo_id)["drugs"]
    exact = [d for d in drugs if d["exact_disease_match"]]
    return exact or drugs


def get_target_tractability_by_id(ensembl_id: str) -> dict[str, Any]:
    data = _graphql(TRACTABILITY_QUERY, {"ensemblId": ensembl_id})
    target = data.get("target")
    if not target:
        raise OpenTargetsError(f"Target record unavailable: {ensembl_id}")
    assessments = [
        {"modality": item["modality"], "label": item["label"], "value": item["value"]}
        for item in (target.get("tractability") or [])
    ]
    return {
        "target_id": target["id"],
        "target_symbol": target.get("approvedSymbol") or "",
        "assessment_count": len(assessments),
        "assessments": assessments,
        "limitations": [
            "Tractability is an in silico druggability assessment, "
            "not evidence of efficacy or of an existing drug."
        ]
    }



def get_target_associated_diseases(
    ensembl_id: str, top_n: int = 10, indirect: bool = False
) -> dict[str, Any]:
    """Return the top diseases associated with one target, by Open Targets score."""
    if not 1 <= top_n <= 100:
        raise ValueError("top_n must be between 1 and 100")
    data = _graphql(
        TARGET_ASSOCIATED_DISEASES_QUERY,
        {"ensemblId": ensembl_id, "pageSize": top_n,
         "indirectWeight": _indirect_weight(indirect)},
    )
    target = data.get("target")
    if not target:
        raise OpenTargetsError(f"Target record unavailable: {ensembl_id}")
    association = target.get("associatedDiseases") or {}
    rows = sorted(
        association.get("rows") or [],
        key=lambda row: (
            -(row.get("score") or 0.0),
            (row.get("disease") or {}).get("id") or "",
        ),
    )[:top_n]
    diseases = []
    for rank, row in enumerate(rows, start=1):
        disease = row.get("disease") or {}
        diseases.append(
            {
                "rank": rank,
                "disease_id": disease.get("id") or "",
                "disease_name": disease.get("name") or "",
                "target_id": target["id"],
                "target_symbol": target.get("approvedSymbol") or "",
                "target_name": target.get("approvedName") or "",
                "overall_association_score": row.get("score"),
                "datasource_scores": [
                    {"datasource_id": item["id"], "score": item["score"]}
                    for item in (row.get("datasourceScores") or [])
                ],
                "therapeutic_areas": [
                    {"id": area.get("id") or "", "name": area.get("name") or ""}
                    for area in (disease.get("therapeuticAreas") or [])
                ],
            }
        )
    return {
        "target_id": target["id"],
        "target_symbol": target.get("approvedSymbol") or "",
        "requested_disease_count": top_n,
        "returned_disease_count": len(diseases),
        "total_associated_disease_count": int(association.get("count") or len(diseases)),
        "association_scope": _scope(indirect),
        "diseases": diseases,
    }


TARGET_DISEASE_POSITION_QUERY = """
query TargetDiseasePosition($ensemblId: String!, $efoId: String!, $indirectWeight: Float!, $index: Int!, $size: Int!) {
    target(ensemblId: $ensemblId) {
        id
        approvedSymbol
        named: associatedDiseases(Bs: [$efoId], indirectWeight: $indirectWeight, page: {index: 0, size: 1}) {
            rows { disease { id name } score datasourceScores { id score } }
        }
        associatedDiseases(indirectWeight: $indirectWeight, page: {index: $index, size: $size}) {
            count
            rows { disease { id } score }
        }
    }
}
"""

# Pages read to place one disease among all of a target's diseases.
POSITION_PAGE_SIZE = 500
MAX_POSITION_ROWS = 5000


def get_target_disease_position(
    ensembl_id: str, efo_id: str, indirect: bool = False
) -> dict[str, Any]:
    """One disease's own association with a target and its rank among all the
    target's associated diseases, in the same scope (direct or indirect).

    The rank is 1 plus the number of diseases with a higher score; diseases
    are read in score order until the first one at or below this disease's
    score, up to MAX_POSITION_ROWS. A disease with no association row has no
    score and no rank.
    """
    position: dict[str, Any] = {
        "target_id": ensembl_id,
        "disease_id": efo_id,
        "association_scope": _scope(indirect),
        "associated": False,
        "overall_association_score": None,
        "datasource_scores": [],
        "rank_among_all": None,
        "total_associated_disease_count": None,
        "rank_complete": True,
    }
    above = 0
    for index in range(MAX_POSITION_ROWS // POSITION_PAGE_SIZE):
        data = _graphql(
            TARGET_DISEASE_POSITION_QUERY,
            {"ensemblId": ensembl_id, "efoId": efo_id,
             "indirectWeight": _indirect_weight(indirect),
             "index": index, "size": POSITION_PAGE_SIZE},
        )
        target = data.get("target")
        if not target:
            raise OpenTargetsError(f"Target record unavailable: {ensembl_id}")
        association = target.get("associatedDiseases") or {}
        position["total_associated_disease_count"] = int(association.get("count") or 0)
        if index == 0:
            named = ((target.get("named") or {}).get("rows") or [])
            row = next((r for r in named if (r.get("disease") or {}).get("id") == efo_id), None)
            if row is None or row.get("score") is None:
                return position
            position.update(
                associated=True,
                disease_name=(row.get("disease") or {}).get("name") or "",
                overall_association_score=row["score"],
                datasource_scores=[
                    {"datasource_id": item["id"], "score": item["score"]}
                    for item in (row.get("datasourceScores") or [])
                ],
            )
        score = position["overall_association_score"]
        rows = association.get("rows") or []
        higher = [r for r in rows if (r.get("score") or 0.0) > score]
        above += len(higher)
        if len(higher) < len(rows) or not rows:
            position["rank_among_all"] = above + 1
            return position
    position["rank_among_all"] = above + 1
    position["rank_complete"] = False
    return position


# Datasources per datatype in Open Targets 26.09 (from association
# datasource scores; associationDatasources is empty in this release).
GERMLINE_DATASOURCES = (
    "gwas_credible_sets", "gene_burden", "eva", "genomics_england", "gene2phenotype",
    "uniprot_literature", "uniprot_variants", "orphanet", "clingen",
)
# cancer_biomarkers scores under affected_pathway in 26.09 (evidence rows,
# checked 2026-11-25), so it is not a somatic-mutation source.
SOMATIC_DATASOURCES = ("cancer_gene_census", "intogen", "eva_somatic")

# Datasource -> evidence datatype in 26.09. associationDatasources returns an
# empty list in this release, so the mapping is read from evidence rows: for
# each datasource seen in the association scores of 13 targets, one evidence
# row with that datasourceId gave its datatypeId (2026-11-25). Every
# datasource had exactly one datatype.
ASSOCIATION_DATASOURCE_TYPES_2609: dict[str, str] = {
    "cancer_biomarkers": "affected_pathway",
    "cancer_gene_census": "somatic_mutation",
    "clingen": "genetic_literature",
    "clinical_precedence": "clinical",
    "crispr": "affected_pathway",
    "crispr_screen": "affected_pathway",
    "europepmc": "literature",
    "eva": "genetic_association",
    "eva_somatic": "somatic_mutation",
    "expression_atlas": "rna_expression",
    "gene2phenotype": "genetic_literature",
    "gene_burden": "genetic_association",
    "genomics_england": "genetic_literature",
    "gwas_credible_sets": "genetic_association",
    "impc": "animal_model",
    "intogen": "somatic_mutation",
    "orphanet": "genetic_association",
    "reactome": "affected_pathway",
    "uniprot_literature": "genetic_literature",
    "uniprot_variants": "genetic_association",
}

# Default datasource weights in the association score (harmonic sum of
# weight x datasource score, p = 2). Every datasource not listed weighs 1.
# Source: platform-api conf/application.conf (ot.clickhouse.harmonic.datasources,
# dataRelease 26.09) and the platform docs' weight table. Checked 2026-11-25:
# with these weights the harmonic sum reproduces the API score exactly for 110
# associations of BRAF, KRAS, TP53 and EGFR that carry impc or
# cancer_biomarkers. Weighting only europepmc and expression_atlas was off by
# up to 0.29.
ASSOCIATION_DATASOURCE_WEIGHTS: dict[str, float] = {
    "europepmc": 0.2,
    "expression_atlas": 0.2,
    "impc": 0.2,
    "cancer_biomarkers": 0.5,
    "ot_crispr_validation": 0.5,
    "ot_crispr": 0.5,
    "encore": 0.5,
}


def datasource_weight(datasource_id: str) -> float:
    return ASSOCIATION_DATASOURCE_WEIGHTS.get(datasource_id, 1.0)


_HARMONIC_NORMALISER = math.pi ** 2 / 6  # sum of 1 / i^2, p = 2


def harmonic_contributions(datasource_scores: list[dict]) -> dict[str, float]:
    """Each datasource's term in the association score.

    The score is sum_i (weight x score)_i / i^2 over the terms in descending
    order, divided by pi^2 / 6. The terms add up to the score, so a group of
    datasources (one evidence type) contributes the sum of its terms. Ranking
    datasources by their term is the same as ranking by weight x score.
    """
    terms = sorted(
        (
            (item["datasource_id"], (item.get("score") or 0.0) * datasource_weight(item["datasource_id"]))
            for item in datasource_scores
            if item.get("score") is not None
        ),
        key=lambda pair: pair[1],
        reverse=True,
    )
    return {
        datasource_id: term / position ** 2 / _HARMONIC_NORMALISER
        for position, (datasource_id, term) in enumerate(terms, start=1)
    }

EVIDENCE_DIRECTION_QUERY = """
query EvidenceDirection($efoId: String!, $ensemblIds: [String!]!, $datasourceIds: [String!]) {
  disease(efoId: $efoId) {
    evidences(ensemblIds: $ensemblIds, datasourceIds: $datasourceIds,
              page: {index: 0, size: 3000}) {
      count
      rows { target { id } datasourceId directionOnTarget directionOnTrait }
    }
  }
}
"""


def get_evidence_directions(efo_id: str, ensembl_ids: list[str]) -> dict[str, Any]:
    """Direction of effect per target: counts of (origin, on target, on trait).

    Origins are germline (genetic_association sources) and somatic
    (somatic_mutation sources); directions are Open Targets' directionOnTarget
    (LoF, GoF) and directionOnTrait (risk, protect), None when unrecorded.
    """
    by_target: dict[str, dict[str, Any]] = {tid: {"germline": {}, "somatic": {}} for tid in ensembl_ids}
    fetched = total = 0
    for origin, sources in (("germline", GERMLINE_DATASOURCES), ("somatic", SOMATIC_DATASOURCES)):
        data = _graphql(
            EVIDENCE_DIRECTION_QUERY,
            {"efoId": efo_id, "ensemblIds": ensembl_ids, "datasourceIds": list(sources)},
        )
        block = (data.get("disease") or {}).get("evidences") or {}
        rows = block.get("rows") or []
        total += int(block.get("count") or len(rows))
        fetched += len(rows)
        for row in rows:
            key = f"{row.get('directionOnTarget') or 'unrecorded'}/{row.get('directionOnTrait') or 'unrecorded'}"
            counts = by_target.setdefault(row["target"]["id"], {"germline": {}, "somatic": {}})[origin]
            counts[key] = counts.get(key, 0) + 1
    return {"disease_id": efo_id, "by_target": by_target, "fetched_rows": fetched, "total_rows": total}


def get_disease_targets_datatype_scores(
    efo_id: str, target_ids: list[str]
) -> dict[str, Any]:
    """Datatype-level association scores of the given targets for one disease."""
    if not target_ids:
        raise ValueError("target_ids must not be empty")
    data = _graphql(
        DISEASE_TARGETS_DATATYPE_QUERY,
        {"efoId": efo_id, "targetIds": target_ids, "pageSize": len(target_ids)},
    )
    disease = data.get("disease")
    if not disease:
        raise OpenTargetsError(f"Disease record unavailable: {efo_id}")
    association = disease.get("associatedTargets") or {}
    by_target: dict[str, dict[str, Any]] = {}
    for row in association.get("rows") or []:
        target = row.get("target") or {}
        by_target[target.get("id") or ""] = {
            "target_id": target.get("id") or "",
            "target_symbol": target.get("approvedSymbol") or "",
            "overall_association_score": row.get("score"),
            "datatype_scores": [
                {"datatype_id": item["id"], "score": item["score"]}
                for item in (row.get("datatypeScores") or [])
            ],
        }
    return {
        "disease_id": disease["id"],
        "disease_name": disease.get("name") or "",
        "requested_target_count": len(target_ids),
        "returned_target_count": len(by_target),
        "by_target": by_target,
    }


ASSOCIATION_DATASOURCES_QUERY = """
query AssociationDatasources {
  associationDatasources { datasource datatype }
}
"""


def get_association_datasource_types() -> dict[str, str]:
    """Datasource id -> evidence datatype id.

    From Open Targets metadata when it lists any; 26.09 returns an empty list,
    and then the checked 26.09 mapping is used. Without it every datasource was
    "unknown", and evidence types had no datasources to weigh.
    """
    data = _graphql(ASSOCIATION_DATASOURCES_QUERY, {})
    listed = {
        item["datasource"]: item["datatype"]
        for item in (data.get("associationDatasources") or [])
    }
    return listed or dict(ASSOCIATION_DATASOURCE_TYPES_2609)




def stage_order(stage: str | None) -> int:
    """Order clinical stages: APPROVAL > PREAPPROVAL > PHASE_3 > PHASE_2_3 > PHASE_2 > PHASE_1_2 ..."""
    text = str(stage or "").upper()
    if text.startswith("APPROV"):
        return 100
    if text.startswith("PREAPPROV"):
        return 90
    numbers = [int(n) for n in re.findall(r"\d+", text)]
    if not numbers:
        return 0
    return max(numbers) * 10 + (1 if len(numbers) == 1 else 0)


def get_drug_indications_by_id(chembl_id: str) -> dict[str, Any]:
    """A drug's indications, with those of its salt forms (child molecules).

    ChEMBL can record an approval on a salt rather than the parent: gemcitabine's
    pancreatic approval sits on GEMCITABINE HYDROCHLORIDE. One row is kept per
    disease, at its highest stage; via_molecule names the child it came from.
    """
    data = _graphql(DRUG_INDICATIONS_QUERY, {"chemblId": chembl_id})
    drug = data.get("drug")
    if not drug:
        raise OpenTargetsError(f"Drug record unavailable: {chembl_id}")
    asked = {"id": drug["id"], "name": drug.get("name") or ""}
    # A salt asked for directly holds only its own records, so afatinib dimaleate
    # would read "studied, not approved" while afatinib reads approved. One active
    # moiety gets one answer: read the parent, whose child list includes the salt.
    parent = drug.get("parentMolecule") or {}
    if parent.get("id") and parent["id"] != drug["id"]:
        drug = (_graphql(DRUG_INDICATIONS_QUERY, {"chemblId": parent["id"]})).get("drug")
        if not drug:
            raise OpenTargetsError(f"Drug record unavailable: {parent['id']}")
    molecules = [(None, drug)] + [
        ({"id": child["id"], "name": child.get("name") or ""}, child)
        for child in drug.get("childMolecules") or []
    ]
    best: dict[str, dict[str, Any]] = {}
    total = fetched = 0
    for via, molecule in molecules:
        block = molecule.get("indications") or {}
        rows = block.get("rows") or []
        total += int(block.get("count") or len(rows))
        fetched += len(rows)
        for row in rows:
            if not row.get("disease"):
                continue
            candidate = {
                "disease_id": row["disease"]["id"],
                "disease_name": row["disease"]["name"],
                "max_clinical_stage": row.get("maxClinicalStage"),
            }
            if via is not None:
                candidate["via_molecule"] = via
            current = best.get(candidate["disease_id"])
            if current is None or stage_order(candidate["max_clinical_stage"]) > stage_order(
                current["max_clinical_stage"]
            ):
                best[candidate["disease_id"]] = candidate
    result = {
        "drug_id": asked["id"],
        "drug_name": asked["name"],
        "child_molecules": [via for via, _ in molecules if via is not None],
        "total_indication_count": total,
        "fetched_indication_count": fetched,
        "indications": list(best.values()),
        "limitations": [
            "Stages are Open Targets database records, "
            "not an official approval conclusion.",
            "Salt forms (child molecules) are merged into the parent drug; a "
            "row's via_molecule names the salt its stage came from. A salt "
            "asked for directly reads its parent's records (parent_molecule).",
            "ChEMBL records approvals per molecule, not per product: a "
            "formulation-specific approval (nab-paclitaxel, liposomal "
            "irinotecan) can appear on the plain molecule.",
        ],
    }
    if drug["id"] != asked["id"]:
        result["parent_molecule"] = {"id": drug["id"], "name": drug.get("name") or ""}
    return result


def get_disease_ancestors(efo_id: str) -> dict[str, Any]:
    data = _graphql(DISEASE_ANCESTORS_QUERY, {"efoId": efo_id})
    disease = data.get("disease")
    if not disease:
        raise OpenTargetsError(f"Disease record unavailable: {efo_id}")
    return {
        "disease_id": disease["id"],
        "disease_name": disease.get("name") or "",
        "ancestor_ids": list(disease.get("ancestors") or []),
    }


def get_drug_targets_by_id(chembl_id: str) -> dict[str, Any]:
    data = _graphql(DRUG_TARGETS_QUERY, {"chemblId": chembl_id})
    drug = data.get("drug")
    if not drug:
        raise OpenTargetsError(f"Drug record unavailable: {chembl_id}")
    rows = (drug.get("mechanismsOfAction") or {}).get("rows") or []
    # A salt or hydrate often has no mechanism record of its own; its parent
    # molecule (the active ingredient) holds it.
    parent = drug.get("parentMolecule") or {}
    from_parent = None
    if not rows and parent.get("id"):
        rows = (parent.get("mechanismsOfAction") or {}).get("rows") or []
        from_parent = parent["id"] if rows else None
    mechanisms = []
    targets: dict[str, dict[str, str]] = {}
    for row in rows:
        row_targets = row.get("targets") or []
        mechanisms.append(
            {
                "action_type": row.get("actionType") or "",
                "mechanism_of_action": row.get("mechanismOfAction") or "",
                "target_ids": [target["id"] for target in row_targets],
            }
        )
        for target in row_targets:
            targets[target["id"]] = {
                "target_id": target["id"],
                "target_symbol": target.get("approvedSymbol") or "",
                "target_name": target.get("approvedName") or "",
            }
    record = {
        "drug_id": drug["id"],
        "drug_name": drug.get("name") or "",
        "drug_type": drug.get("drugType"),
        "mechanism_count": len(rows),
        "mechanisms": mechanisms,
        "targets": list(targets.values()),
        "limitations": [
            "Targets come from curated mechanism-of-action records; "
            "no record does not mean the drug has no target."
        ],
    }
    if from_parent:
        record["mechanisms_from"] = from_parent
        record["limitations"].append(
            f"The drug has no mechanism record of its own; these are its parent "
            f"molecule's ({from_parent})."
        )
    return record


DISEASE_SYNONYMS_QUERY = """
query DiseaseSynonyms($efoId: String!) {
  disease(efoId: $efoId) { id synonyms { relation terms } }
}
"""


def get_disease_exact_synonyms(efo_id: str) -> list[str]:
    """The disease's exact synonyms: other names for the same disease, not
    broader or related ones."""
    data = _graphql(DISEASE_SYNONYMS_QUERY, {"efoId": efo_id})
    disease = data.get("disease")
    if not disease:
        raise OpenTargetsError(f"Disease record unavailable: {efo_id}")
    terms: list[str] = []
    for group in disease.get("synonyms") or []:
        if group.get("relation") == "hasExactSynonym":
            terms.extend(t for t in group.get("terms") or [] if t)
    return terms


DISEASE_LINEAGE_QUERY = """
query DiseaseLineage($efoId: String!) {
  disease(efoId: $efoId) { id name ancestors descendants }
}
"""

DISEASE_DRUGS_QUERY = """
query DiseaseDrugs($efoId: String!) {
  disease(efoId: $efoId) {
    id
    name
    drugAndClinicalCandidates {
      count
      rows { maxClinicalStage drug { id name drugType } }
    }
  }
}
"""


def get_disease_lineage(efo_id: str) -> dict[str, Any]:
    data = _graphql(DISEASE_LINEAGE_QUERY, {"efoId": efo_id})
    disease = data.get("disease")
    if not disease:
        raise OpenTargetsError(f"Disease record unavailable: {efo_id}")
    return {
        "disease_id": disease["id"],
        "disease_name": disease.get("name") or "",
        "ancestor_ids": list(disease.get("ancestors") or []),
        "descendant_ids": list(disease.get("descendants") or []),
    }


DISEASE_DRUG_TRIALS_QUERY = """
query DiseaseDrugTrials($efoId: String!) {
  disease(efoId: $efoId) {
    id
    name
    drugAndClinicalCandidates {
      count
      rows {
        maxClinicalStage
        drug { id name drugType }
        clinicalReports { id trialOverallStatus trialStudyType }
      }
    }
  }
}
"""


def get_disease_drug_records(efo_id: str, with_trials: bool = False) -> dict[str, Any]:
    """Drug records Open Targets holds for exactly this disease id. With
    with_trials, each drug also lists its clinical reports for this disease
    (trials: id, status, study_type)."""
    query = DISEASE_DRUG_TRIALS_QUERY if with_trials else DISEASE_DRUGS_QUERY
    data = _graphql(query, {"efoId": efo_id})
    disease = data.get("disease")
    if not disease:
        raise OpenTargetsError(f"Disease record unavailable: {efo_id}")
    block = disease.get("drugAndClinicalCandidates") or {}
    rows = block.get("rows") or []
    return {
        "disease_id": disease["id"],
        "disease_name": disease.get("name") or "",
        "total_drug_count": int(block.get("count") or len(rows)),
        "fetched_drug_count": len(rows),
        "drugs": [
            {
                "drug_id": row["drug"]["id"],
                "drug_name": row["drug"].get("name") or "",
                "drug_type": row["drug"].get("drugType"),
                "max_clinical_stage": row.get("maxClinicalStage"),
                **(
                    {
                        "trials": [
                            {
                                "id": report.get("id"),
                                "status": report.get("trialOverallStatus"),
                                "study_type": report.get("trialStudyType"),
                            }
                            for report in row.get("clinicalReports") or []
                        ]
                    }
                    if with_trials
                    else {}
                ),
            }
            for row in rows
            if row.get("drug")
        ],
    }


TARGET_CLASS_QUERY = """
query TargetClasses($ensemblIds: [String!]!) {
  targets(ensemblIds: $ensemblIds) {
    id
    approvedSymbol
    targetClass { id label level }
  }
}
"""


def get_target_classes(ensembl_ids: list[str]) -> dict[str, dict[str, Any]]:
    """Protein-class annotations for several targets, 50 per request."""
    ids = list(dict.fromkeys(ensembl_ids))
    found: dict[str, dict[str, Any]] = {}
    for start in range(0, len(ids), 50):
        data = _graphql(TARGET_CLASS_QUERY, {"ensemblIds": ids[start : start + 50]})
        for target in data.get("targets") or []:
            found[target["id"]] = {
                "target_id": target["id"],
                "target_symbol": target.get("approvedSymbol") or "",
                "classes": [
                    {
                        "id": item.get("id"),
                        "label": item.get("label") or "",
                        "level": item.get("level") or "",
                    }
                    for item in (target.get("targetClass") or [])
                ],
            }
    return found


TARGET_SAFETY_QUERY = """
query TargetSafety($ensemblId: String!) {
  target(ensemblId: $ensemblId) {
    id
    approvedSymbol
    safetyLiabilities {
      event eventId datasource literature url
      effects { direction dosing }
      biosamples { tissueId tissueLabel cellId cellLabel cellFormat }
    }
  }
}
"""

TARGET_CLINICAL_REPORTS_QUERY = """
query TargetClinicalReports($ensemblId: String!) {
  target(ensemblId: $ensemblId) {
    id
    approvedSymbol
    drugAndClinicalCandidates {
      count
      rows {
        drug { id name drugWarnings { warningType toxicityClass country year description } }
        clinicalReports {
          id type source provider url title year clinicalStage
          trialPhase trialOverallStatus trialWhyStopped trialStopReasonCategories
          diseases { diseaseFromSource disease { id name } }
        }
      }
    }
  }
}
"""

TARGET_BASELINE_EXPRESSION_QUERY = """
query TargetBaselineExpression($ensemblId: String!, $size: Int!, $index: Int!) {
  target(ensemblId: $ensemblId) {
    id
    approvedSymbol
    baselineExpression(page: {index: $index, size: $size}) {
      count
      rows {
        datasourceId datatypeId unit median min max q1 q3
        specificityScore distributionScore
        tissueBiosampleFromSource
        tissueBiosample { biosampleId biosampleName }
        celltypeBiosample { biosampleId biosampleName }
      }
    }
  }
}
"""


TARGET_SUBCELLULAR_QUERY = """
query TargetSubcellularLocations($ensemblId: String!) {
  target(ensemblId: $ensemblId) {
    id
    approvedSymbol
    subcellularLocations { location source termSL labelSL targetModifier }
  }
}
"""

TARGET_PATHWAYS_QUERY = """
query TargetPathways($ensemblId: String!) {
  target(ensemblId: $ensemblId) {
    id
    approvedSymbol
    pathways { pathway pathwayId topLevelTerm }
  }
}
"""

DRUG_ADVERSE_EVENTS_QUERY = """
query DrugAdverseEvents($chemblId: String!, $index: Int!, $size: Int!) {
  drug(chemblId: $chemblId) {
    id
    name
    adverseEvents(page: {index: $index, size: $size}) {
      count
      stats { criticalValue }
      rows { name count logLR meddraCode }
    }
  }
}
"""

MAP_IDS_QUERY = """
query MapIds($terms: [String!]!, $entityNames: [String!]) {
  mapIds(queryTerms: $terms, entityNames: $entityNames) {
    total
    mappings { term hits { id name entity } }
  }
}
"""


def _target_record(data: dict[str, Any], ensembl_id: str) -> dict[str, Any]:
    target = data.get("target")
    if not target:
        raise OpenTargetsError(f"Target record unavailable: {ensembl_id}")
    return target


def get_target_safety_liabilities(ensembl_id: str) -> dict[str, Any]:
    target = _target_record(
        _graphql(TARGET_SAFETY_QUERY, {"ensemblId": ensembl_id}), ensembl_id
    )
    events = [
        {
            "event": item.get("event"),
            "event_id": item.get("eventId"),
            "datasource": item.get("datasource") or "",
            "literature": item.get("literature"),
            "url": item.get("url"),
            "effects": [
                {"direction": effect.get("direction") or "", "dosing": effect.get("dosing")}
                for effect in (item.get("effects") or [])
            ],
            "biosamples": [
                {
                    "tissue_id": sample.get("tissueId"),
                    "tissue_label": sample.get("tissueLabel"),
                    "cell_label": sample.get("cellLabel"),
                    "cell_format": sample.get("cellFormat"),
                }
                for sample in (item.get("biosamples") or [])
            ],
        }
        for item in (target.get("safetyLiabilities") or [])
    ]
    return {
        "target_id": target["id"],
        "target_symbol": target.get("approvedSymbol") or "",
        "event_count": len(events),
        "events": events,
    }


def get_target_clinical_reports(ensembl_id: str) -> dict[str, Any]:
    """Clinical reports linked to the target's drugs, one entry per report id."""
    target = _target_record(
        _graphql(TARGET_CLINICAL_REPORTS_QUERY, {"ensemblId": ensembl_id}), ensembl_id
    )
    block = target.get("drugAndClinicalCandidates") or {}
    rows = block.get("rows") or []
    reports: dict[str, dict[str, Any]] = {}
    drugs_seen: dict[str, str] = {}
    withdrawals: dict[str, dict[str, Any]] = {}
    for row in rows:
        drug = row.get("drug") or {}
        if drug.get("id"):
            drugs_seen.setdefault(drug["id"], drug.get("name") or "")
            found = market_withdrawals(drug)
            if found:
                withdrawals.setdefault(drug["id"], found)
        for report in row.get("clinicalReports") or []:
            entry = reports.setdefault(
                report["id"],
                {
                    "report_id": report["id"],
                    "report_type": report.get("type"),
                    "source": report.get("source"),
                    "provider": report.get("provider"),
                    "url": report.get("url"),
                    "title": report.get("title"),
                    "year": report.get("year"),
                    "phase": report.get("trialPhase"),
                    "clinical_stage": report.get("clinicalStage"),
                    "overall_status": report.get("trialOverallStatus"),
                    "why_stopped": report.get("trialWhyStopped"),
                    "stop_reason_categories": list(report.get("trialStopReasonCategories") or []),
                    "diseases": list(
                        dict.fromkeys(
                            name
                            for item in (report.get("diseases") or [])
                            for name in [
                                (item.get("disease") or {}).get("name")
                                or item.get("diseaseFromSource")
                            ]
                            if name
                        )
                    ),
                    "drugs": [],
                },
            )
            if drug.get("id") and all(d["drug_id"] != drug["id"] for d in entry["drugs"]):
                entry["drugs"].append({"drug_id": drug["id"], "drug_name": drug.get("name") or ""})
    return {
        "target_id": target["id"],
        "target_symbol": target.get("approvedSymbol") or "",
        "total_drug_row_count": int(block.get("count") or len(rows)),
        "fetched_drug_row_count": len(rows),
        "reports": list(reports.values()),
        "drug_ids_checked_for_withdrawal": list(drugs_seen),
        "market_withdrawals": list(withdrawals.values()),
    }


def market_withdrawals(drug: dict[str, Any]) -> dict[str, Any] | None:
    """A drug's withdrawals from the market, from its Open Targets drug
    warnings (ChEMBL's withdrawn records), or None when it has none. The same
    warning is often filed once per source; each distinct country, year,
    toxicity class and reason is kept once."""
    rows = [
        w for w in drug.get("drugWarnings") or []
        if str(w.get("warningType") or "").strip().lower() == "withdrawn"
    ]
    if not rows:
        return None

    def distinct(field: str) -> list:
        return list(dict.fromkeys(w.get(field) for w in rows if w.get(field) not in (None, "")))

    return {
        "drug_id": drug.get("id"),
        "drug_name": drug.get("name") or "",
        "countries": distinct("country"),
        "years": sorted(distinct("year")),
        "toxicity_classes": distinct("toxicityClass"),
        "reasons": distinct("description"),
    }


# Baseline expression rows are read 3000 at a time (the API's largest page),
# up to MAX_EXPRESSION_ROWS per target. The field's page index is a row
# offset, not a page number (checked 2026-12-11: index 1, size 1000 overlaps
# index 0 by 999 rows), so each call starts where the last one ended.
EXPRESSION_PAGE_SIZE = 3000
MAX_EXPRESSION_ROWS = 30000


def get_target_baseline_expression(ensembl_id: str) -> dict[str, Any]:
    """Every baseline expression row of a target, up to MAX_EXPRESSION_ROWS."""
    rows: list[dict] = []
    total = 0
    target: dict[str, Any] = {}
    while len(rows) < MAX_EXPRESSION_ROWS:
        target = _target_record(
            _graphql(
                TARGET_BASELINE_EXPRESSION_QUERY,
                {"ensemblId": ensembl_id, "size": EXPRESSION_PAGE_SIZE, "index": len(rows)},
            ),
            ensembl_id,
        )
        block = target.get("baselineExpression") or {}
        page = block.get("rows") or []
        total = int(block.get("count") or 0)
        rows.extend(page)
        if not page or len(rows) >= total:
            break
    block = {"count": total or len(rows)}
    formatted = []
    for row in rows:
        tissue = row.get("tissueBiosample") or {}
        cell = row.get("celltypeBiosample") or {}
        formatted.append(
            {
                "datasource_id": row.get("datasourceId") or "",
                "datatype_id": row.get("datatypeId") or "",
                "unit": row.get("unit") or "",
                "tissue_id": tissue.get("biosampleId"),
                "tissue_name": tissue.get("biosampleName") or row.get("tissueBiosampleFromSource"),
                "celltype_name": cell.get("biosampleName"),
                "median": row.get("median"),
                "min": row.get("min"),
                "max": row.get("max"),
                "q1": row.get("q1"),
                "q3": row.get("q3"),
                "specificity_score": row.get("specificityScore"),
                "distribution_score": row.get("distributionScore"),
            }
        )
    return {
        "target_id": target["id"],
        "target_symbol": target.get("approvedSymbol") or "",
        "total_row_count": int(block.get("count") or len(rows)),
        "fetched_row_count": len(rows),
        "rows": formatted,
    }


# The biosamples Open Targets actually files heart, liver and kidney
# expression under, read off the live data for ERBB2, APP, KRAS and BRCA1
# rather than assumed. Matching on the biosample id, not its name: "adrenal
# gland" contains "renal" and matched a name filter, and a renamed biosample
# would silently change what a rule sees.
ORGAN_BIOSAMPLES: dict[str, set[str]] = {
    "heart": {
        "UBERON_0000948",  # heart
        "UBERON_0002078",  # right cardiac atrium
        "UBERON_0002080",  # heart right ventricle
        "UBERON_0002081",  # cardiac atrium
        "UBERON_0002082",  # cardiac ventricle
        "UBERON_0006566",  # left ventricle myocardium
        "UBERON_0006631",  # right atrium auricular region
    },
    "liver": {
        "UBERON_0002107",  # liver
        "UBERON_0001114",  # right lobe of liver
    },
    "kidney": {
        "UBERON_0002113",  # kidney
        "UBERON_0001225",  # cortex of kidney
        "UBERON_0001293",  # outer medulla of kidney
    },
}


def organ_expression(
    expression: dict[str, Any],
    organs: list[str] | None = None,
) -> dict[str, Any]:
    """A target's heart, liver and kidney expression, grouped so that figures
    from different datasources are never put side by side.

    Takes the result of get_target_baseline_expression. The four datasources
    report in units that do not convert into one another (GTEx in TPM,
    Tabula Sapiens in CPM, PRIDE in PPB), so the rows are grouped by organ and
    then by datasource, and each group carries its own unit. Nothing here
    reduces an organ to a single number: picking one datasource to speak for
    an organ is a judgement, and that belongs to the reader.
    """
    wanted = list(organs or ORGAN_BIOSAMPLES)
    unknown = [organ for organ in wanted if organ not in ORGAN_BIOSAMPLES]
    if unknown:
        raise ValueError(f"Unknown organ(s): {', '.join(unknown)}")

    groups: dict[str, dict[str, dict[str, Any]]] = {organ: {} for organ in wanted}
    for row in expression.get("rows") or []:
        tissue_id = row.get("tissue_id")
        if not tissue_id:
            continue
        for organ in wanted:
            if tissue_id not in ORGAN_BIOSAMPLES[organ]:
                continue
            datasource = row.get("datasource_id") or ""
            bucket = groups[organ].setdefault(
                datasource,
                {"datasource_id": datasource, "unit": row.get("unit") or "", "measurements": []},
            )
            bucket["measurements"].append(
                {
                    "tissue_id": tissue_id,
                    "tissue_name": row.get("tissue_name"),
                    "celltype_name": row.get("celltype_name"),
                    "median": row.get("median"),
                    "min": row.get("min"),
                    "max": row.get("max"),
                }
            )

    organ_rows = {
        organ: {
            "organ": organ,
            "biosample_ids": sorted(ORGAN_BIOSAMPLES[organ]),
            "measurement_count": sum(len(b["measurements"]) for b in by_source.values()),
            "by_datasource": sorted(by_source.values(), key=lambda b: b["datasource_id"]),
        }
        for organ, by_source in groups.items()
    }
    return {
        "target_id": expression.get("target_id"),
        "target_symbol": expression.get("target_symbol"),
        "scanned_row_count": len(expression.get("rows") or []),
        "organs": [organ_rows[organ] for organ in wanted],
        "organs_without_data": [
            organ for organ in wanted if organ_rows[organ]["measurement_count"] == 0
        ],
        "limitations": [
            "Figures from different datasources use different units and are not "
            "comparable; they are reported per datasource and never merged.",
            "Baseline expression is measured in healthy tissue and says nothing "
            "about expression in the diseased state.",
        ],
    }


def get_target_subcellular_locations(ensembl_id: str) -> dict[str, Any]:
    """Where in the cell a target sits, as UniProt and HPA report it.

    `location` is free text that differs between sources for the same place,
    so each entry keeps its UniProt `term_sl` code (SL-xxxx) as well. Rules
    should key on the code; the text is for the reader.
    """
    target = _target_record(
        _graphql(TARGET_SUBCELLULAR_QUERY, {"ensemblId": ensembl_id}), ensembl_id
    )
    locations = [
        {
            "location": item.get("location") or "",
            "source": item.get("source") or "",
            "term_sl": item.get("termSL"),
            "label_sl": item.get("labelSL"),
            "target_modifier": item.get("targetModifier"),
        }
        for item in (target.get("subcellularLocations") or [])
    ]
    sources: dict[str, int] = {}
    for item in locations:
        sources[item["source"]] = sources.get(item["source"], 0) + 1
    return {
        "target_id": target["id"],
        "target_symbol": target.get("approvedSymbol") or "",
        "location_count": len(locations),
        "sources": sources,
        "locations": locations,
        "limitations": [
            "A target is often reported in several locations at once; the list "
            "is not a ranking and no entry is the target's single location.",
            "Sources disagree on wording and on the locations themselves; "
            "entries are kept as reported, not reconciled.",
        ],
    }


def get_target_pathways(ensembl_id: str) -> dict[str, Any]:
    """The Reactome pathways a target takes part in.

    This is the first hop of the same-pathway evidence chain. The reverse
    direction, pathway back to its targets, is not in Open Targets and is
    read from Reactome itself; see query_reactome.
    """
    target = _target_record(
        _graphql(TARGET_PATHWAYS_QUERY, {"ensemblId": ensembl_id}), ensembl_id
    )
    pathways = [
        {
            "pathway_id": item.get("pathwayId"),
            "pathway": (item.get("pathway") or "").strip(),
            "top_level_term": item.get("topLevelTerm"),
        }
        for item in (target.get("pathways") or [])
        if item.get("pathwayId")
    ]
    seen: set[str] = set()
    unique = []
    for item in pathways:
        if item["pathway_id"] not in seen:
            seen.add(item["pathway_id"])
            unique.append(item)
    return {
        "target_id": target["id"],
        "target_symbol": target.get("approvedSymbol") or "",
        "pathway_count": len(unique),
        "pathways": unique,
    }


ADVERSE_EVENT_PAGE_SIZE = 50
MAX_ADVERSE_EVENT_ROWS = 500


def get_drug_adverse_events(chembl_id: str) -> dict[str, Any]:
    """A drug's FAERS adverse events as Open Targets reports them.

    `log_lr` is the likelihood ratio behind the event being flagged for this
    drug, and `critical_value` is the threshold the whole set was tested
    against; an event is reported because it cleared that threshold. Neither
    is a rate, a risk, or a count of patients harmed.
    """
    rows: list[dict] = []
    total = 0
    critical_value = None
    drug: dict[str, Any] = {}
    while len(rows) < MAX_ADVERSE_EVENT_ROWS:
        data = _graphql(
            DRUG_ADVERSE_EVENTS_QUERY,
            {
                "chemblId": chembl_id,
                "index": len(rows) // ADVERSE_EVENT_PAGE_SIZE,
                "size": ADVERSE_EVENT_PAGE_SIZE,
            },
        )
        drug = data.get("drug") or {}
        if not drug:
            raise OpenTargetsError(f"Drug record unavailable: {chembl_id}")
        block = drug.get("adverseEvents") or {}
        page = block.get("rows") or []
        total = int(block.get("count") or 0)
        critical_value = (block.get("stats") or {}).get("criticalValue")
        rows.extend(page)
        if not page or len(rows) >= total:
            break
    return {
        "drug_id": drug.get("id") or chembl_id,
        "drug_name": drug.get("name") or "",
        "total_event_count": total,
        "fetched_event_count": len(rows),
        "truncated": bool(total and len(rows) < total),
        "critical_value": critical_value,
        "events": [
            {
                "name": row.get("name") or "",
                "report_count": row.get("count"),
                "log_lr": row.get("logLR"),
                "meddra_code": row.get("meddraCode") or None,
            }
            for row in rows
        ],
        "limitations": [
            "FAERS reports are spontaneous and unverified; a report is not a "
            "finding that the drug caused the event.",
            "Open Targets does not expose a date on these rows, so a run cannot "
            "restrict them to evidence available before a cutoff date.",
        ],
    }


def map_ids_to_targets(terms: list[str]) -> dict[str, Any]:
    """Resolve identifiers such as UniProt accessions to Open Targets targets.

    Used to bring Reactome's pathway participants, which are UniProt
    accessions, back onto the Ensembl gene ids the rest of the project uses.
    A term that resolves to nothing is reported in `unmapped` rather than
    dropped, so the caller can tell a failed lookup from an empty answer.
    """
    wanted = list(dict.fromkeys(t for t in terms if t))
    if not wanted:
        return {"requested_count": 0, "mapped": {}, "unmapped": [], "ambiguous": {}}
    data = _graphql(MAP_IDS_QUERY, {"terms": wanted, "entityNames": ["target"]})
    mappings = (data.get("mapIds") or {}).get("mappings") or []
    mapped: dict[str, dict[str, str]] = {}
    ambiguous: dict[str, list[dict[str, str]]] = {}
    for item in mappings:
        term = item.get("term")
        hits = [h for h in (item.get("hits") or []) if h.get("entity") == "target"]
        if not term or not hits:
            continue
        mapped[term] = {"target_id": hits[0]["id"], "target_symbol": hits[0].get("name") or ""}
        if len(hits) > 1:
            ambiguous[term] = [
                {"target_id": h["id"], "target_symbol": h.get("name") or ""} for h in hits
            ]
    return {
        "requested_count": len(wanted),
        "mapped_count": len(mapped),
        "mapped": mapped,
        "unmapped": [t for t in wanted if t not in mapped],
        "ambiguous": ambiguous,
    }