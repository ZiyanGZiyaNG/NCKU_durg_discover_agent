"""Short Open Targets profiles of the entities a question names.

Before the slot table is filled, each verified disease, target and drug can be
described in a few lines (what it is, what is known about it) so the model
reads the question with that background. A profile is reference text for the
model: it adds no condition to the question. It is on by default;
SLOT_ENTITY_PROFILES=off turns it off. It needs the names-first step
(SLOT_NAMES_FIRST, also on by default), which finds the IDs.
"""

from __future__ import annotations

import os
import re
from typing import Any, Callable

from query_opentargets import _graphql

TARGET_PROFILE_QUERY = """
query TargetProfile($id: String!) {
  target(ensemblId: $id) {
    approvedSymbol
    approvedName
    functionDescriptions
    tractability { label modality value }
    safetyLiabilities { event }
    drugAndClinicalCandidates { count }
  }
}
"""

DRUG_PROFILE_QUERY = """
query DrugProfile($id: String!) {
  drug(chemblId: $id) {
    name
    drugType
    maximumClinicalStage
    mechanismsOfAction { rows { mechanismOfAction targets { approvedSymbol } } }
    indications { count rows { maxClinicalStage disease { name } } }
    drugWarnings { warningType toxicityClass }
    adverseEvents { rows { name } }
  }
}
"""

DISEASE_PROFILE_QUERY = """
query DiseaseProfile($id: String!) {
  disease(efoId: $id) {
    name
    description
    therapeuticAreas { name }
    parents { name }
  }
}
"""

# The diseases a question's disease name can mean, described so the model can
# choose with the data in view: what each is, where it sits, how many targets
# and drug records it holds, its strongest targets and, when the question
# names targets, each one's association with it and the evidence behind it.
DISEASE_CHOICE_QUERY = """
query DiseaseChoice($id: String!) {
  disease(efoId: $id) {
    id
    name
    description
    parents { name }
    ancestors
    associatedTargets(indirectWeight: 1.0, page: {index: 0, size: 5}) { count rows { target { approvedSymbol } score } }
    direct: associatedTargets(indirectWeight: 0.0, page: {index: 0, size: 1}) { count }
    drugAndClinicalCandidates { count }
  }
}
"""

DISEASE_CHOICE_NAMED_QUERY = """
query DiseaseChoiceNamed($id: String!, $targets: [String!]!) {
  disease(efoId: $id) {
    id
    name
    description
    parents { name }
    ancestors
    associatedTargets(indirectWeight: 1.0, page: {index: 0, size: 5}) { count rows { target { approvedSymbol } score } }
    direct: associatedTargets(indirectWeight: 0.0, page: {index: 0, size: 1}) { count }
    drugAndClinicalCandidates { count }
    named: associatedTargets(Bs: $targets, indirectWeight: 1.0, page: {index: 0, size: 10}) {
      rows { target { id approvedSymbol } score datatypeScores { id score } }
    }
  }
}
"""

QUERIES = {"target": TARGET_PROFILE_QUERY, "drug": DRUG_PROFILE_QUERY, "disease": DISEASE_PROFILE_QUERY}
ROOT = {"target": "target", "drug": "drug", "disease": "disease"}
MODALITY = {"SM": "small molecule", "AB": "antibody", "PR": "PROTAC", "OC": "other modality"}
# Tractability labels that say something can bind or already does; the
# localisation and literature buckets are left out to keep the profile short.
BINDING_LABELS = (
    "Approved Drug", "Advanced Clinical", "Phase 1 Clinical",
    "Structure with Ligand", "High-Quality Ligand", "High-Quality Pocket",
    "Med-Quality Pocket", "Druggable Family",
)

ProfileFetch = Callable[[str, str], dict[str, Any] | None]


def profiles_enabled() -> bool:
    return os.getenv("SLOT_ENTITY_PROFILES", "on").strip().lower() not in {"off", "0", "false", "no"}


def shared_name_choice_enabled() -> bool:
    """On unless SLOT_SHARED_NAME_CHOICE=off."""
    return os.getenv("SLOT_SHARED_NAME_CHOICE", "on").strip().lower() not in {"off", "0", "false", "no"}


def fetch_profile(entity_type: str, entity_id: str) -> dict[str, Any] | None:
    """The raw Open Targets record for one entity, or None when it has none."""
    data = _graphql(QUERIES[entity_type], {"id": entity_id})
    return data.get(ROOT[entity_type])


# Evidence types a question can ask about, as Open Targets datatype ids. For
# each one the question names, the choice counts how many of the disease's
# strongest TYPE_DEPTH targets on that type have any score on it.
CHOICE_TYPES = (
    "genetic_association", "somatic_mutation", "rna_expression", "literature",
    "animal_model", "affected_pathway",
)
TYPE_DEPTH = 50


def _with_type_counts(query: str, types: list[str]) -> str:
    """The query with one ranked target list per evidence type added."""
    fields = "".join(
        f'    type_{t}: associatedTargets(indirectWeight: 1.0, sort: {{key: "{t}", direction: DESCENDING}}, '
        f'page: {{index: 0, size: {TYPE_DEPTH}}}) '
        "{ rows { datatypeScores { id score } } }\n"
        for t in types
    )
    head, tail = query.rsplit("  }\n}", 1)
    return f"{head}{fields}  }}\n}}{tail}"


def fetch_disease_choice(
    disease_id: str, target_ids: list[str] | None = None, types: list[str] | None = None
) -> dict[str, Any] | None:
    """One disease a name can mean: what it is, its parents and ancestor ids,
    its data, its association with each of target_ids (the targets the
    question names) and, for each evidence type in types, how many of its
    strongest targets on that type have a score on it (type_counts)."""
    types = [t for t in (types or []) if t in CHOICE_TYPES]
    query = DISEASE_CHOICE_NAMED_QUERY if target_ids else DISEASE_CHOICE_QUERY
    variables: dict[str, Any] = {"id": disease_id}
    if target_ids:
        variables["targets"] = list(target_ids)
    data = _graphql(_with_type_counts(query, types) if types else query, variables)
    record = data.get("disease")
    if record and types:
        record["type_counts"] = {
            t: sum(
                1 for row in (record.pop(f"type_{t}") or {}).get("rows") or []
                if any(s.get("id") == t and (s.get("score") or 0) > 0 for s in row.get("datatypeScores") or [])
            )
            for t in types
        }
    return record


def fetch_drug_stages(chembl_id: str) -> dict[str, str]:
    """disease id -> a drug's highest clinical stage on it (salt forms merged)."""
    from query_opentargets import get_drug_indications_by_id

    return {
        row["disease_id"]: row.get("max_clinical_stage") or "unknown"
        for row in get_drug_indications_by_id(chembl_id)["indications"]
    }


def _first_sentence(text: str, limit: int = 220) -> str:
    text = re.sub(r"\s*\((?:PubMed|By similarity)[^)]*\)", "", text or "")
    text = re.sub(r"\{ECO:[^}]*\}", "", text).strip()
    sentence = re.split(r"(?<=\.)\s", text, maxsplit=1)[0]
    return sentence if len(sentence) <= limit else sentence[:limit].rstrip() + "…"


def _listed(items: list[str], most: int) -> str:
    items = list(dict.fromkeys(item for item in items if item))
    if not items:
        return "none recorded"
    more = f" (+{len(items) - most} more)" if len(items) > most else ""
    return ", ".join(items[:most]) + more


def describe_target(record: dict[str, Any]) -> list[str]:
    binds: dict[str, list[str]] = {}
    for item in record.get("tractability") or []:
        if item.get("value") and item.get("label") in BINDING_LABELS:
            binds.setdefault(MODALITY.get(item["modality"], item["modality"]), []).append(item["label"])
    tractability = "; ".join(f"{modality}: {', '.join(labels)}" for modality, labels in binds.items())
    functions = record.get("functionDescriptions") or []
    return [
        f"{record.get('approvedSymbol')} ({record.get('approvedName')})",
        f"function: {_first_sentence(functions[0]) if functions else 'not recorded'}",
        f"tractability: {tractability or 'no binding evidence recorded'}",
        f"safety liabilities: {_listed([s.get('event') for s in record.get('safetyLiabilities') or []], 5)}",
        f"drugs and clinical candidates: {(record.get('drugAndClinicalCandidates') or {}).get('count', 0)}",
    ]


def describe_drug(record: dict[str, Any]) -> list[str]:
    mechanisms = [
        f"{row.get('mechanismOfAction')} ({', '.join(t['approvedSymbol'] for t in row.get('targets') or [])})"
        for row in (record.get("mechanismsOfAction") or {}).get("rows") or []
    ]
    indications = record.get("indications") or {}
    approved = [
        row["disease"]["name"] for row in indications.get("rows") or []
        if row.get("maxClinicalStage") == "APPROVAL"
    ]
    warnings = [
        " ".join(part for part in (w.get("warningType"), w.get("toxicityClass")) if part)
        for w in record.get("drugWarnings") or []
    ]
    events = [row.get("name") for row in (record.get("adverseEvents") or {}).get("rows") or []]
    return [
        f"{record.get('name')} ({record.get('drugType')}), highest stage {record.get('maximumClinicalStage')}",
        f"mechanism: {_listed(mechanisms, 3)}",
        f"approved for: {_listed(approved, 6)}; indications in total: {indications.get('count', 0)}",
        f"warnings: {_listed(warnings, 3)}",
        f"most reported adverse events: {_listed(events, 5)}",
    ]


def describe_disease(record: dict[str, Any]) -> list[str]:
    return [
        f"{record.get('name')}: {_first_sentence(record.get('description') or 'no description')}",
        f"therapeutic areas: {_listed([a.get('name') for a in record.get('therapeuticAreas') or []], 4)}",
        f"parent terms: {_listed([p.get('name') for p in record.get('parents') or []], 4)}",
    ]


DESCRIBE = {"target": describe_target, "drug": describe_drug, "disease": describe_disease}


def describe_choice(
    record: dict[str, Any],
    named_targets: list[tuple[str, str]] = (),
    named_drugs: list[tuple[str, dict[str, str]]] = (),
) -> str:
    """One line on a disease a name can mean, with the data it holds.

    named_targets: (symbol, Ensembl id) of the targets the question names.
    named_drugs: (name, disease id -> highest stage) of the drugs it names.
    """
    associated = record.get("associatedTargets") or {}
    top = ", ".join(
        f"{row['target']['approvedSymbol']} {row['score']:.2f}"
        for row in associated.get("rows") or [] if row.get("target")
    )
    parts = [
        f"{record.get('name')} ({record.get('id')}): "
        f"{_first_sentence(record.get('description') or 'no description')}",
        f"parent terms: {_listed([p.get('name') for p in record.get('parents') or []], 4)}",
        f"{associated.get('count', 0)} associated targets "
        f"({(record.get('direct') or {}).get('count', 0)} with direct evidence)"
        + (f", strongest: {top}" if top else ""),
        f"{(record.get('drugAndClinicalCandidates') or {}).get('count', 0)} drug records",
    ]
    if named_targets:
        rows = {
            row["target"]["id"]: row
            for row in (record.get("named") or {}).get("rows") or [] if row.get("target")
        }
        described = []
        for symbol, target_id in named_targets:
            row = rows.get(target_id)
            if row is None:
                described.append(f"{symbol} no association")
                continue
            kinds = [d["id"] for d in row.get("datatypeScores") or [] if (d.get("score") or 0) > 0]
            described.append(f"{symbol} {row['score']:.2f} ({', '.join(kinds) or 'no evidence types'})")
        parts.append("named targets: " + "; ".join(described))
    if named_drugs:
        parts.append("named drugs: " + "; ".join(
            f"{name} {stages.get(record.get('id'), 'no record')}" for name, stages in named_drugs
        ))
    return "; ".join(parts)


def describe(entity_type: str, record: dict[str, Any] | None) -> str:
    if not record:
        return "no Open Targets record"
    return "; ".join(DESCRIBE[entity_type](record))
