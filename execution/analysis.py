from __future__ import annotations

from dataclasses import dataclass
from operator import itemgetter
from typing import Any


APPROVED_STAGE = "APPROVAL"


def classify_indication(
    indications: list[dict[str, Any]],
    disease_id: str,
    ancestor_ids: list[str],
) -> dict[str, Any]:
    """Compare one drug's indication rows with one disease.

    Rows look like {"disease_id", "disease_name", "max_clinical_stage"}.
    An approval recorded on a broader (ancestor) term is reported on its own:
    it does not mean the specific disease is approved.
    """


def rank_rows(
    rows: list[dict[str, Any]],
    primary_metric: str,
    direction: str,
    secondary_metrics: list[str] | None = None,
) -> list[dict[str, Any]]:
    if direction not in {"ascending", "descending"}:
        raise ValueError(f"unknown direction: {direction!r}")
    metrics = [primary_metric, *(secondary_metrics or [])]
    for metric in metrics:
        if rows and not any(metric in row for row in rows):
            raise ValueError(f"metric not available in data: {metric}")
    ordered = list(rows)
    for metric in reversed(metrics):
        present = [row for row in ordered if row.get(metric) is not None]
        missing = [row for row in ordered if row.get(metric) is None]
        present.sort(key=itemgetter(metric), reverse=direction == "descending")
        ordered = present + missing

    return [
        {**row, "ranked_position": position}
        for position, row in enumerate(ordered, start=1)
    ]


RULE_VERSION = "provisional_v0"
RULE_NOTE = (
    "Layer definitions are provisional and pending research-team approval "
    "(docs/DECISIONS_REQUIRED.md). translational_support means at least one "
    "known-drug record or at least one tractability assessment with value true; "
    "no thresholds or scores are applied. undetermined means a required evidence "
    "source is missing for the target, so absence is not established."
)


def translation_layer(
    known_drug_count: int | None, tractable_bucket_count: int | None
) -> str:
    if (known_drug_count or 0) > 0 or (tractable_bucket_count or 0) > 0:
        return "translational_support"
    if known_drug_count is None or tractable_bucket_count is None:
        return "undetermined"
    return "disease_association_only"


# Open Targets small-molecule tractability buckets that show a known
# small-molecule binding site (decision of 2026-12-12): a predicted pocket, a
# solved structure with a ligand, high-quality ligands, or a small-molecule
# drug in the clinic or approved (KRAS: sotorasib binds its switch-II pocket,
# yet Open Targets gives KRAS no pocket bucket). "Druggable Family" is left
# out: family membership alone shows no binding site on this target.
SM_POCKET_LABELS = frozenset({
    "High-Quality Pocket", "Med-Quality Pocket",
    "Structure with Ligand", "High-Quality Ligand",
    "Approved Drug", "Advanced Clinical", "Phase 1 Clinical",
})


def stratify_targets(
    association_rows: list[dict[str, Any]],
    drug_evidence: dict[str, Any],
    tractability_evidence: dict[str, Any],
) -> list[dict[str, Any]]:
    drugs_by_target = drug_evidence.get("by_target", {})
    tractability_by_target = tractability_evidence.get("by_target", {})
    stratified = []
    for row in association_rows:
        target_id = row["target_id"]
        drug = drugs_by_target.get(target_id)
        tractability = tractability_by_target.get(target_id)

        if drug is None:
            known_drug_count = exact_drug_count = drug_truncated = None
        else:
            known_drug_count = drug["total_drug_count"]
            exact_drug_count = sum(1 for d in drug["drugs"] if d["exact_disease_match"])
            drug_truncated = drug["fetched_drug_count"] < drug["total_drug_count"]

        if tractability is None:
            bucket_count = modalities = sm_pocket = buckets = None
        else:
            positives = [a for a in tractability["assessments"] if a["value"]]
            buckets = [f"{a['modality']}: {a.get('label') or ''}" for a in positives]
            bucket_count = len(positives)
            modalities = sorted({a["modality"] for a in positives})
            sm_pocket = any(
                a["modality"] == "SM" and a.get("label") in SM_POCKET_LABELS
                for a in positives
            )

        stratified.append(
            {
                "target_id": target_id,
                "target_symbol": row.get("target_symbol", ""),
                "target_name": row.get("target_name", ""),
                "association_rank": row.get("rank"),
                "overall_association_score": row.get("overall_association_score"),
                "drug_evidence": "missing" if drug is None else "available",
                "known_drug_count": known_drug_count,
                "exact_disease_drug_count": exact_drug_count,
                "drug_records_truncated": drug_truncated,
                "tractability_evidence": (
                    "missing" if tractability is None else "available"
                ),
                "tractable_bucket_count": bucket_count,
                "tractable_modalities": modalities,
                "small_molecule_pocket": sm_pocket,
                "tractable_buckets": buckets,
                "target_translation_layer": translation_layer(
                    known_drug_count, bucket_count
                ),
            }
        )
    return stratified



FILTER_OPERATORS = {"eq", "ne", "gt", "gte", "lt", "lte", "in", "contains"}
_OPERATOR_ALIASES = {"min": "gte", "max": "lte"}


def normalize_filters(filters: dict[str, Any]) -> list[tuple[str, str, Any]]:
    """{field: {operator: value}} -> [(field, operator, value)].

    A bare value means equality: "min"/"max" are accepted for gte/lte.
    """

    conditions = []
    for field, condition in filters.items():
        if not isinstance(condition, dict):
            condition = {"eq": condition}
        if not condition:
            raise ValueError(f"filter on {field!r} has no operator")
        for operator, expected in condition.items():
            operator = _OPERATOR_ALIASES.get(operator, operator)
            if operator not in FILTER_OPERATORS:
                raise ValueError(f"unknown filter operator {operator!r} on {field!r}")
            if operator == "in" and not isinstance(expected, list):
                raise ValueError(f"'in' on {field!r} needs a list")
            conditions.append((field, operator, expected))
    return conditions


def _holds(value: Any, operator: str, expected: Any) -> bool:
    if operator == "eq":
        return value == expected
    if operator == "ne":
        return value != expected
    if operator == "in":
        return value in expected
    if operator == "contains":
        return expected in value
    if operator == "gt":
        return value > expected
    if operator == "gte":
        return value >= expected
    if operator == "lt":
        return value < expected
    return value <= expected


# Filtered fields that are worked out from other evidence, and the field that
# shows that evidence beside each judged target.
FIELD_BASIS = {
    "small_molecule_pocket": "tractable_buckets",
    "tractable_bucket_count": "tractable_buckets",
    "tractable_modalities": "tractable_buckets",
}


def judged_rows(
    rows: list[dict[str, Any]], filters: dict[str, Any],
    kept: list[str], rejected: list[str],
) -> list[dict[str, Any]]:
    """Every target the filter judged, with its outcome and the values the
    filter read, plus the evidence behind any worked-out field (FIELD_BASIS):
    a reader sees why a target was kept or left out, not only that it was."""
    fields = sorted({field for field, _, _ in normalize_filters(filters)})
    basis = sorted({FIELD_BASIS[f] for f in fields if f in FIELD_BASIS})
    outcome = {**{t: "kept" for t in kept}, **{t: "excluded" for t in rejected}}
    judged = []
    for row in rows:
        entry = {
            "target_id": row["target_id"],
            "target_symbol": row.get("target_symbol", ""),
            "outcome": outcome.get(row["target_id"], "unevaluable"),
            "values": {field: row.get(field) for field in fields},
        }
        for name in basis:
            entry[name] = row.get(name)
        judged.append(entry)
    return judged


def filter_rows(
        rows: list[dict[str, Any]], filters: dict[str, Any]
) -> tuple[list[str], list[str], list[str]]:
    """Return (kept, rejected, unevaluable) target ids.
    
    A row missing any filtered value cannot be judged, so it is set aside
    instead of being counted as a failed condition.
    """
    conditions = normalize_filters(filters)
    fields = {field for field, _, _ in conditions}
    for field in sorted(fields):
        if rows and not any(field in row for row in rows):
            raise ValueError(f"field not available in data: {field}")
    kept, rejected, unevaluable = [], [], []
    for row in rows:
        if any(row.get(field) is None for field in fields):
            unevaluable.append(row["target_id"])
            continue
        try:
            passed = all(
                _holds(row[field], operator, expected)
                for field, operator, expected in conditions
            )
        except TypeError as exc:
            raise ValueError(f"cannot apply filter to {row['target_id']}: {exc}") from None
        (kept if passed else rejected).append(row["target_id"])
    return kept, rejected, unevaluable

@dataclass(frozen=True)
class ApprovalScope:
    """Broader terms whose approval bears on a disease (reviewed list).

    specific: approvals here are taken to cover the disease.
    mixed: the term also covers other diseases with their own approvals, so
    an approval here is reported but not taken as approval for this disease.
    """

    specific: frozenset[str]
    mixed: frozenset[str] = frozenset()


# Reviewed 2026-11-22 (drafted by the assistant; the approach was endorsed by
# an external review). A disease's ancestors run up to "neoplasm" and
# "phenotype", and an approval there says nothing about the disease: adagrasib
# has one on "neoplasm" but no pancreatic approval. For PDAC only the
# pancreatic-neoplasm branch bears on it. Its two top nodes are mixed: in Open
# Targets 26.09 "pancreatic neoplasm" carries the approvals of PDAC drugs
# (olaparib, erlotinib, paclitaxel, irinotecan, fluorouracil, oxaliplatin)
# together with pancreatic neuroendocrine tumour drugs (everolimus,
# streptozocin) and non-treatments (bentiromide, uridine triacetate).
APPROVAL_SCOPES: dict[str, ApprovalScope] = {
    "MONDO_0005184": ApprovalScope(  # pancreatic ductal adenocarcinoma
        specific=frozenset({
            "MONDO_0006047",  # pancreatic adenocarcinoma
            "MONDO_0005192",  # exocrine pancreatic carcinoma
            "MONDO_0002116",  # malignant exocrine pancreas neoplasm
            "MONDO_0021076",  # pancreatic exocrine neoplasm
        }),
        mixed=frozenset({
            "MONDO_0009831",  # malignant pancreatic neoplasm (includes pNET)
            "MONDO_0021040",  # pancreatic neoplasm (includes pNET, benign)
        }),
    ),
}


def classify_indication(
        indications: list[dict[str, Any]],
        disease_id: str,
        ancestor_ids: list[str],
        descendant_ids: list[str] = (),
        broader_scope: ApprovalScope | None = None,
) -> dict[str, Any]:
    """Compare one drug's indication rows with one disease, across its ontology.
    Rows look like {"disease_id", "disease_name", "max_clinical_stage"}.
    ChEMBL often records an approval on a broader term than the label's
    disease (olaparib and erlotinib in pancreatic cancer are approved on
    "pancreatic neoplasm", while PDAC itself shows Phase 2 and Phase 1/2).
    An approval on a broader (ancestor) term or a narrower (descendant) term is
    reported on its own, with the matched terms listed for the reader to judge:
    a broader term can be very broad, and a narrower one covers only a subtype.
    With a broader_scope (APPROVAL_SCOPES), only its specific ancestors count
    as covering the disease; approvals on its mixed ancestors are reported as
    approved_on_mixed_term (needs official confirmation), and approvals on
    other ancestors are listed under generic_approvals without setting the
    status. Without a scope, every ancestor counts, as before, but an approval
    on a narrower term comes first, since an unreviewed ancestor can be very
    broad.
    """
    ancestors, descendants = set(ancestor_ids), set(descendant_ids)
    if broader_scope is None:
        in_scope, mixed_ids = ancestors, set()
    else:
        in_scope = ancestors & set(broader_scope.specific)
        mixed_ids = ancestors & set(broader_scope.mixed)

    def approved_in(ids: set[str]) -> list[dict[str, str]]:
        return [
            {"disease_id": row["disease_id"], "disease_name": row["disease_name"]}
            for row in indications
            if row["disease_id"] in ids and row["max_clinical_stage"] == APPROVED_STAGE
        ]

    exact = next((row for row in indications if row["disease_id"] == disease_id), None)
    broader, narrower = approved_in(in_scope), approved_in(descendants)
    mixed = approved_in(mixed_ids)
    generic = approved_in(ancestors - in_scope - mixed_ids)
    # Without a reviewed scope a broader term may be as wide as "neoplasm", so
    # it does not hide a definite approval on a subtype (gemcitabine on
    # "malignant pancreatic neoplasm": approved on "neoplasm" and on its
    # subtype "exocrine pancreatic carcinoma").
    reviewed_broader = broader if broader_scope is not None else []
    if exact is not None and exact["max_clinical_stage"] == APPROVED_STAGE:
        status = "approved_exact"
    elif reviewed_broader:
        status = "approved_on_broader_term"
    elif narrower:
        status = "approved_on_narrower_term"
    elif broader:
        status = "approved_on_broader_term"
    elif mixed:
        status = "approved_on_mixed_term"
    elif exact is not None:
        status = "studied_not_approved"
    else:
        status = "not_found_in_source"
    return {
        "status": status,
        "exact_stage": exact["max_clinical_stage"] if exact is not None else None,
        "broader_approvals": broader,
        "narrower_approvals": narrower,
        "mixed_approvals": mixed,
        "generic_approvals": generic,
    }


# Four answer states (decision of 2026-11-22). A reviewed label row decides
# when there is one (execution/reviewed_labels.py); otherwise the database
# status maps as below, and only an explicit record moves a drug off "unknown".
APPROVAL_STATES = ("approved", "approved_with_conditions", "not_approved", "unknown")
_STATE_FROM_DATABASE = {
    "approved_exact": "approved",
    "approved_on_broader_term": "approved",
    "approved_on_narrower_term": "approved_with_conditions",  # a subtype only
    "approved_on_mixed_term": "unknown",
    "studied_not_approved": "not_approved",  # in the sources checked, as of the snapshot
    "not_found_in_source": "unknown",
}
APPROVED_STATES = frozenset({"approved", "approved_with_conditions"})


def approval_state(
    drug_id: str | None, drug_name: str | None, disease_id: str, verdict: dict[str, Any],
    descendant_ids: list[str] = (),
) -> dict[str, Any]:
    """Four-state answer for one drug and disease, matched at product level.

    verdict is classify_indication's result. The database status is kept, and
    database_agrees says whether it points the same way as the label. Without
    a reviewed approval scope, a broader-term approval may sit on a term as
    wide as "neoplasm", so it maps to unknown.

    A reviewed label row on the disease decides. Without one, an approving
    label row on a subtype (one of descendant_ids) decides as
    approved_with_conditions, the subtype named in conditions: the same rule
    as a database approval on a narrower term, read from the label.
    """
    from execution.reviewed_labels import (
        LABEL_DISEASE_NAMES, LABEL_SOURCE, label_for, subtype_label_for,
    )

    status = verdict["status"]
    database_state = _STATE_FROM_DATABASE[status]
    if status == "approved_on_broader_term" and disease_id not in APPROVAL_SCOPES:
        database_state = "unknown"
    label = label_for(drug_id, drug_name, disease_id)
    on_subtype = False
    if label is None:
        label = subtype_label_for(drug_id, drug_name, descendant_ids)
        on_subtype = label is not None
    if label is None:
        conditions = []
        if status == "approved_on_narrower_term":
            names = ", ".join(row["disease_name"] for row in verdict["narrower_approvals"])
            conditions.append(f"subtype only: {names}")
        return {
            "approval_state": database_state,
            "state_source": "database",
            "conditions": conditions,
            "formulation": None,
            "label": None,
            "database_agrees": None,
        }
    label_disease = LABEL_DISEASE_NAMES.get(label.disease_id, label.disease_id)
    conditions = [
        text
        for text in (
            on_subtype and f"subtype only: {label_disease} (official label)",
            label.biomarker and f"biomarker: {label.biomarker}",
            label.formulation and f"formulation: {label.formulation}",
        )
        if text
    ]
    state = "approved_with_conditions" if on_subtype else label.state
    if database_state == "unknown":
        agrees = None
    else:
        agrees = (database_state in APPROVED_STATES) == (label.state in APPROVED_STATES)
    return {
        "approval_state": state,
        "state_source": "official_label",
        "conditions": conditions,
        "formulation": label.formulation,
        "label": {
            "products": list(label.products),
            "label_scope": label.label_scope,
            "label_text": label.label_text,
            "set_id": label.set_id,
            "effective_time": label.effective_time,
            "source": LABEL_SOURCE,
            "note": label.note,
            "label_disease_id": label.disease_id,
            "label_disease_name": label_disease,
        },
        "database_agrees": agrees,
    }



# Direction of effect (decision of 2026-11-22). Inhibiting a target is in the
# right direction when a gain of function raises risk (or a loss protects);
# when a loss of function raises risk the target behaves like a tumour
# suppressor, and "no drug yet" is not an inhibitor opportunity.
DIRECTIONS = ("inhibition_consistent", "inhibition_inconsistent", "mixed", "unknown")


def direction_of_effect(counts: dict[str, dict[str, int]]) -> str:
    """Summarise {origin: {"LoF/risk": n, ...}} into one of DIRECTIONS."""
    total: dict[str, int] = {}
    for origin in counts.values():
        for key, n in origin.items():
            total[key] = total.get(key, 0) + n
    consistent = total.get("GoF/risk", 0) + total.get("LoF/protect", 0)
    inconsistent = total.get("LoF/risk", 0) + total.get("GoF/protect", 0)
    if consistent and inconsistent:
        return "mixed"
    if consistent:
        return "inhibition_consistent"
    if inconsistent:
        return "inhibition_inconsistent"
    return "unknown"


# Variant groups for drugs on a variant-named target (decision of 2026-11-23).
# Three groups, because a missing variant annotation is not evidence of
# pan-RAS activity (no allergy on file is not "no allergy").
RAS_ACCESSIONS = {"P01116": "KRAS", "P01112": "HRAS", "P01111": "NRAS"}
VARIANT_GROUPS = ("variant_specific", "multi_variant_or_pan_ras", "unannotated")


def variant_group(mechanisms: list[dict[str, Any]]) -> dict[str, Any]:
    """Group one drug from its ChEMBL mechanism rows.

    variant_specific: exactly one mutation is named (e.g. G12C).
    multi_variant_or_pan_ras: the source names several mutations, or the
    drug acts on a target covering two or more RAS proteins (a RAS family).
    unannotated: neither; the variant scope is unknown.
    """
    mutations = sorted({m["mutation"] for m in mechanisms if m.get("mutation")})
    ras = sorted({
        RAS_ACCESSIONS[a] for m in mechanisms if not m.get("mutation")
        for a in m.get("accessions") or [] if a in RAS_ACCESSIONS
    })
    if len(mutations) == 1 and len(ras) < 2:
        group, basis = "variant_specific", f"ChEMBL mechanism names {mutations[0]}"
    elif len(mutations) > 1:
        group, basis = "multi_variant_or_pan_ras", f"ChEMBL mechanisms name {', '.join(mutations)}"
    elif len(ras) >= 2:
        group, basis = "multi_variant_or_pan_ras", f"ChEMBL target covers {', '.join(ras)}"
    else:
        group, basis = "unannotated", "no variant or multi-RAS target in ChEMBL mechanisms"
    return {"variant_group": group, "variants": mutations, "ras_proteins": ras, "basis": basis}
