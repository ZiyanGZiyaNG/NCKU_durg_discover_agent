"""Adapters that gather for several entities at once, or combine data that
earlier steps already collected.

Nothing here makes up a score: values come from Open Targets as given, a
missing value stays missing (never zero), and each combined table says what it
covers.
"""

from __future__ import annotations

import re
import time
from typing import Any

from concurrent.futures import ThreadPoolExecutor

import requests

from execution.analysis import (
    APPROVAL_SCOPES,
    APPROVED_STATES,
    approval_state,
    classify_indication,
    direction_of_effect,
    filter_rows,
    rank_rows,
)
from execution.reviewed_labels import labels_for_disease
from execution.common import (
    _collect_per_target,
    _drugs_for_step,
    _resolved_for_step,
    _targets_for_step,
    association_rows,
    association_scope,
    error_result,
    default_top_n,
)
from execution.contracts import StepContext, StepResult
from query_chembl import get_drug_classes
from query_opentargets import (
    OpenTargetsError,
    discover_disease_targets,
    get_disease_target_evidence_by_ids,
    get_drug_targets_by_id,
    resolve_entity,
    resolve_mention,
    get_target_associated_diseases,
    get_disease_targets_datatype_scores,
    get_association_datasource_types,
    get_disease_drug_records,
    get_drug_indications_by_id,
    get_evidence_directions,
    GERMLINE_DATASOURCES,
    SCOPE_NOTES,
    datasource_weight,
    harmonic_contributions,
    SOMATIC_DATASOURCES,
    get_disease_lineage,
    stage_order,
    get_target_classes,
    get_target_safety_liabilities,
    get_target_clinical_reports,
    get_target_baseline_expression,
)
from datetime import datetime, timezone


def _pair_key(disease_id: str | None, target_id: str) -> str:
    return f"{disease_id}|{target_id}"


def same_names(entity: dict) -> dict:
    """The diseases the question's names for this disease fit, carried from
    the plan entity onto the resolved record so later steps can read them."""
    ids = entity.get("same_name_ids") or []
    return {"same_name_ids": list(ids)} if ids else {}


class ResolveEntitiesAdapter:
    """Resolve every named entity of several types in one step."""

    source = "open_targets"

    def __init__(self, capabilities: dict[str, str]) -> None:
        self.capabilities = capabilities  # entity type -> capability it provides

    def run(self, ctx: StepContext) -> StepResult:
        start = time.monotonic()
        named = {
            ref: entity
            for ref, entity in ctx.entities.items()
            if entity.get("entity_type") in self.capabilities
        }
        present = {entity["entity_type"] for entity in named.values()}
        absent = [kind for kind in self.capabilities if kind not in present]
        if absent:
            return error_result(
                ctx, self.source, start, f"needs a {' and a '.join(absent)} entity in this step"
            )
        resolved: dict[str, dict] = {}
        try:
            for ref, entity in named.items():
                resolved[ref] = {
                    **resolve_mention(
                        entity["mention"],
                        entity["entity_type"],
                        entity.get("entity_id"),
                        resolver=resolve_entity,
                    ),
                    "entity_type": entity["entity_type"],
                    **same_names(entity),
                }
        except OpenTargetsError as exc:
            return error_result(ctx, self.source, start, str(exc))
        return StepResult(
            step_id=ctx.step_id,
            operation=ctx.operation,
            status="success",
            source=self.source,
            payload=resolved,
            provides=list(self.capabilities.values()),
            total_count=len(resolved),
            fetched_count=len(resolved),
            elapsed_seconds=time.monotonic() - start,
        )


class DiscoverTargetsPerDiseaseAdapter:
    """Top associated targets for each resolved disease, kept separate."""

    source = "open_targets"

    def run(self, ctx: StepContext) -> StepResult:
        start = time.monotonic()
        diseases = _resolved_for_step(ctx, "disease", "resolved_disease")
        if not diseases:
            return error_result(
                ctx, self.source, start, "discover_targets_per_disease needs at least one resolved disease"
            )
        top_n = ctx.filters.get("top_n", default_top_n(ctx))
        try:
            indirect = association_scope(ctx, "indirect") == "indirect"
        except ValueError as exc:
            return error_result(ctx, self.source, start, str(exc))
        by_disease: dict[str, dict] = {}
        failed: dict[str, str] = {}
        for disease in diseases:
            try:
                by_disease[disease["id"]] = discover_disease_targets(
                    disease.get("name", ""), top_n=top_n, disease_id=disease["id"],
                    indirect=indirect,
                )
            except (OpenTargetsError, ValueError) as exc:
                failed[disease["id"]] = str(exc)
        if not by_disease:
            return error_result(
                ctx, self.source, start, "; ".join(f"{did}: {msg}" for did, msg in failed.items())
            )

        if len(by_disease) == 1:
            only = next(iter(by_disease.values()))
            payload = {**only}
        else:
            union: dict[str, dict] = {}
            for disease_id, found in by_disease.items():
                for row in found["targets"]:
                    entry = union.setdefault(
                        row["target_id"],
                        {
                            "target_id": row["target_id"],
                            "target_symbol": row["target_symbol"],
                            "target_name": row["target_name"],
                            "disease_ids": [],
                        },
                    )
                    entry["disease_ids"].append(disease_id)
            payload = {
                "targets": list(union.values()),
                "association_scope": "indirect" if indirect else "direct",
                "limitations": [
                    SCOPE_NOTES["indirect" if indirect else "direct"],
                    "Each disease keeps its own scores under by_disease; the merged "
                    "target list has IDs only, because a score belongs to one disease.",
                    f"Only the top {top_n} targets of each disease were fetched.",
                ],
            }
        payload["by_disease"] = by_disease
        payload["failed_diseases"] = failed

        returned = sum(found["returned_target_count"] for found in by_disease.values())
        total = sum(found["total_associated_target_count"] for found in by_disease.values())
        if failed:
            status = "partial_error"
        else:
            status = "success" if returned else "no_records"
        return StepResult(
            step_id=ctx.step_id,
            operation=ctx.operation,
            status=status,
            source=self.source,
            payload=payload,
            provides=["disease_target_association", "target_candidates"],
            total_count=total,
            fetched_count=returned,
            truncated=returned < total,
            error="; ".join(f"{did}: {msg}" for did, msg in failed.items()) or None,
            elapsed_seconds=time.monotonic() - start,
        )


class RetrieveExactPairsAdapter:
    """Exact-pair evidence for every resolved disease x target combination."""

    source = "open_targets"

    def run(self, ctx: StepContext) -> StepResult:
        start = time.monotonic()
        diseases = _resolved_for_step(ctx, "disease", "resolved_disease")
        targets = _resolved_for_step(ctx, "target", "resolved_target")
        if not diseases or not targets:
            return error_result(
                ctx,
                self.source,
                start,
                "exact pairs need at least one resolved disease and one resolved target",
            )
        pairs: list[dict] = []
        failed: dict[str, str] = {}
        for disease in diseases:
            for target in targets:
                try:
                    pairs.append(
                        get_disease_target_evidence_by_ids(
                            disease["id"],
                            target["id"],
                            disease_query=disease.get("name", ""),
                            target_query=target.get("symbol") or target.get("name", ""),
                        )
                    )
                except OpenTargetsError as exc:
                    failed[_pair_key(disease["id"], target["id"])] = str(exc)
        if not pairs:
            return error_result(
                ctx, self.source, start, "; ".join(f"{key}: {msg}" for key, msg in failed.items())
            )
        records = [r for pair in pairs for r in pair["datasource_evidence"]]
        total = sum(r["total_evidence_count"] for r in records) if records else None
        fetched = sum(r["fetched_evidence_count"] for r in records) if records else None
        truncated = any(r["truncated"] for r in records)
        if failed:
            status = "partial_error"
        elif all(pair["overall_association_score"] is None for pair in pairs):
            status = "no_records"
        elif truncated:
            status = "partial_truncated"
        else:
            status = "success"
        return StepResult(
            step_id=ctx.step_id,
            operation=ctx.operation,
            status=status,
            source=self.source,
            payload={"pairs": pairs, "failed_pairs": failed},
            provides=["disease_target_association"],
            total_count=total,
            fetched_count=fetched,
            truncated=truncated,
            error="; ".join(f"{key}: {msg}" for key, msg in failed.items()) or None,
            elapsed_seconds=time.monotonic() - start,
        )


class RetrieveDatasourceScoresAdapter:
    """Datasource-level scores of the disease-target pairs already retrieved."""

    source = "local_analysis"

    def run(self, ctx: StepContext) -> StepResult:
        start = time.monotonic()
        pair_rows = association_rows(ctx.board)
        if not pair_rows:
            return error_result(
                ctx, self.source, start, "needs disease_target_association data from an earlier step"
            )
        rows = [
            {
                "disease_id": pair.get("disease_id"),
                "disease_name": pair.get("disease_name"),
                "target_id": pair["target_id"],
                "target_symbol": pair.get("target_symbol"),
                "datasource_id": item["datasource_id"],
                "score": item.get("score"),
                "weight": datasource_weight(item["datasource_id"]),
                "weighted_contribution": (
                    None if item.get("score") is None
                    else item["score"] * datasource_weight(item["datasource_id"])
                ),
            }
            for pair in pair_rows
            for item in pair.get("datasource_scores") or []
        ]
        return StepResult(
            step_id=ctx.step_id,
            operation=ctx.operation,
            status="success" if rows else "no_records",
            source=self.source,
            payload={
                "rows": rows,
                "pair_count": len(pair_rows),
                "limitations": [
                    "Datasource scores are Open Targets association scores; they are "
                    "not record counts, probabilities or clinical confidence.",
                    "A pair with no datasource listed has no score there; that is "
                    "missing evidence, not a score of zero.",
                    "weight is the Open Targets 26.09 default weight of the datasource "
                    "in the association score; weighted_contribution = weight x score.",
                ],
            },
            provides=["datasource_scores"],
            total_count=len(rows),
            fetched_count=len(rows),
            elapsed_seconds=time.monotonic() - start,
        )


class RankDatasourceContributionsAdapter:
    """Order the datasources of each pair by their contribution to its score.

    The contribution of a datasource is weight x datasource score, the term
    it adds to the harmonic sum (question set v1.6, contribution_rule). The
    plan's metric names (datasource_score, datasource_contribution) both mean
    this ranking. Raw score and weight stay on every row. Before 2026-11-25
    this step asked the rows for a datasource_score field they do not carry
    and failed at execution.
    """

    source = "local_analysis"
    _CONTRIBUTION_METRICS = {"datasource_score", "datasource_contribution", "score"}

    def run(self, ctx: StepContext) -> StepResult:
        start = time.monotonic()
        scores = ctx.board.get("datasource_scores")
        if not scores or not scores.get("rows"):
            return error_result(
                ctx, self.source, start, "rank_datasource_contributions needs datasource_scores"
            )
        spec = ctx.ranking or {"primary_metric": "datasource_contribution", "direction": "descending"}
        if spec["primary_metric"] not in self._CONTRIBUTION_METRICS:
            return error_result(
                ctx, self.source, start,
                f"rank_datasource_contributions ranks by contribution, not {spec['primary_metric']!r}",
            )
        grouped: dict[str, list[dict]] = {}
        for row in scores["rows"]:
            weight = row.get("weight", datasource_weight(row["datasource_id"]))
            score = row.get("score")
            grouped.setdefault(_pair_key(row.get("disease_id"), row["target_id"]), []).append({
                **row,
                "weight": weight,
                "weighted_contribution": None if score is None else score * weight,
            })
        try:
            by_pair = {
                key: rank_rows(rows, "weighted_contribution", spec["direction"], ["score"])
                for key, rows in grouped.items()
            }
        except ValueError as exc:
            return error_result(ctx, self.source, start, str(exc))
        return StepResult(
            step_id=ctx.step_id,
            operation=ctx.operation,
            status="success",
            source=self.source,
            payload={
                "by_pair": by_pair,
                "ranking_spec": {**spec, "ranked_by": "weighted_contribution"},
                "limitations": [
                    "Ranked by weight x datasource score (Open Targets 26.09 default "
                    "weights: europepmc, expression_atlas, impc 0.2; cancer_biomarkers "
                    "0.5; others 1). The raw score and weight are on every row.",
                ],
            },
            elapsed_seconds=time.monotonic() - start,
        )


class IntersectTargetsAdapter:
    """Targets found for every disease, each with its own per-disease evidence."""

    source = "local_analysis"

    def run(self, ctx: StepContext) -> StepResult:
        start = time.monotonic()
        assoc = ctx.board.get("disease_target_association") or {}
        by_disease = assoc.get("by_disease") or {}
        if len(by_disease) < 2:
            return error_result(
                ctx,
                self.source,
                start,
                "intersect_targets needs targets of at least two diseases "
                "(from discover_targets_per_disease)",
            )
        disease_ids = list(by_disease)
        rows = {
            disease_id: {row["target_id"]: row for row in found["targets"]}
            for disease_id, found in by_disease.items()
        }
        shared_ids = [
            target_id
            for target_id in rows[disease_ids[0]]
            if all(target_id in rows[other] for other in disease_ids[1:])
        ]
        shared_set = set(shared_ids)
        shared = []
        for target_id in shared_ids:
            first = rows[disease_ids[0]][target_id]
            shared.append(
                {
                    "target_id": target_id,
                    "target_symbol": first.get("target_symbol"),
                    "target_name": first.get("target_name"),
                    "per_disease": {
                        disease_id: {
                            "rank": rows[disease_id][target_id].get("rank"),
                            "overall_association_score": rows[disease_id][target_id].get(
                                "overall_association_score"
                            ),
                            "datasource_scores": rows[disease_id][target_id].get(
                                "datasource_scores"
                            )
                            or [],
                        }
                        for disease_id in disease_ids
                    },
                }
            )
        truncated = any(
            found["returned_target_count"] < found["total_associated_target_count"]
            for found in by_disease.values()
        )
        limitations = [
            "Only the targets fetched for each disease were compared; a target "
            "outside a disease's fetched list may still be associated with it."
        ]
        if assoc.get("failed_diseases"):
            limitations.append(
                f"Diseases that failed earlier are not included: {sorted(assoc['failed_diseases'])}."
            )
        return StepResult(
            step_id=ctx.step_id,
            operation=ctx.operation,
            status="success" if shared else "no_records",
            source=self.source,
            payload={
                "disease_ids": disease_ids,
                "shared_targets": shared,
                "not_shared_target_ids": {
                    disease_id: [t for t in rows[disease_id] if t not in shared_set]
                    for disease_id in disease_ids
                },
                "set_sizes": {disease_id: len(rows[disease_id]) for disease_id in disease_ids},
                "limitations": limitations,
            },
            provides=["target_intersection"],
            total_count=len(shared),
            fetched_count=len(shared),
            truncated=truncated,
            elapsed_seconds=time.monotonic() - start,
        )


class CompareAssociationEvidenceAdapter:
    """Side-by-side scores per disease on the same dimensions; no combined score."""

    source = "local_analysis"

    def run(self, ctx: StepContext) -> StepResult:
        start = time.monotonic()
        pair_rows = association_rows(ctx.board)
        if not pair_rows:
            return error_result(
                ctx, self.source, start, "needs disease_target_association data from an earlier step"
            )
        intersection = ctx.board.get("target_intersection")
        if intersection:
            keep = {row["target_id"] for row in intersection.get("shared_targets", [])}
            pair_rows = [row for row in pair_rows if row["target_id"] in keep]
        disease_ids = list(dict.fromkeys(row["disease_id"] for row in pair_rows))
        datasource_ids = sorted(
            {
                item["datasource_id"]
                for row in pair_rows
                for item in row.get("datasource_scores") or []
            }
        )
        by_target: dict[str, dict[str, Any]] = {}
        for row in pair_rows:
            entry = by_target.setdefault(
                row["target_id"],
                {
                    "target_id": row["target_id"],
                    "target_symbol": row.get("target_symbol"),
                    "overall_association_score": {d: None for d in disease_ids},
                    "datasource_scores": {
                        ds: {d: None for d in disease_ids} for ds in datasource_ids
                    },
                },
            )
            entry["overall_association_score"][row["disease_id"]] = row.get(
                "overall_association_score"
            )
            for item in row.get("datasource_scores") or []:
                entry["datasource_scores"][item["datasource_id"]][row["disease_id"]] = item.get(
                    "score"
                )
        rows = list(by_target.values())
        return StepResult(
            step_id=ctx.step_id,
            operation=ctx.operation,
            status="success" if rows else "no_records",
            source=self.source,
            payload={
                "disease_ids": disease_ids,
                "datasource_ids": datasource_ids,
                "rows": rows,
                "limitations": [
                    "Missing values are null, not zero.",
                    "No combined score is computed; scores are Open Targets "
                    "association scores, not probabilities of success.",
                ],
            },
            provides=["association_comparison"],
            total_count=len(rows),
            fetched_count=len(rows),
            elapsed_seconds=time.monotonic() - start,
        )


TARGETS_NAMED_PER_DRUG = 3
BROADER_TERMS_NAMED = 4


def _named(items: list[str], limit: int) -> str:
    shown = ", ".join(items[:limit])
    return shown + (f" +{len(items) - limit} more" if len(items) > limit else "")


def drugs_by_basis(
    edges: list[dict],
    drugs: dict[str, dict],
    lineages: dict[str, dict | None],
    named_here: dict[str, set[str]] | None = None,
) -> tuple[list[str], list[str]]:
    """One line per drug (per disease when there are several), in the order of
    the join's basis: the strongest association of the drug's targets with the
    disease, then the drug's highest clinical stage.

    A drug with a clinical record on the disease or one of its subtypes is
    returned apart (second list): it is not a new use. So is a record on a
    term in named_here (disease id -> the broader terms the question's own
    name for the disease fits, and the terms between them and the disease).
    A record only on another broader term ("cancer") is named on the drug's
    line.
    """
    grouped: dict[tuple[str, str], dict] = {}
    for edge in edges:
        key = (edge.get("disease_id") or "", edge["drug_id"])
        row = grouped.setdefault(key, {"edge": edge, "targets": {}})
        symbol = edge.get("target_symbol") or edge["target_id"]
        score = edge.get("overall_association_score")
        if symbol not in row["targets"] or (score or 0) > (row["targets"][symbol] or 0):
            row["targets"][symbol] = score
    several = len({disease_id for disease_id, _ in grouped}) > 1
    new_use: list[tuple[tuple, str]] = []
    here: list[tuple[tuple, str]] = []
    for (disease_id, drug_id), row in grouped.items():
        edge = row["edge"]
        drug = drugs.get(drug_id) or {}
        names_by_id = drug.get("disease_names_by_id")
        lineage = lineages.get(disease_id)
        if names_by_id is None:
            here_names = (
                [edge.get("disease_name") or disease_id]
                if drug.get("exact_disease_match") else []
            )
            broader: list[str] = []
        else:
            here_ids = {
                disease_id,
                *((lineage or {}).get("descendant_ids") or []),
                *(named_here or {}).get(disease_id, ()),
            }
            broader_ids = set((lineage or {}).get("ancestor_ids") or []) - here_ids
            here_names = [name or i for i, name in names_by_id.items() if i in here_ids]
            broader = [name or i for i, name in names_by_id.items() if i in broader_ids]
        targets = sorted(row["targets"].items(), key=lambda kv: (-(kv[1] or 0), kv[0]))
        best = targets[0][1] if targets else None
        stage = drug.get("drug_max_clinical_stage") or edge.get("max_clinical_stage")
        name = edge.get("drug_name") or drug_id
        via = _named(
            [f"{s} {v:.2f}" if v is not None else f"{s} (no score)" for s, v in targets],
            TARGETS_NAMED_PER_DRUG,
        )
        prefix = f"{edge.get('disease_name') or disease_id}: " if several else ""
        line = f"{prefix}{name} ({stage or 'stage unknown'}) via {via}"
        order = (-(best or 0), -stage_order(stage), name)
        if here_names:
            here.append((order, f"{line}; record here: {_named(here_names, BROADER_TERMS_NAMED)}"))
        else:
            if broader:
                line += f"; record on a broader term: {_named(broader, BROADER_TERMS_NAMED)}"
            new_use.append((order, line))
    return (
        [line for _, line in sorted(new_use)],
        [line for _, line in sorted(here)],
    )


def names_fit_here(
    board: dict, lineages: dict[str, dict | None]
) -> tuple[dict[str, set[str]], list[str]]:
    """disease id -> the other terms that count as the disease: those the
    question's own name for it fits (same_name_ids on the resolved disease),
    and the broader terms between the disease and one of them (胰臟癌 fits
    exocrine pancreatic carcinoma; pancreatic adenocarcinoma lies between it
    and PDAC). Also the errors of lineages that could not be read."""
    fits_by_id: dict[str, set[str]] = {}
    for record in (board.get("resolved_disease") or {}).values():
        if isinstance(record, dict) and record.get("id") and record.get("same_name_ids"):
            fits_by_id[record["id"]] = set(record["same_name_ids"]) - {record["id"]}
    here: dict[str, set[str]] = {}
    errors: list[str] = []
    for disease_id, lineage in lineages.items():
        fits = fits_by_id.get(disease_id)
        if not fits:
            continue
        ancestors = set((lineage or {}).get("ancestor_ids") or [])
        found = set(fits)
        for fit_id in sorted(fits & ancestors):
            try:
                below = set(get_disease_lineage(fit_id).get("descendant_ids") or [])
            except OpenTargetsError as exc:
                errors.append(f"{fit_id} lineage: {exc}")
                continue
            found |= ancestors & below
        here[disease_id] = found
    return here, errors


class JoinDiseaseTargetDrugAdapter:
    """Join disease-target associations with target-drug records."""

    source = "local_analysis"

    def run(self, ctx: StepContext) -> StepResult:
        start = time.monotonic()
        pair_rows = association_rows(ctx.board)
        drug_evidence = ctx.board.get("target_drug_evidence") or {}
        by_target = drug_evidence.get("by_target")
        if not pair_rows or by_target is None:
            return error_result(
                ctx,
                self.source,
                start,
                "join_disease_target_drug needs disease_target_association and target_drug_evidence",
            )
        failed_targets = drug_evidence.get("failed_targets", {})
        edges: list[dict] = []
        drugs: dict[str, dict] = {}
        without_drugs: list[str] = []
        not_queried: list[str] = []
        for pair in pair_rows:
            target_id = pair["target_id"]
            record = by_target.get(target_id)
            if record is None:
                if target_id not in failed_targets:
                    not_queried.append(target_id)
                continue
            if not record.get("drugs"):
                without_drugs.append(target_id)
            for drug in record.get("drugs") or []:
                drugs.setdefault(drug["drug_id"], drug)
                edges.append(
                    {
                        "disease_id": pair.get("disease_id"),
                        "disease_name": pair.get("disease_name"),
                        "target_id": target_id,
                        "target_symbol": pair.get("target_symbol"),
                        "association_rank": pair.get("rank"),
                        "overall_association_score": pair.get("overall_association_score"),
                        "drug_id": drug["drug_id"],
                        "drug_name": drug.get("drug_name"),
                        "drug_type": drug.get("drug_type"),
                        "max_clinical_stage": drug.get("max_clinical_stage"),
                        "mechanisms_of_action": drug.get("mechanisms_of_action") or [],
                        "exact_disease_match": drug.get("exact_disease_match"),
                    }
                )
        # Subtypes count as this disease; broader terms are only named.
        lineages: dict[str, dict | None] = {}
        lineage_errors: list[str] = []
        for disease_id in dict.fromkeys(e["disease_id"] for e in edges if e.get("disease_id")):
            try:
                lineages[disease_id] = get_disease_lineage(disease_id)
            except OpenTargetsError as exc:
                lineages[disease_id] = None
                lineage_errors.append(f"{disease_id} lineage: {exc}")
        named_here, between_errors = names_fit_here(ctx.board, lineages)
        new_use, already_here = drugs_by_basis(edges, drugs, lineages, named_here)
        lineage_errors += between_errors
        if failed_targets or lineage_errors:
            status = "partial_error"
        else:
            status = "success" if edges else "no_records"
        return StepResult(
            step_id=ctx.step_id,
            operation=ctx.operation,
            status=status,
            source=self.source,
            payload={
                "new_use_candidates": new_use,
                "already_tested_here": already_here,
                "edges": edges,
                "targets_without_drug_records": without_drugs,
                "targets_not_queried": not_queried,
                "failed_targets": failed_targets,
                "limitations": [
                    "An edge shows that Open Targets has a drug record for the target; "
                    "it does not show that the drug works for the disease.",
                    "A target with no drug record is not shown to be undruggable.",
                    "new_use_candidates and already_tested_here name each drug once, "
                    "ordered by the strongest association of its targets with the disease, "
                    "then by the drug's highest clinical stage; the order is not a ranking "
                    "of efficacy.",
                    "already_tested_here: the drug has a clinical record (trial or approval) "
                    "in Open Targets on this disease or one of its subtypes, so it is not a "
                    "new use. A record only on a broader term that includes the disease is "
                    "named on the candidate's line instead.",
                    *(
                        ["A broader term counts as this disease when the question's own name "
                         "for the disease fits it, as do the terms between it and the "
                         "disease; a record on one of them is already tested here."]
                        if any(named_here.values()) else []
                    ),
                    *(
                        ["The disease's subtypes could not be read, so only records on the "
                         "disease itself count as already tested here."]
                        if len(lineage_errors) > len(between_errors) else []
                    ),
                    *(
                        ["The terms between the disease and a broader term its name fits "
                         "could not be read, so only the terms the name fits count."]
                        if between_errors else []
                    ),
                ],
            },
            error="; ".join(lineage_errors) or None,
            provides=["disease_target_drug_edges"],
            total_count=len(edges),
            fetched_count=len(edges),
            elapsed_seconds=time.monotonic() - start,
        )


class RankCandidatesAdapter:
    """Rank the most refined candidate table on the board by a numeric metric."""

    source = "local_analysis"
    _SOURCES = (
        ("disease_target_drug_edges", "edges"),
        ("stratified_target_evidence", "targets"),
        ("target_candidates", "targets"),
    )

    def run(self, ctx: StepContext) -> StepResult:
        start = time.monotonic()
        if ctx.ranking is None:
            return error_result(ctx, self.source, start, "rank_candidates needs a ranking spec")
        capability, rows = None, []
        for name, key in self._SOURCES:
            data = ctx.board.get(name)
            if data and data.get(key):
                capability, rows = name, data[key]
                break
        if capability is None:
            return error_result(
                ctx,
                self.source,
                start,
                "rank_candidates needs disease_target_drug_edges, "
                "stratified_target_evidence or target_candidates",
            )
        metrics = [ctx.ranking["primary_metric"], *(ctx.ranking.get("secondary_metrics") or [])]
        for metric in metrics:
            values = [row[metric] for row in rows if row.get(metric) is not None]
            if any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in values):
                return error_result(
                    ctx, self.source, start, f"ranking metric {metric!r} is not numeric"
                )
        try:
            ranked = rank_rows(
                rows,
                ctx.ranking["primary_metric"],
                ctx.ranking["direction"],
                ctx.ranking.get("secondary_metrics"),
            )
        except ValueError as exc:
            return error_result(ctx, self.source, start, str(exc))
        return StepResult(
            step_id=ctx.step_id,
            operation=ctx.operation,
            status="success",
            source=self.source,
            payload={
                "candidates": ranked,
                "source_capability": capability,
                "ranking_spec": ctx.ranking,
            },
            elapsed_seconds=time.monotonic() - start,
        )


class RetrieveMechanismsAdapter:
    """Mechanisms of action for the resolved drugs, or for the drugs of the
    drug list an earlier step gives: a target's drugs, a disease's drugs, or
    the drugs resolved from trial interventions (most-used first)."""

    source = "open_targets"

    def __init__(self, with_modality: bool = False) -> None:
        self.with_modality = with_modality

    def _drugs(self, ctx: StepContext) -> list[dict]:
        return _drugs_for_step(ctx)

    @staticmethod
    def _variant_payload(ctx: StepContext) -> dict[str, Any]:
        if _resolved_for_step(ctx, "drug", "resolved_drug"):
            return {}
        inherited = (ctx.board.get("target_drug_evidence") or {}).get("variant_context")
        return {"variant_context": inherited} if inherited else {}

    @staticmethod
    def _with_classes(by_drug: dict[str, dict]) -> tuple[dict[str, dict], str | None]:
        """Each record with its modality (the Open Targets drug type) and its
        ChEMBL ATC codes (atc_codes, left out when ChEMBL does not list the
        drug or cannot be reached; atc_from names the parent molecule when the
        codes are its)."""
        try:
            classes, error = get_drug_classes(list(by_drug)), None
        except requests.RequestException as exc:
            classes, error = {}, f"ChEMBL ATC lookup failed ({exc})"
        out = {}
        for drug_id, record in by_drug.items():
            record = {**record, "modality": record.get("drug_type")}
            found = classes.get(drug_id)
            if found is not None:
                record["atc_codes"] = found["atc_codes"]
                if found["atc_from"] != drug_id:
                    record["atc_from"] = found["atc_from"]
            out[drug_id] = record
        return out, error

    def run(self, ctx: StepContext) -> StepResult:
        start = time.monotonic()
        drugs = self._drugs(ctx)
        if not drugs:
            return error_result(
                ctx,
                self.source,
                start,
                f"{ctx.operation} needs a resolved drug, target_drug_evidence or drugs resolved "
                "from trial interventions in an earlier step",
            )
        # Every drug is read unless the plan sets max_drugs.
        limit = ctx.filters.get("max_drugs")
        skipped = drugs[limit:] if limit is not None else []
        drugs = drugs[:limit] if limit is not None else drugs
        by_drug, failed = _collect_per_target(drugs, lambda drug: get_drug_targets_by_id(drug["id"]))
        extra: dict[str, Any] = {}
        atc_error = None
        if self.with_modality and by_drug:
            by_drug, atc_error = self._with_classes(by_drug)
            if atc_error:
                extra["limitations"] = [
                    f"ATC codes are missing: {atc_error}. Without them chemotherapy and "
                    "non-cancer use can only be told from recorded targets."
                ]
        errors = "; ".join(f"{did}: {msg}" for did, msg in failed.items())
        if not by_drug:
            return error_result(ctx, self.source, start, errors)
        if failed or atc_error:
            status = "partial_error"
        elif skipped:
            status = "partial_truncated"
        else:
            status = "success"
        return StepResult(
            step_id=ctx.step_id,
            operation=ctx.operation,
            status=status,
            source=self.source,
            payload={
                "by_drug": by_drug,
                "failed_drugs": failed,
                **self._variant_payload(ctx),
                **extra,
            },
            provides=["mechanism_evidence"],
            total_count=len(drugs) + len(skipped),
            fetched_count=len(by_drug),
            truncated=bool(skipped),
            error="; ".join(e for e in (errors, atc_error) if e) or None,
            elapsed_seconds=time.monotonic() - start,
        )


class RetrieveClinicalStageAdapter:
    """Development stage of the drugs an earlier step listed, grouped as that
    list is: by target (a target's drugs) or by disease (a disease's drugs)."""

    source = "local_analysis"

    def run(self, ctx: StepContext) -> StepResult:
        start = time.monotonic()
        lists = [
            (capability, ctx.board.get(capability))
            for capability in ("target_drug_evidence", "disease_drug_evidence")
            if ctx.board.get(capability)
        ]
        inputs = list(ctx.inputs.values())
        connected = [
            (capability, payload) for capability, payload in lists
            if any(payload is item or payload == item for item in inputs)
        ]
        if not lists:
            return error_result(
                ctx, self.source, start,
                "retrieve_clinical_stage needs target_drug_evidence or disease_drug_evidence",
            )
        capability, drug_evidence = (connected or lists)[0]
        group = "by_target" if capability == "target_drug_evidence" else "by_disease"
        result = {}
        for key, record in (drug_evidence.get(group) or {}).items():
            drugs = [
                {
                    "drug_id": drug["drug_id"],
                    "drug_name": drug.get("drug_name"),
                    "max_clinical_stage": drug.get("max_clinical_stage"),
                    "drug_max_clinical_stage": drug.get("drug_max_clinical_stage"),
                }
                for drug in record.get("drugs") or []
            ]
            result[key] = {
                "drug_record_count": len(drugs),
                "stages_present": sorted(
                    {d["max_clinical_stage"] for d in drugs if d["max_clinical_stage"]}
                ),
                "drugs": drugs,
            }
        failed = drug_evidence.get("failed_targets") or drug_evidence.get("failed_diseases") or {}
        total = sum(entry["drug_record_count"] for entry in result.values())
        if failed:
            status = "partial_error"
        else:
            status = "success" if total else "no_records"
        return StepResult(
            step_id=ctx.step_id,
            operation=ctx.operation,
            status=status,
            source=self.source,
            payload={
                group: result,
                "failed_targets" if group == "by_target" else "failed_diseases": failed,
                "limitations": [
                    "A clinical stage is a development stage, not an approval.",
                    "No drug record is missing evidence, not proof that no drug exists.",
                ],
            },
            provides=["clinical_stage_evidence"],
            total_count=total,
            fetched_count=total,
            elapsed_seconds=time.monotonic() - start,
        )



class RetrieveAssociatedDiseasesAdapter:
    """Top associated diseases for each resolved target, kept as separate pairs."""

    source = "open_targets"
    default_top_n = 10

    def run(self, ctx: StepContext) -> StepResult:
        start = time.monotonic()
        targets = _resolved_for_step(ctx, "target", "resolved_target")
        if not targets:
            return error_result(
                ctx,
                self.source,
                start,
                "retrieve_associated_diseases needs at least one resolved target",
            )
        top_n = ctx.filters.get("top_n", self.default_top_n)
        if isinstance(top_n, bool) or not isinstance(top_n, int) or not 1 <= top_n <= 100:
            return error_result(
                ctx, self.source, start, "top_n must be an integer between 1 and 100"
            )
        try:
            indirect = association_scope(ctx, "direct") == "indirect"
        except ValueError as exc:
            return error_result(ctx, self.source, start, str(exc))
        by_target, failed = _collect_per_target(
            targets,
            lambda target: get_target_associated_diseases(
                target["id"], top_n=top_n, indirect=indirect
            ),
        )
        errors = "; ".join(f"{tid}: {msg}" for tid, msg in failed.items())
        if not by_target:
            return error_result(ctx, self.source, start, errors)
        pairs = [row for found in by_target.values() for row in found["diseases"]]
        total = sum(found["total_associated_disease_count"] for found in by_target.values())
        if failed:
            status = "partial_error"
        else:
            status = "success" if pairs else "no_records"
        return StepResult(
            step_id=ctx.step_id,
            operation=ctx.operation,
            status=status,
            source=self.source,
            payload={
                "pairs": pairs,
                "by_target": {
                    tid: {key: value for key, value in found.items() if key != "diseases"}
                    for tid, found in by_target.items()
                },
                "failed_targets": failed,
                "association_scope": "indirect" if indirect else "direct",
                "limitations": [
                    SCOPE_NOTES["indirect" if indirect else "direct"],
                    f"Only the top {top_n} diseases of each target were fetched.",
                    "An association score is not a probability and does not imply efficacy.",
                ],
            },
            provides=["disease_target_association"],
            total_count=total,
            fetched_count=len(pairs),
            truncated=len(pairs) < total,
            error=errors or None,
            elapsed_seconds=time.monotonic() - start,
        )

class RankDiseasesAdapter:
    """Rank diseases by a numeric disease-target association metric."""

    source = "local_analysis"

    def run(self, ctx: StepContext) -> StepResult:
        start = time.monotonic()
        if ctx.ranking is None:
            return error_result(ctx, self.source, start, "rank_diseases needs a ranking spec")
        rows = association_rows(ctx.board)
        if not rows:
            return error_result(
                ctx, self.source, start, "rank_diseases needs disease_target_association"
            )
        metrics = [ctx.ranking["primary_metric"], *(ctx.ranking.get("secondary_metrics") or [])]
        for metric in metrics:
            values = [row[metric] for row in rows if row.get(metric) is not None]
            if any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in values):
                return error_result(
                    ctx, self.source, start, f"ranking metric {metric!r} is not numeric"
                )
        try:
            ranked = rank_rows(
                rows,
                ctx.ranking["primary_metric"],
                ctx.ranking["direction"],
                ctx.ranking.get("secondary_metrics"),
            )
        except ValueError as exc:
            return error_result(ctx, self.source, start, str(exc))
        return StepResult(
            step_id=ctx.step_id,
            operation=ctx.operation,
            status="success",
            source=self.source,
            payload={
                "diseases": ranked,
                "ranking_spec": ctx.ranking,
                "limitations": [
                    "Only the disease-target pairs retrieved by earlier steps are ranked.",
                    "An association score is not a probability and does not imply efficacy.",
                ],
            },
            provides=["disease_ranking"],
            total_count=len(ranked),
            fetched_count=len(ranked),
            elapsed_seconds=time.monotonic() - start,
        )


GENETIC_DATATYPE = "genetic_association"
SOMATIC_DATATYPE = "somatic_mutation"


class _DatatypeEvidenceAdapter:
    """Datatype-level association scores of each candidate target for one disease."""

    source = "open_targets"
    capability = ""
    fields: dict[str, str] = {}  # output field -> Open Targets datatype id

    with_direction = False  # also read direction of effect from evidence rows

    def extra_payload(self) -> dict[str, Any]:
        return {}

    def run(self, ctx: StepContext) -> StepResult:
        start = time.monotonic()
        diseases = _resolved_for_step(ctx, "disease", "resolved_disease")
        if len(diseases) == 1:
            disease_id = diseases[0]["id"]
        else:
            disease_id = (ctx.board.get("disease_target_association") or {}).get("disease_id")
        if not disease_id:
            return error_result(
                ctx, self.source, start, f"{ctx.operation} needs one resolved disease"
            )
        targets = _targets_for_step(ctx)
        if not targets:
            return error_result(
                ctx,
                self.source,
                start,
                f"{ctx.operation} needs target candidates or resolved targets",
            )
        try:
            found = get_disease_targets_datatype_scores(
                disease_id, [target["id"] for target in targets]
            )
        except OpenTargetsError as exc:
            return error_result(ctx, self.source, start, str(exc))
        directions: dict[str, Any] = {}
        direction_error = None
        if self.with_direction:
            try:
                directions = get_evidence_directions(
                    found["disease_id"], [target["id"] for target in targets]
                )
            except OpenTargetsError as exc:
                direction_error = str(exc)
        rows = []
        for target in targets:
            record = found["by_target"].get(target["id"]) or {}
            scores = {
                item["datatype_id"]: item["score"]
                for item in record.get("datatype_scores") or []
            }
            rows.append(
                {
                    "target_id": target["id"],
                    "target_symbol": target.get("symbol", ""),
                    "target_name": target.get("name", ""),
                    **{field: scores.get(datatype) for field, datatype in self.fields.items()},
                }
            )
            if self.with_direction:
                counts = (directions.get("by_target") or {}).get(target["id"]) or {
                    "germline": {}, "somatic": {}
                }
                rows[-1]["direction_counts"] = counts
                rows[-1]["direction_of_effect"] = (
                    "unknown" if direction_error else direction_of_effect(counts)
                )
        with_score = sum(
            any(row[field] is not None for field in self.fields) for row in rows
        )
        return StepResult(
            step_id=ctx.step_id,
            operation=ctx.operation,
            status="success" if with_score else "no_records",
            source=self.source,
            payload={
                "disease_id": found["disease_id"],
                **self.extra_payload(),
                **(
                    {
                        "germline_datasources": list(GERMLINE_DATASOURCES),
                        "somatic_datasources": list(SOMATIC_DATASOURCES),
                        "direction_rows_fetched": directions.get("fetched_rows"),
                        "direction_rows_total": directions.get("total_rows"),
                        "direction_error": direction_error,
                    }
                    if self.with_direction
                    else {}
                ),
                "targets": rows,
                "limitations": [
                    *(DIRECTION_NOTES if self.with_direction else []),
                    "Scores are Open Targets datatype association scores for this "
                    f"disease ({', '.join(self.fields.values())}); they are not "
                    "probabilities or evidence of efficacy.",
                    "A target with no score for a datatype has none listed in this "
                    "source; the score is missing, not zero.",
                    "Only the candidate targets from earlier steps were queried.",
                ],
            },
            provides=[self.capability],
            total_count=len(rows),
            fetched_count=with_score,
            elapsed_seconds=time.monotonic() - start,
        )


DIRECTION_NOTES = [
    "Genetic means germline: the genetic_association datatype (GWAS credible sets, gene "
    "burden, ClinVar germline, Genomics England, Gene2Phenotype, UniProt, Orphanet, "
    "ClinGen). Somatic evidence (somatic_mutation) is counted separately.",
    "direction_of_effect summarises Open Targets' directionOnTarget (LoF/GoF) and "
    "directionOnTrait (risk/protect) on germline and somatic evidence rows: "
    "inhibition_consistent (GoF raises risk, or LoF protects), inhibition_inconsistent "
    "(LoF raises risk: tumour-suppressor-like), mixed, or unknown (no direction recorded).",
]


class RetrieveGeneticEvidenceAdapter(_DatatypeEvidenceAdapter):
    capability = "genetic_evidence"
    fields = {"genetic_evidence_score": GENETIC_DATATYPE}
    with_direction = True

    def extra_payload(self) -> dict[str, Any]:
        return {"datatype_id": GENETIC_DATATYPE}


class RetrieveGeneticAndSomaticEvidenceAdapter(_DatatypeEvidenceAdapter):
    capability = "genetic_somatic_evidence"
    with_direction = True
    fields = {
        "genetic_evidence_score": GENETIC_DATATYPE,
        "somatic_evidence_score": SOMATIC_DATATYPE,
    }

    def extra_payload(self) -> dict[str, Any]:
        return {"datatype_ids": [GENETIC_DATATYPE, SOMATIC_DATATYPE]}


class FilterSupportedWithoutClinicalDrugAdapter:
    """Targets with genetic evidence and no drug record in the queried source."""

    source = "local_analysis"

    def run(self, ctx: StepContext) -> StepResult:
        start = time.monotonic()
        genetic = ctx.board.get("genetic_evidence") or {}
        stage = ctx.board.get("clinical_stage_evidence") or {}
        if not genetic.get("targets") or stage.get("by_target") is None:
            return error_result(
                ctx,
                self.source,
                start,
                "filter_supported_without_clinical_drug needs genetic_evidence "
                "and clinical_stage_evidence",
            )
        by_stage = stage["by_target"]
        failed = stage.get("failed_targets") or {}
        candidates: list[dict] = []
        rejected: list[str] = []
        unevaluable: list[str] = []
        for row in genetic["targets"]:
            record = by_stage.get(row["target_id"])
            view = {
                **row,
                "drug_record_count": record["drug_record_count"] if record else None,
                "stages_present": record["stages_present"] if record else None,
            }
            # A missing score and a score of 0 both mean no genetic support.
            if not view["genetic_evidence_score"]:
                rejected.append(row["target_id"])
            elif view["drug_record_count"] is None:
                unevaluable.append(row["target_id"])
            elif view["drug_record_count"] > 0:
                rejected.append(row["target_id"])
            else:
                candidates.append(view)
        kept_rows = candidates
        if ctx.filters and candidates:
            try:
                kept_ids, extra_rejected, extra_unevaluable = filter_rows(
                    candidates, ctx.filters
                )
            except ValueError as exc:
                return error_result(ctx, self.source, start, str(exc))
            kept_set = set(kept_ids)
            kept_rows = [row for row in candidates if row["target_id"] in kept_set]
            rejected += extra_rejected
            unevaluable += extra_unevaluable
        if failed:
            status = "partial_error"
        else:
            status = "success" if kept_rows else "no_records"
        return StepResult(
            step_id=ctx.step_id,
            operation=ctx.operation,
            status=status,
            source=self.source,
            payload={
                "targets": kept_rows,
                "excluded_target_ids": rejected,
                "unevaluable_target_ids": unevaluable,
                "filter_spec": ctx.filters,
                "evaluated_on": datetime.now(timezone.utc).date().isoformat(),
                "limitations": [
                    "No drug record means none was found in the Open Targets "
                    "known-drug data on the evaluated_on date; it does not prove that "
                    "no drug exists.",
                    "Any drug record counts as a drug here; stages_present is "
                    "listed on excluded rows' source data so the reader can judge stages.",
                    "A target whose drug retrieval failed is unevaluable, not 'no drug'.",
                    "Genetic evidence is an Open Targets association score, not a "
                    "probability or evidence of efficacy.",
                    "A target counts as genetically supported only when its genetic "
                    "score is above 0; a score of 0 or none is excluded.",
                    "Genetic means germline (genetic_association); each row keeps its "
                    "direction_of_effect, and a tumour-suppressor-like target "
                    "(inhibition_inconsistent) is not a target for an inhibitor.",
                ],
            },
            provides=["supported_without_clinical_drug"],
            total_count=len(genetic["targets"]),
            fetched_count=len(kept_rows),
            error="; ".join(f"{tid}: {msg}" for tid, msg in failed.items()) or None,
            elapsed_seconds=time.monotonic() - start,
        )


class FilterFirstInClassCandidatesAdapter:
    """Targets with strong genetic or somatic evidence and no drug record found."""

    source = "local_analysis"

    def run(self, ctx: StepContext) -> StepResult:
        start = time.monotonic()
        evidence = ctx.board.get("genetic_somatic_evidence") or {}
        drugs = ctx.board.get("target_drug_evidence") or {}
        if not evidence.get("targets") or drugs.get("by_target") is None:
            return error_result(
                ctx,
                self.source,
                start,
                "filter_first_in_class_candidates needs genetic_somatic_evidence "
                "and target_drug_evidence",
            )
        # Without a stated cutoff every target with evidence above 0 is kept;
        # the ranking that follows puts the strongest first.
        cutoff_stated = bool(ctx.filters)
        by_drug = drugs["by_target"]
        failed = drugs.get("failed_targets") or {}
        candidates: list[dict] = []
        rejected: list[str] = []
        unevaluable: list[str] = []
        not_inhibition: list[str] = []
        for row in evidence["targets"]:
            scores = [
                row[field]
                for field in ("genetic_evidence_score", "somatic_evidence_score")
                if row.get(field) is not None
            ]
            if not scores or (not cutoff_stated and max(scores) <= 0):
                rejected.append(row["target_id"])
                continue
            record = by_drug.get(row["target_id"])
            if record is None:
                unevaluable.append(row["target_id"])
                continue
            if record["total_drug_count"] > 0:
                rejected.append(row["target_id"])
                continue
            if row.get("direction_of_effect") == "inhibition_inconsistent":
                not_inhibition.append(row["target_id"])
                continue
            candidates.append(
                {
                    **row,
                    "max_genetic_somatic_score": max(scores),
                    "known_drug_count": record["total_drug_count"],
                }
            )
        try:
            kept_ids, extra_rejected, extra_unevaluable = filter_rows(
                candidates, ctx.filters
            )
        except ValueError as exc:
            return error_result(ctx, self.source, start, str(exc))
        kept_set = set(kept_ids)
        kept_rows = [row for row in candidates if row["target_id"] in kept_set]
        rejected += extra_rejected
        unevaluable += extra_unevaluable
        if failed:
            status = "partial_error"
        else:
            status = "success" if kept_rows else "no_records"
        return StepResult(
            step_id=ctx.step_id,
            operation=ctx.operation,
            status=status,
            source=self.source,
            payload={
                "targets": kept_rows,
                "excluded_target_ids": rejected,
                "not_an_inhibition_opportunity_ids": not_inhibition,
                "unevaluable_target_ids": unevaluable,
                "filter_spec": ctx.filters,
                "evaluated_on": datetime.now(timezone.utc).date().isoformat(),
                "limitations": [
                    *(
                        []
                        if cutoff_stated
                        else [
                            "The question states no evidence-strength number, so no cutoff "
                            "was applied: every target with a genetic or somatic score above "
                            "0 and no drug record is kept, and the ranking orders them by "
                            "max_genetic_somatic_score, strongest first."
                        ]
                    ),
                    "A target whose recorded direction of effect is a loss of function "
                    "raising risk (tumour-suppressor-like) is not an inhibitor opportunity "
                    "even without a drug; it is listed in "
                    "not_an_inhibition_opportunity_ids. A target with no recorded direction "
                    "is kept, with direction_of_effect 'unknown'.",
                    "No known drug means no drug record was found for the target in "
                    "the Open Targets known-drug data on the evaluated_on date; it "
                    "does not prove that no drug exists.",
                    "A target whose drug retrieval failed is unevaluable, not 'no drug'.",
                    "Evidence scores are Open Targets association scores, not "
                    "probabilities or evidence of efficacy.",
                ],
            },
            provides=["first_in_class_candidates"],
            total_count=len(evidence["targets"]),
            fetched_count=len(kept_rows),
            error="; ".join(f"{tid}: {msg}" for tid, msg in failed.items()) or None,
            elapsed_seconds=time.monotonic() - start,
        )


class RankOpportunitiesAdapter:
    """Order candidates by an explicit metric; tractability only adds warnings."""

    source = "local_analysis"

    def run(self, ctx: StepContext) -> StepResult:
        start = time.monotonic()
        if ctx.ranking is None:
            return error_result(
                ctx, self.source, start, "rank_opportunities needs a ranking spec"
            )
        candidates = ctx.board.get("first_in_class_candidates")
        if candidates is None or candidates.get("targets") is None:
            return error_result(
                ctx, self.source, start, "rank_opportunities needs first_in_class_candidates"
            )
        tractability = (ctx.board.get("tractability_evidence") or {}).get("by_target") or {}
        rows = []
        for row in candidates["targets"]:
            record = tractability.get(row["target_id"])
            warnings = []
            if record is None:
                bucket_count = modalities = None
                warnings.append(
                    "Tractability was not assessed for this target; missing is not "
                    "'not tractable'."
                )
            else:
                positives = [a for a in record["assessments"] if a["value"]]
                bucket_count = len(positives)
                modalities = sorted({a["modality"] for a in positives})
                if not positives:
                    warnings.append(
                        "No tractability bucket is assessed as true for this target."
                    )
            rows.append(
                {
                    **row,
                    "tractable_bucket_count": bucket_count,
                    "tractable_modalities": modalities,
                    "warnings": warnings,
                }
            )
        metrics = [ctx.ranking["primary_metric"], *(ctx.ranking.get("secondary_metrics") or [])]
        for metric in metrics:
            values = [row[metric] for row in rows if row.get(metric) is not None]
            if any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in values):
                return error_result(
                    ctx, self.source, start, f"ranking metric {metric!r} is not numeric"
                )
        try:
            ranked = rank_rows(
                rows,
                ctx.ranking["primary_metric"],
                ctx.ranking["direction"],
                ctx.ranking.get("secondary_metrics"),
            )
        except ValueError as exc:
            return error_result(ctx, self.source, start, str(exc))
        return StepResult(
            step_id=ctx.step_id,
            operation=ctx.operation,
            status="success" if ranked else "no_records",
            source=self.source,
            payload={
                "opportunities": ranked,
                "ranking_spec": ctx.ranking,
                "limitations": [
                    "The order reflects the chosen metric only; it is not a probability "
                    "of success.",
                    "Tractability is shown as warnings and does not change the order.",
                ],
            },
            provides=["opportunity_ranking"],
            total_count=len(ranked),
            fetched_count=len(ranked),
            elapsed_seconds=time.monotonic() - start,
        )


def _datatype_key(value: Any) -> str:
    return str(value).strip().lower().replace(" ", "_")


def _evidence_types_from_filters(filters: dict[str, Any]) -> set[str] | None:
    """The datatype ids a plan asks for, or None when it names none."""
    if "evidence_type" not in filters:
        return None
    condition = filters["evidence_type"]
    if isinstance(condition, dict):
        if set(condition) - {"in", "eq"}:
            raise ValueError("evidence_type filter supports only 'in' and 'eq'")
        condition = condition.get("in", condition.get("eq"))
    if condition is None:
        raise ValueError("evidence_type filter has no value")
    values = condition if isinstance(condition, list) else [condition]
    return {_datatype_key(value) for value in values}


class _PairEvidenceByTypeAdapter:
    """Datasource scores of disease-target pairs, grouped by evidence datatype."""

    source = "open_targets"
    capability = ""
    needs_type_filter = False

    def run(self, ctx: StepContext) -> StepResult:
        start = time.monotonic()
        pair_rows = association_rows(ctx.board)
        if not pair_rows:
            return error_result(
                ctx,
                self.source,
                start,
                f"{ctx.operation} needs disease_target_association data from an earlier step",
            )
        unsupported = sorted(set(ctx.filters) - {"evidence_type"})
        if unsupported:
            return error_result(
                ctx, self.source, start, f"unsupported filter(s): {unsupported}"
            )
        try:
            wanted = _evidence_types_from_filters(ctx.filters)
        except ValueError as exc:
            return error_result(ctx, self.source, start, str(exc))
        if self.needs_type_filter and not wanted:
            return error_result(
                ctx, self.source, start, f"{ctx.operation} needs an evidence_type filter"
            )
        try:
            types_by_datasource = {
                datasource: _datatype_key(datatype)
                for datasource, datatype in get_association_datasource_types().items()
            }
            targets_by_disease: dict[str, set[str]] = {}
            for row in pair_rows:
                targets_by_disease.setdefault(row["disease_id"], set()).add(row["target_id"])
            datatype_scores = {
                disease_id: get_disease_targets_datatype_scores(
                    disease_id, sorted(target_ids)
                )["by_target"]
                for disease_id, target_ids in targets_by_disease.items()
            }
        except OpenTargetsError as exc:
            return error_result(ctx, self.source, start, str(exc))

        pairs = []
        unknown_datasources: set[str] = set()
        for row in pair_rows:
            record = datatype_scores[row["disease_id"]].get(row["target_id"]) or {}
            scores = {
                _datatype_key(item["datatype_id"]): item["score"]
                for item in record.get("datatype_scores") or []
            }
            grouped: dict[str, list[dict]] = {}
            for item in row.get("datasource_scores") or []:
                datatype = types_by_datasource.get(item["datasource_id"])
                if datatype is None:
                    datatype = "unknown"
                    unknown_datasources.add(item["datasource_id"])
                grouped.setdefault(datatype, []).append(
                    {"datasource_id": item["datasource_id"], "score": item.get("score")}
                )
            names = sorted(wanted) if wanted else sorted(set(scores) | set(grouped))
            # Terms over every datasource of the pair, so a filtered view
            # still reports each type's share of the full score.
            terms = harmonic_contributions(row.get("datasource_scores") or [])
            for members in grouped.values():
                for member in members:
                    member["weight"] = datasource_weight(member["datasource_id"])
                    member["contribution"] = terms.get(member["datasource_id"])
            pairs.append(
                {
                    "disease_id": row["disease_id"],
                    "disease_name": row.get("disease_name"),
                    "target_id": row["target_id"],
                    "target_symbol": row.get("target_symbol"),
                    "overall_association_score": row.get("overall_association_score"),
                    "datatypes": [
                        {
                            "datatype_id": name,
                            "datatype_score": scores.get(name),
                            "weighted_contribution": (
                                sum(m["contribution"] or 0.0 for m in grouped[name])
                                if grouped.get(name) else None
                            ),
                            "datasources": grouped.get(name, []),
                        }
                        for name in names
                    ],
                }
            )
        limitations = [
            "Scores are Open Targets association scores per datatype and datasource; "
            "they are not probabilities, and evidence record counts are not scores.",
            "Raw evidence records are not downloaded in this step; only the "
            "clinical_precedence records fetched by the exact-pair step exist.",
            "A datatype with no score is missing in this source, not zero.",
        ]
        if unknown_datasources:
            limitations.append(
                "Datasources with no datatype in the metadata are grouped as "
                f"'unknown': {sorted(unknown_datasources)}."
            )
        has_score = any(
            entry["datatype_score"] is not None
            for pair in pairs
            for entry in pair["datatypes"]
        )
        return StepResult(
            step_id=ctx.step_id,
            operation=ctx.operation,
            status="success" if has_score else "no_records",
            source=self.source,
            payload={
                "pairs": pairs,
                "evidence_type_filter": sorted(wanted) if wanted else None,
                "limitations": limitations,
            },
            provides=[self.capability],
            total_count=len(pairs),
            fetched_count=len(pairs),
            elapsed_seconds=time.monotonic() - start,
        )


class RetrieveDatasourceEvidenceAdapter(_PairEvidenceByTypeAdapter):
    capability = "datasource_evidence"


class RetrieveEvidenceByTypeAdapter(_PairEvidenceByTypeAdapter):
    capability = "evidence_by_type"
    needs_type_filter = True


def _typed_evidence(ctx: StepContext) -> dict[str, Any] | None:
    """The typed evidence to compare: the narrowest evidence_type filter wins.

    retrieve_evidence_by_type carries a fixed filter of every type; a
    retrieve_datasource_evidence step filtered to the types a question names
    (CLDN18.2: three types) must not be overridden by it.
    """
    found = [
        data
        for data in (ctx.board.get("evidence_by_type"), ctx.board.get("datasource_evidence"))
        if data and data.get("pairs")
    ]
    if not found:
        return None
    filtered = [data for data in found if data.get("evidence_type_filter")]
    if filtered:
        return min(filtered, key=lambda data: len(data["evidence_type_filter"]))
    return found[0]


class CompareEvidenceTypesAdapter:
    """Rank the evidence types of each pair by their share of its score.

    「主要來自哪類證據」 is decided by weighted contribution (question set v1.6,
    main_evidence_rule): the sum of the type's terms in the association
    score's harmonic sum. That is the default and the datasource_contribution
    metric; datatype_score (or score) asks for Open Targets' own per-type
    score instead. Before 2026-11-25 every metric ranked datatype_score, which
    puts literature first for KRAS-PDAC (europepmc weighs 0.2).
    """

    source = "local_analysis"
    _METRICS = {"datatype_score", "datasource_contribution", "score"}

    def run(self, ctx: StepContext) -> StepResult:
        start = time.monotonic()
        data = _typed_evidence(ctx)
        if data is None:
            return error_result(
                ctx,
                self.source,
                start,
                "compare_evidence_types needs datasource_evidence or evidence_by_type",
            )
        direction = "descending"
        metric = "weighted_contribution"
        if ctx.ranking is not None:
            if ctx.ranking["primary_metric"] not in self._METRICS:
                return error_result(
                    ctx,
                    self.source,
                    start,
                    "compare_evidence_types ranks by datasource_contribution or "
                    f"datatype_score, not {ctx.ranking['primary_metric']!r}",
                )
            direction = ctx.ranking["direction"]
            if ctx.ranking["primary_metric"] in {"datatype_score", "score"}:
                metric = "datatype_score"
        results = []
        for pair in data["pairs"]:
            rows = [
                {
                    "datatype_id": entry["datatype_id"],
                    "datatype_score": entry["datatype_score"],
                    "weighted_contribution": entry.get("weighted_contribution"),
                    "datasource_count": len(entry["datasources"]),
                }
                for entry in pair["datatypes"]
            ]
            # A pair with no datasource scores has no shares; it falls back to
            # Open Targets' datatype score and says so in ranked_by.
            pair_metric = metric
            if pair_metric == "weighted_contribution" and not any(
                row["weighted_contribution"] is not None for row in rows
            ):
                pair_metric = "datatype_score"
            ranked = rank_rows(rows, pair_metric, direction) if rows else []
            scored = [row for row in ranked if row[pair_metric] is not None]
            results.append(
                {
                    "disease_id": pair["disease_id"],
                    "target_id": pair["target_id"],
                    "target_symbol": pair.get("target_symbol"),
                    "evidence_types": ranked,
                    "ranked_by": pair_metric,
                    "top_evidence_type": scored[0]["datatype_id"] if scored else None,
                    "top_is_tied": len(scored) > 1
                    and scored[0][pair_metric] == scored[1][pair_metric],
                }
            )
        return StepResult(
            step_id=ctx.step_id,
            operation=ctx.operation,
            status="success",
            source=self.source,
            payload={
                "pairs": results,
                "ranking_spec": ctx.ranking,
                "limitations": [
                    "weighted_contribution is the type's share of the association "
                    "score: the sum of its datasources' weight x score / rank^2 "
                    "terms (Open Targets 26.09 weights). The shares add up to the "
                    "score; Open Targets' own datatype_score does not.",
                    "An evidence type with no score is missing, not zero.",
                ],
            },
            provides=["evidence_type_comparison"],
            total_count=len(results),
            fetched_count=len(results),
            elapsed_seconds=time.monotonic() - start,
        )


class NormalizeComparisonDimensionsAdapter:
    """Put every target on the same evidence-type dimensions; gaps stay null."""

    source = "local_analysis"

    def run(self, ctx: StepContext) -> StepResult:
        start = time.monotonic()
        data = _typed_evidence(ctx)
        if data is None:
            return error_result(
                ctx,
                self.source,
                start,
                "normalize_comparison_dimensions needs evidence_by_type or datasource_evidence",
            )
        dimensions = sorted(
            {entry["datatype_id"] for pair in data["pairs"] for entry in pair["datatypes"]}
        )
        rows = []
        for pair in data["pairs"]:
            by_type = {entry["datatype_id"]: entry["datatype_score"] for entry in pair["datatypes"]}
            rows.append(
                {
                    "disease_id": pair["disease_id"],
                    "target_id": pair["target_id"],
                    "target_symbol": pair.get("target_symbol"),
                    "scores": {name: by_type.get(name) for name in dimensions},
                }
            )
        return StepResult(
            step_id=ctx.step_id,
            operation=ctx.operation,
            status="success" if rows else "no_records",
            source=self.source,
            payload={
                "dimensions": dimensions,
                "rows": rows,
                "limitations": [
                    "All scores are on the same 0-1 Open Targets scale, so no "
                    "denominator is applied.",
                    "A missing score stays null; it is never turned into zero.",
                ],
            },
            provides=["normalized_comparison"],
            total_count=len(rows),
            fetched_count=len(rows),
            elapsed_seconds=time.monotonic() - start,
        )


class CompareTargetsAdapter:
    """Side-by-side scores per evidence type; no combined score, no winner overall."""

    source = "local_analysis"

    def run(self, ctx: StepContext) -> StepResult:
        start = time.monotonic()
        data = ctx.board.get("normalized_comparison")
        if not data or not data.get("rows"):
            return error_result(
                ctx, self.source, start, "compare_targets needs normalized_comparison"
            )
        rows = data["rows"]
        disease_ids = {row["disease_id"] for row in rows}
        if len(disease_ids) != 1:
            return error_result(
                ctx,
                self.source,
                start,
                "compare_targets compares targets inside one disease, "
                f"got {sorted(str(d) for d in disease_ids)}",
            )
        if len({row["target_id"] for row in rows}) < 2:
            return error_result(
                ctx, self.source, start, "compare_targets needs at least two targets"
            )
        comparisons = []
        for name in data["dimensions"]:
            scores = {row["target_id"]: row["scores"].get(name) for row in rows}
            missing = [target_id for target_id, score in scores.items() if score is None]
            complete = not missing
            leader = None
            tied = False
            if complete:
                top = max(scores.values())
                leaders = [target_id for target_id, score in scores.items() if score == top]
                tied = len(leaders) > 1
                leader = None if tied else leaders[0]
            comparisons.append(
                {
                    "datatype_id": name,
                    "scores": scores,
                    "leader_target_id": leader,
                    "tied": tied,
                    "complete": complete,
                    "missing_target_ids": missing,
                }
            )
        has_score = any(
            score is not None for item in comparisons for score in item["scores"].values()
        )
        return StepResult(
            step_id=ctx.step_id,
            operation=ctx.operation,
            status="success" if has_score else "no_records",
            source=self.source,
            payload={
                "disease_id": next(iter(disease_ids)),
                "target_symbols": {row["target_id"]: row.get("target_symbol") for row in rows},
                "comparisons": comparisons,
                "limitations": [
                    "Scores are Open Targets datatype scores on one 0-1 scale; no "
                    "combined score is computed and no overall winner is named.",
                    "A leader is named only when every compared target has a score "
                    "for that evidence type; a missing score is not zero.",
                    "Equal scores are reported as tied, with no leader.",
                ],
            },
            provides=["target_comparison"],
            total_count=len(comparisons),
            fetched_count=len(comparisons),
            elapsed_seconds=time.monotonic() - start,
        )


CANCER_AREA_IDS = {"MONDO_0045024", "EFO_0000616"}
CANCER_AREA_NAMES = {"cancer or benign tumor", "neoplasm"}


def _is_cancer(areas: list[dict[str, Any]]) -> bool | None:
    """True/False from Open Targets therapeutic areas; None when none are listed."""
    if not areas:
        return None
    return any(
        area.get("id") in CANCER_AREA_IDS
        or str(area.get("name") or "").strip().lower() in CANCER_AREA_NAMES
        for area in areas
    )


def _flag(filters: dict[str, Any], name: str, default: bool) -> bool:
    if name not in filters:
        return default
    value = filters[name]
    if isinstance(value, dict):
        if set(value) - {"eq"}:
            raise ValueError(f"{name} filter supports only 'eq'")
        value = value.get("eq")
    if not isinstance(value, bool):
        raise ValueError(f"{name} filter must be true or false")
    return value


APPROVAL_FILTER = "approved_for_index_disease"


def _approval_filter(drugs: list[dict], disease_id: str, add_label_only: bool) -> tuple[list[dict], dict]:
    """Keep the drugs whose four-state answer for the disease is an approval.

    Each drug's indications are read across the disease's ontology with its
    reviewed approval scope, then a reviewed label row (product level) decides
    when there is one. unknown drugs are listed for confirmation, not kept.
    Raises OpenTargetsError when the lineage is unavailable.
    """
    lineage = get_disease_lineage(disease_id)
    scope = APPROVAL_SCOPES.get(disease_id)

    def judge(drug: dict) -> dict:
        info = get_drug_indications_by_id(drug["drug_id"])
        verdict = classify_indication(
            info["indications"], disease_id, lineage["ancestor_ids"],
            lineage["descendant_ids"], scope,
        )
        state = approval_state(
            drug["drug_id"], drug.get("drug_name"), disease_id, verdict, lineage["descendant_ids"]
        )
        return {
            **drug,
            "database_status": verdict["status"],
            "approval_state": state["approval_state"],
            "state_source": state["state_source"],
            "conditions": state["conditions"],
            "database_agrees": state["database_agrees"],
        }

    judged: list[dict] = []
    failed: dict[str, str] = {}
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [(drug, pool.submit(judge, drug)) for drug in drugs]
        for drug, future in futures:
            try:
                judged.append(future.result())
            except OpenTargetsError as exc:
                failed[drug["drug_id"]] = str(exc)
    kept = [d for d in judged if d["approval_state"] in APPROVED_STATES]
    listed = {d["drug_id"] for d in drugs}
    label_only = [
        {
            "drug_id": row.drug_id,
            "drug_name": row.drug_name,
            "approval_state": row.state if row.disease_id == disease_id else "approved_with_conditions",
            "products": list(row.products),
            "note": row.note,
        }
        for row in labels_for_disease(disease_id, lineage["descendant_ids"])
        if add_label_only and row.state in APPROVED_STATES and row.drug_id not in listed
    ]
    report = {
        "checked": len(judged),
        "kept": len(kept),
        "unknown": [
            {"drug_id": d["drug_id"], "drug_name": d.get("drug_name"), "database_status": d["database_status"]}
            for d in judged if d["approval_state"] == "unknown"
        ],
        "not_approved": [
            {"drug_id": d["drug_id"], "drug_name": d.get("drug_name"), "state_source": d["state_source"]}
            for d in judged if d["approval_state"] == "not_approved"
        ],
        "label_only_approved": label_only,
        "failed": failed,
    }
    return kept, report


class RetrieveDiseaseDrugsAdapter:
    """Drug records Open Targets holds for the resolved disease(s)."""

    source = "open_targets"

    def run(self, ctx: StepContext) -> StepResult:
        start = time.monotonic()
        unsupported = sorted(set(ctx.filters) - {APPROVAL_FILTER, "trial_status"})
        if unsupported:
            return error_result(
                ctx, self.source, start, f"unsupported filter(s): {unsupported}"
            )
        try:
            statuses = _filter_values(ctx.filters, "trial_status", upper=True)
        except ValueError as exc:
            return error_result(ctx, self.source, start, str(exc))
        diseases = _resolved_for_step(ctx, "disease", "resolved_disease")
        if not diseases:
            return error_result(
                ctx,
                self.source,
                start,
                "retrieve_disease_drugs needs at least one resolved disease",
            )
        named = _resolved_for_step(ctx, "drug", "resolved_drug")
        by_disease, failed = _collect_per_target(
            diseases,
            lambda disease: (
                get_disease_drug_records(disease["id"], with_trials=True)
                if statuses
                else get_disease_drug_records(disease["id"])
            ),
        )
        errors = "; ".join(f"{did}: {msg}" for did, msg in failed.items())
        if not by_disease:
            return error_result(ctx, self.source, start, errors)
        total = sum(found["total_drug_count"] for found in by_disease.values())
        fetched = sum(found["fetched_drug_count"] for found in by_disease.values())
        named_ids = {drug["id"] for drug in named}
        for found in by_disease.values():
            if named:
                kept = [d for d in found["drugs"] if d["drug_id"] in named_ids]
                present = {d["drug_id"] for d in kept}
                found["drugs"] = kept
                found["named_drugs_not_found"] = [
                    {"drug_id": d["id"], "drug_name": d.get("name") or ""}
                    for d in named
                    if d["id"] not in present
                ]
            else:
                found["named_drugs_not_found"] = []
        status_notes: list[str] = []
        if statuses:
            for found in by_disease.values():
                found["drugs"], found["trial_status_filter"] = _keep_drugs_in_trials(
                    found["drugs"], statuses
                )
            status_notes = [
                f"trial_status keeps a drug with at least one interventional trial for this "
                f"disease whose status is one of {sorted(statuses)} (Open Targets clinical "
                "reports); trial_status_filter.dropped counts the others.",
                "A clinical report does not say which arm a drug is in, so a drug given only "
                "as comparator or as background therapy in such a trial still counts.",
                "A drug whose trials for this disease have no recorded status is dropped "
                "(trial_status_filter.no_status), which is missing data, not a finished trial.",
            ]
        approval_notes: list[str] = []
        if ctx.filters.get(APPROVAL_FILTER):
            for disease_id, found in by_disease.items():
                try:
                    found["drugs"], found["approval_filter"] = _approval_filter(
                        found["drugs"], disease_id, add_label_only=not named
                    )
                except OpenTargetsError as exc:
                    return error_result(ctx, self.source, start, f"{disease_id}: {exc}")
                failed.update(found["approval_filter"]["failed"])
            errors = "; ".join(f"{did}: {msg}" for did, msg in failed.items())
            approval_notes = [
                "approved_for_index_disease keeps a drug whose four-state answer is approved "
                "or approved_with_conditions. A reviewed official label row (product level) "
                "decides first; otherwise the database status read across the disease's "
                "ontology and reviewed approval scope. Database approvals need official "
                "confirmation and are per molecule, not per product.",
                "approval_filter.unknown lists drugs the sources cannot settle (for example "
                "an approval only on a term that also covers other diseases); they are not "
                "kept, and not counted as unapproved.",
                "approval_filter.label_only_approved lists label-approved drugs missing from "
                "this database list (the database can lag an approval).",
            ]
        kept_count = sum(len(found["drugs"]) for found in by_disease.values())
        truncated = fetched < total
        if failed:
            status = "partial_error"
        elif kept_count == 0:
            status = "no_records"
        elif truncated:
            status = "partial_truncated"
        else:
            status = "success"
        return StepResult(
            step_id=ctx.step_id,
            operation=ctx.operation,
            status=status,
            source=self.source,
            payload={
                "by_disease": by_disease,
                "failed_diseases": failed,
                "limitations": [
                    "Only records filed under the exact disease id are listed; a drug "
                    "recorded under a broader or narrower disease term does not appear.",
                    "A named drug with no record here is not found in this source; that "
                    "is not evidence that it is unused or unapproved.",
                    "A stage is the Open Targets record for this drug and disease, not an "
                    "approval conclusion; approval needs an explicit source.",
                    *status_notes,
                    *approval_notes,
                ],
            },
            provides=["disease_drug_evidence"],
            total_count=total,
            fetched_count=fetched,
            truncated=truncated,
            error=errors or None,
            elapsed_seconds=time.monotonic() - start,
        )


# Trials that are not tests of a treatment in patients.
_NOT_INTERVENTIONAL = {"OBSERVATIONAL", "EXPANDED_ACCESS"}


def _keep_drugs_in_trials(drugs: list[dict], statuses: set[str]) -> tuple[list[dict], dict]:
    """The drugs with at least one interventional trial in one of the statuses;
    each kept drug says how many, and the trial list itself is dropped."""
    kept: list[dict] = []
    dropped = 0
    no_status: list[str] = []
    for drug in drugs:
        trials = [
            t for t in drug.get("trials") or []
            if (t.get("study_type") or "").upper() not in _NOT_INTERVENTIONAL
        ]
        matching = [t for t in trials if (t.get("status") or "").upper() in statuses]
        record = {k: v for k, v in drug.items() if k != "trials"}
        if matching:
            record["trials_in_status"] = len(matching)
            kept.append(record)
        else:
            dropped += 1
            if trials and not any(t.get("status") for t in trials):
                no_status.append(drug.get("drug_name") or drug["drug_id"])
    return kept, {
        "statuses": sorted(statuses),
        "kept": len(kept),
        "dropped": dropped,
        "no_status": no_status,
    }


def _targets_from_drugs(board: dict[str, Any]) -> list[dict[str, str]]:
    evidence = board.get("target_drug_evidence") or {}
    found: dict[str, dict[str, str]] = {}
    for record in (evidence.get("by_drug") or {}).values():
        for target in record.get("targets") or []:
            found.setdefault(
                target["target_id"],
                {
                    "id": target["target_id"],
                    "symbol": target.get("target_symbol") or "",
                    "name": target.get("target_name") or "",
                },
            )
    return list(found.values())


class RetrieveTargetCancersAdapter:
    """Cancers associated with each target; an association is not an indication."""

    source = "open_targets"
    default_top_n = 100
    _FILTERS = {"cancer_only", "exclude_index_disease", "top_n"}

    def run(self, ctx: StepContext) -> StepResult:
        start = time.monotonic()
        unsupported = sorted(set(ctx.filters) - self._FILTERS)
        if unsupported:
            return error_result(
                ctx, self.source, start, f"unsupported filter(s): {unsupported}"
            )
        try:
            cancer_only = _flag(ctx.filters, "cancer_only", True)
            exclude_index = _flag(ctx.filters, "exclude_index_disease", False)
        except ValueError as exc:
            return error_result(ctx, self.source, start, str(exc))
        top_n = ctx.filters.get("top_n", self.default_top_n)
        if isinstance(top_n, bool) or not isinstance(top_n, int) or not 1 <= top_n <= 100:
            return error_result(
                ctx, self.source, start, "top_n must be an integer between 1 and 100"
            )
        targets = (
            _resolved_for_step(ctx, "target", "resolved_target")
            or _targets_from_drugs(ctx.board)
            or _targets_for_step(ctx)
        )
        if not targets:
            return error_result(
                ctx,
                self.source,
                start,
                "retrieve_target_cancers needs resolved targets or drug targets",
            )
        index_ids: set[str] = set()
        index_disease_ids: list[str] = []
        if exclude_index:
            indexes = _resolved_for_step(ctx, "disease", "resolved_disease")
            if not indexes:
                return error_result(
                    ctx,
                    self.source,
                    start,
                    "exclude_index_disease needs a resolved disease",
                )
            try:
                for disease in indexes:
                    lineage = get_disease_lineage(disease["id"])
                    index_disease_ids.append(lineage["disease_id"])
                    index_ids |= {
                        lineage["disease_id"],
                        *lineage["ancestor_ids"],
                        *lineage["descendant_ids"],
                    }
            except OpenTargetsError as exc:
                return error_result(ctx, self.source, start, str(exc))
        fetched_by_target, failed = _collect_per_target(
            targets,
            lambda target: get_target_associated_diseases(target["id"], top_n=top_n),
        )
        errors = "; ".join(f"{tid}: {msg}" for tid, msg in failed.items())
        if not fetched_by_target:
            return error_result(ctx, self.source, start, errors)

        by_target = {}
        for target_id, found in fetched_by_target.items():
            kept, excluded, non_cancer, unclassified = [], 0, 0, 0
            for row in found["diseases"]:
                if row["disease_id"] in index_ids:
                    excluded += 1
                    continue
                flag = _is_cancer(row.get("therapeutic_areas") or [])
                if cancer_only:
                    if flag is None:
                        unclassified += 1
                        continue
                    if not flag:
                        non_cancer += 1
                        continue
                kept.append(
                    {
                        "disease_id": row["disease_id"],
                        "disease_name": row["disease_name"],
                        "overall_association_score": row["overall_association_score"],
                        "is_cancer": flag,
                    }
                )
            by_target[target_id] = {
                "target_id": target_id,
                "target_symbol": found["target_symbol"],
                "total_associated_disease_count": found["total_associated_disease_count"],
                "fetched_disease_count": found["returned_disease_count"],
                "diseases": kept,
                "non_cancer_count": non_cancer,
                "unclassified_count": unclassified,
                "excluded_index_count": excluded,
            }
        total = sum(e["total_associated_disease_count"] for e in by_target.values())
        fetched = sum(e["fetched_disease_count"] for e in by_target.values())
        kept_count = sum(len(e["diseases"]) for e in by_target.values())
        truncated = fetched < total
        limitations = [
            f"Only the top {top_n} associated diseases of each target were fetched, "
            "so lower-ranked diseases are not listed.",
            "An association is not a treatment indication; it does not show that a drug "
            "works or is approved in that disease.",
        ]
        if cancer_only:
            limitations.append(
                "Cancer follows the Open Targets therapeutic areas 'cancer or benign "
                "tumor' / 'neoplasm' (benign tumours included). Diseases with no "
                "therapeutic area are counted as unclassified and left out, not treated "
                "as non-cancer."
            )
        if exclude_index:
            limitations.append(
                "Index disease exclusion removes the disease together with its ancestors "
                "and descendants in the ontology."
            )
        if failed:
            status = "partial_error"
        elif kept_count == 0:
            status = "no_records"
        elif truncated:
            status = "partial_truncated"
        else:
            status = "success"
        return StepResult(
            step_id=ctx.step_id,
            operation=ctx.operation,
            status=status,
            source=self.source,
            payload={
                "by_target": by_target,
                "failed_targets": failed,
                "cancer_only": cancer_only,
                "index_disease_ids": index_disease_ids,
                "index_exclusion_term_count": len(index_ids),
                "truncated": truncated,
                "limitations": limitations,
            },
            provides=["target_cancer_evidence"],
            total_count=total,
            fetched_count=fetched,
            truncated=truncated,
            error=errors or None,
            elapsed_seconds=time.monotonic() - start,
        )


class JoinCrossIndicationPathsAdapter:
    """Chain index-disease drug -> target -> other disease. Paths are associations."""

    source = "local_analysis"

    def run(self, ctx: StepContext) -> StepResult:
        start = time.monotonic()
        disease_drugs = ctx.board.get("disease_drug_evidence")
        drug_targets = ctx.board.get("target_drug_evidence")
        target_cancers = ctx.board.get("target_cancer_evidence")
        missing = [
            name
            for name, data in (
                ("disease_drug_evidence", disease_drugs),
                ("target_drug_evidence", drug_targets),
                ("target_cancer_evidence", target_cancers),
            )
            if not data
        ]
        if missing:
            return error_result(
                ctx,
                self.source,
                start,
                f"join_cross_indication_paths needs {', '.join(missing)}",
            )
        by_drug = drug_targets.get("by_drug")
        if by_drug is None:
            return error_result(
                ctx,
                self.source,
                start,
                "join_cross_indication_paths needs drug-to-target data from retrieve_drug_targets",
            )
        cancers = target_cancers.get("by_target") or {}
        failed_targets = target_cancers.get("failed_targets") or {}
        incomplete = {
            f"drug:{drug_id}": message
            for drug_id, message in (drug_targets.get("failed_drugs") or {}).items()
        }
        records: dict[str, list[dict[str, Any]]] = {drug_id: [] for drug_id in by_drug}
        for disease_id, found in (disease_drugs.get("by_disease") or {}).items():
            listed = {d["drug_id"]: d for d in found.get("drugs") or []}
            for drug_id in by_drug:
                record = listed.get(drug_id)
                records[drug_id].append(
                    {
                        "disease_id": disease_id,
                        "disease_name": found.get("disease_name"),
                        "found_in_source": record is not None,
                        "max_clinical_stage": record["max_clinical_stage"] if record else None,
                    }
                )
        drugs, paths, groups = [], [], []
        for drug_id, drug in by_drug.items():
            drugs.append(
                {
                    "drug_id": drug_id,
                    "drug_name": drug.get("drug_name"),
                    "index_disease_records": records[drug_id],
                }
            )
            for target in drug.get("targets") or []:
                target_id = target["target_id"]
                found = cancers.get(target_id)
                if found is None:
                    incomplete.setdefault(
                        f"target:{target_id}",
                        failed_targets.get(target_id, "no disease data for this target"),
                    )
                    continue
                for disease in found["diseases"]:
                    paths.append(
                        {
                            "drug_id": drug_id,
                            "drug_name": drug.get("drug_name"),
                            "target_id": target_id,
                            "target_symbol": target.get("target_symbol"),
                            "disease_id": disease["disease_id"],
                            "disease_name": disease["disease_name"],
                            "overall_association_score": disease["overall_association_score"],
                        }
                    )
                groups.append(
                    {
                        "drug_id": drug_id,
                        "drug_name": drug.get("drug_name"),
                        "target_id": target_id,
                        "target_symbol": target.get("target_symbol"),
                        "other_disease_count": len(found["diseases"]),
                    }
                )
        truncated = bool(target_cancers.get("truncated"))
        if incomplete:
            status = "partial_error"
        elif not paths:
            status = "no_records"
        elif truncated:
            status = "partial_truncated"
        else:
            status = "success"
        return StepResult(
            step_id=ctx.step_id,
            operation=ctx.operation,
            status=status,
            source=self.source,
            payload={
                "drugs": drugs,
                "paths": paths,
                "groups": groups,
                "incomplete": incomplete,
                "limitations": [
                    "A path shows that a drug's target is associated with another "
                    "disease; it is not a treatment indication and not evidence that "
                    "the drug works or is approved there.",
                    "Paths are grouped by drug and target; the same disease reached "
                    "through different targets or drugs appears once per path.",
                    "Stages in index_disease_records are Open Targets records, not "
                    "approval conclusions; approval needs an explicit source.",
                ]
                + (
                    ["Each target's disease list is truncated to its top associations."]
                    if truncated
                    else []
                ),
            },
            provides=["cross_indication_paths"],
            total_count=len(paths),
            fetched_count=len(paths),
            truncated=truncated,
            error="; ".join(f"{k}: {v}" for k, v in incomplete.items()) or None,
            elapsed_seconds=time.monotonic() - start,
        )

KINASE_LABEL = "kinase"


def _kinase_flag(record: dict[str, Any] | None) -> bool | None:
    classes = (record or {}).get("classes") or []
    if not classes:
        return None
    return any(
        str(item.get("label") or "").strip().lower() == KINASE_LABEL for item in classes
    )


class ClassifyKinaseTargetsAdapter:
    """Label targets kinase / non-kinase from Open Targets protein-class annotations."""

    source = "open_targets"

    def run(self, ctx: StepContext) -> StepResult:
        start = time.monotonic()
        unsupported = sorted(set(ctx.filters) - {"target_family_kinase"})
        if unsupported:
            return error_result(
                ctx, self.source, start, f"unsupported filter(s): {unsupported}"
            )
        try:
            kinase_only = _flag(ctx.filters, "target_family_kinase", False)
        except ValueError as exc:
            return error_result(ctx, self.source, start, str(exc))
        explicit = _resolved_for_step(ctx, "target", "resolved_target")
        candidates = ctx.board.get("target_candidates") or {}
        if explicit:
            rows = [
                {
                    "target_id": t["id"],
                    "target_symbol": t.get("symbol") or "",
                    "target_name": t.get("name") or "",
                }
                for t in explicit
            ]
            candidates = {}
        elif candidates.get("targets"):
            rows = candidates["targets"]
        else:
            return error_result(
                ctx,
                self.source,
                start,
                "classify_kinase_targets needs resolved targets or target_candidates",
            )
        by_disease = candidates.get("by_disease") or {}
        ids = list(
            dict.fromkeys(
                [row["target_id"] for row in rows]
                + [
                    row["target_id"]
                    for found in by_disease.values()
                    for row in found.get("targets") or []
                ]
            )
        )
        try:
            found = get_target_classes(ids)
        except OpenTargetsError as exc:
            return error_result(ctx, self.source, start, str(exc))
        symbols = {row["target_id"]: row.get("target_symbol") or "" for row in rows}
        for found_disease in by_disease.values():
            for row in found_disease.get("targets") or []:
                symbols.setdefault(row["target_id"], row.get("target_symbol") or "")
        classification = {}
        for target_id in ids:
            record = found.get(target_id)
            classification[target_id] = {
                "target_id": target_id,
                "target_symbol": symbols.get(target_id)
                or (record or {}).get("target_symbol")
                or "",
                "is_kinase": _kinase_flag(record),
                "classes": [item["label"] for item in (record or {}).get("classes") or []],
            }

        def annotate(row_list: list[dict[str, Any]]) -> list[dict[str, Any]]:
            kept = []
            for row in row_list:
                flag = classification[row["target_id"]]["is_kinase"]
                if kinase_only and flag is not True:
                    continue
                kept.append({**row, "is_kinase": flag})
            return kept

        def tally(row_list: list[dict[str, Any]]) -> dict[str, int]:
            flags = [classification[row["target_id"]]["is_kinase"] for row in row_list]
            return {
                "kinase_count": flags.count(True),
                "non_kinase_count": flags.count(False),
                "unclassified_count": flags.count(None),
            }

        by_disease_out = {}
        for disease_id, found_disease in by_disease.items():
            listed = found_disease.get("targets") or []
            by_disease_out[disease_id] = {
                **found_disease,
                **tally(listed),
                "fetched_target_count_before_family_filter": len(listed),
                "targets": annotate(listed),
            }
        targets_out = annotate(rows)
        limitations = [
            "Family comes from Open Targets target-class annotations; a target counts "
            "as kinase when one of its classes is labelled 'Kinase'. A target with no "
            "class annotation is unclassified, not non-kinase.",
            *(candidates.get("limitations") or []),
        ]
        if kinase_only:
            limitations.append(
                "Only kinase targets are kept; non-kinase and unclassified targets are "
                "counted per disease but dropped from the lists."
            )
        payload = {
            "targets": targets_out,
            "by_disease": by_disease_out,
            "failed_diseases": candidates.get("failed_diseases") or {},
            "classification": classification,
            "kinase_only": kinase_only,
            "limitations": limitations,
        }
        for key in ("disease_id", "disease_name"):
            if key in candidates:
                payload[key] = candidates[key]
        return StepResult(
            step_id=ctx.step_id,
            operation=ctx.operation,
            status="success" if targets_out else "no_records",
            source=self.source,
            payload=payload,
            provides=["target_family_classification", "target_candidates"],
            total_count=len(ids),
            fetched_count=len(found),
            elapsed_seconds=time.monotonic() - start,
        )


def _stage_filter(filters: dict[str, Any]) -> set[str] | None:
    unsupported = sorted(set(filters) - {"max_clinical_stage"})
    if unsupported:
        raise ValueError(f"unsupported filter(s): {unsupported}")
    if "max_clinical_stage" not in filters:
        return None
    condition = filters["max_clinical_stage"]
    if isinstance(condition, dict):
        if set(condition) - {"in", "eq"}:
            raise ValueError("max_clinical_stage filter supports only 'in' and 'eq'")
        condition = condition.get("in", condition.get("eq"))
    if condition is None:
        raise ValueError("max_clinical_stage filter has no value")
    values = condition if isinstance(condition, list) else [condition]
    return {str(value) for value in values}


class DefineCoverageDenominatorsAdapter:
    """Fix the population, numerator and denominator before any rate is computed."""

    source = "local_analysis"

    def run(self, ctx: StepContext) -> StepResult:
        start = time.monotonic()
        try:
            stages = _stage_filter(ctx.filters)
        except ValueError as exc:
            return error_result(ctx, self.source, start, str(exc))
        candidates = ctx.board.get("target_candidates") or {}
        classification = candidates.get("classification")
        by_disease = candidates.get("by_disease")
        if not classification or not by_disease:
            return error_result(
                ctx,
                self.source,
                start,
                "define_coverage_denominators needs classified targets per disease "
                "(classify_kinase_targets after discover_targets_per_disease)",
            )
        evidence = ctx.board.get("target_drug_evidence") or {}
        by_target = evidence.get("by_target")
        if by_target is None:
            return error_result(
                ctx,
                self.source,
                start,
                "define_coverage_denominators needs target_drug_evidence from retrieve_target_drugs",
            )
        failed_targets = evidence.get("failed_targets") or {}
        groups = {}
        for disease_id, found in by_disease.items():
            population = list(
                dict.fromkeys(
                    row["target_id"]
                    for row in found.get("targets") or []
                    if (classification.get(row["target_id"]) or {}).get("is_kinase") is True
                )
            )
            numerator, denominator, unevaluable = [], [], []
            for target_id in population:
                record = by_target.get(target_id)
                if target_id in failed_targets or record is None:
                    unevaluable.append(target_id)
                    continue
                qualifying = [
                    drug
                    for drug in record.get("drugs") or []
                    if stages is None or drug.get("max_clinical_stage") in stages
                ]
                if qualifying:
                    denominator.append(target_id)
                    numerator.append(target_id)
                elif stages is not None and record.get("fetched_drug_count", 0) < record.get(
                    "total_drug_count", 0
                ):
                    unevaluable.append(target_id)
                else:
                    denominator.append(target_id)
            fetched = found.get(
                "returned_target_count",
                found.get("fetched_target_count_before_family_filter", 0),
            )
            groups[disease_id] = {
                "disease_id": disease_id,
                "disease_name": found.get("disease_name") or "",
                "denominator_target_ids": denominator,
                "numerator_target_ids": numerator,
                "unevaluable_target_ids": unevaluable,
                "denominator_count": len(denominator),
                "numerator_count": len(numerator),
                "fetched_target_count": fetched,
                "total_associated_target_count": found.get(
                    "total_associated_target_count", fetched
                ),
            }
        failed_diseases = candidates.get("failed_diseases") or {}
        truncated = any(
            group["fetched_target_count"] < group["total_associated_target_count"]
            for group in groups.values()
        )
        any_unevaluable = any(group["unevaluable_target_ids"] for group in groups.values())
        if failed_diseases or any_unevaluable:
            status = "partial_error"
        elif not any(group["denominator_count"] for group in groups.values()):
            status = "no_records"
        elif truncated:
            status = "partial_truncated"
        else:
            status = "success"
        stage_text = (
            f"whose max_clinical_stage is one of {sorted(stages)}"
            if stages
            else "at any clinical stage"
        )
        return StepResult(
            step_id=ctx.step_id,
            operation=ctx.operation,
            status=status,
            source=self.source,
            payload={
                "definition": {
                    "population": "targets labelled kinase among the associated targets "
                    "fetched for each disease",
                    "numerator": "population targets with at least one Open Targets drug "
                    f"or clinical-candidate record {stage_text}",
                    "scope": "any indication: coverage describes the target, not the disease",
                    "unevaluable": "population targets whose drug retrieval failed, or was "
                    "truncated without a qualifying record; left out of the denominator",
                    "max_clinical_stage_filter": sorted(stages) if stages else None,
                },
                "by_disease": groups,
                "aggregation_spec": ctx.aggregation,
                "failed_diseases": failed_diseases,
                "truncated": truncated,
                "limitations": [
                    "The denominator covers only the associated targets fetched for each "
                    "disease (see fetched_target_count versus total_associated_target_count), "
                    "not every target of the disease.",
                    "A target with no drug record counts as not covered only when its drug "
                    "retrieval succeeded; a failed retrieval is unevaluable.",
                    "A stage is the Open Targets record, not an approval conclusion.",
                ],
            },
            provides=["coverage_definition"],
            total_count=sum(g["total_associated_target_count"] for g in groups.values()),
            fetched_count=sum(g["fetched_target_count"] for g in groups.values()),
            truncated=truncated,
            error="; ".join(f"{d}: {m}" for d, m in failed_diseases.items()) or None,
            elapsed_seconds=time.monotonic() - start,
        )


class CalculateCoverageRatesAdapter:
    """Divide the defined numerator by the defined denominator; nothing else changes."""

    source = "local_analysis"

    def run(self, ctx: StepContext) -> StepResult:
        start = time.monotonic()
        if ctx.filters:
            return error_result(
                ctx, self.source, start, f"unsupported filter(s): {sorted(ctx.filters)}"
            )
        data = ctx.board.get("coverage_definition")
        if not data or not data.get("by_disease"):
            return error_result(
                ctx, self.source, start, "calculate_coverage_rates needs coverage_definition"
            )
        rates = []
        for disease_id, group in data["by_disease"].items():
            denominator = group["denominator_count"]
            numerator = group["numerator_count"]
            rates.append(
                {
                    "disease_id": disease_id,
                    "disease_name": group.get("disease_name") or "",
                    "numerator": numerator,
                    "denominator": denominator,
                    "rate": numerator / denominator if denominator else None,
                    "unevaluable_count": len(group["unevaluable_target_ids"]),
                }
            )
        failed_diseases = data.get("failed_diseases") or {}
        truncated = bool(data.get("truncated"))
        has_rate = any(item["rate"] is not None for item in rates)
        if failed_diseases:
            status = "partial_error"
        elif not has_rate:
            status = "no_records"
        elif truncated:
            status = "partial_truncated"
        else:
            status = "success"
        return StepResult(
            step_id=ctx.step_id,
            operation=ctx.operation,
            status=status,
            source=self.source,
            payload={
                "definition": data["definition"],
                "rates": rates,
                "failed_diseases": failed_diseases,
                "truncated": truncated,
                "limitations": [
                    "A rate is computed only from the defined numerator and denominator; "
                    "an empty denominator gives no rate (null), never zero.",
                    "Rates are fractions of targets, not of patients or drugs.",
                ],
            },
            provides=["coverage_rates"],
            total_count=len(rates),
            fetched_count=len(rates),
            truncated=truncated,
            elapsed_seconds=time.monotonic() - start,
        )


class CompareDiseaseRatesAdapter:
    """Side-by-side coverage rates under one definition; no significance test."""

    source = "local_analysis"

    def run(self, ctx: StepContext) -> StepResult:
        start = time.monotonic()
        if ctx.filters:
            return error_result(
                ctx, self.source, start, f"unsupported filter(s): {sorted(ctx.filters)}"
            )
        data = ctx.board.get("coverage_rates")
        if not data or not data.get("rates"):
            return error_result(
                ctx, self.source, start, "compare_disease_rates needs coverage_rates"
            )
        rates = data["rates"]
        if len(rates) < 2:
            return error_result(
                ctx,
                self.source,
                start,
                "compare_disease_rates needs rates for at least two diseases",
            )
        differences = []
        for index, first in enumerate(rates):
            for second in rates[index + 1 :]:
                both = first["rate"] is not None and second["rate"] is not None
                differences.append(
                    {
                        "disease_a_id": first["disease_id"],
                        "disease_a_name": first.get("disease_name") or "",
                        "disease_b_id": second["disease_id"],
                        "disease_b_name": second.get("disease_name") or "",
                        "rate_difference": first["rate"] - second["rate"] if both else None,
                    }
                )
        failed_diseases = data.get("failed_diseases") or {}
        truncated = bool(data.get("truncated"))
        comparable = all(item["rate"] is not None for item in rates)
        if failed_diseases:
            status = "partial_error"
        elif not any(d["rate_difference"] is not None for d in differences):
            status = "no_records"
        elif truncated:
            status = "partial_truncated"
        else:
            status = "success"
        return StepResult(
            step_id=ctx.step_id,
            operation=ctx.operation,
            status=status,
            source=self.source,
            payload={
                "definition": data["definition"],
                "rates": [dict(item) for item in rates],
                "differences": differences,
                "comparable": comparable,
                "failed_diseases": failed_diseases,
                "limitations": [
                    "All rates use one population, numerator and denominator definition. "
                    "rate_difference is the first disease minus the second.",
                    "No significance test is run; rates on small denominators are unstable, "
                    "so read them together with numerator and denominator.",
                    "A disease without a rate has no comparable value; it is not zero.",
                ],
            },
            provides=["disease_rate_comparison"],
            total_count=len(differences),
            fetched_count=len(differences),
            truncated=truncated,
            elapsed_seconds=time.monotonic() - start,
        )

_VARIANT_MENTION = re.compile(
    r"^\s*(?P<gene>[A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)*?)\s*[\s:_(\-]\s*"
    r"(?P<variant>(?:p\.)?[A-Za-z]{1,3}\d{1,5}[A-Za-z*]{1,3})\)?\s*$"
)


def _split_variant(mention: str) -> tuple[str, str, str] | None:
    """'KRAS G12C' -> ('KRAS', 'G12C', 'G12C'); None when no variant is named."""
    match = _VARIANT_MENTION.match(mention)
    if match is None:
        return None
    written = match.group("variant")
    bare = written[2:] if written.startswith("p.") else written
    return match.group("gene"), written, bare


class ResolveTargetVariantsAdapter:
    """Resolve the gene of each 'GENE VARIANT' mention and keep the variant beside it."""

    source = "open_targets"

    def run(self, ctx: StepContext) -> StepResult:
        start = time.monotonic()
        named = {
            ref: entity
            for ref, entity in ctx.entities.items()
            if entity.get("entity_type") == "target"
        }
        if not named:
            return error_result(ctx, self.source, start, "no target entity in this step")
        resolved: dict[str, dict] = {}
        try:
            for ref, entity in named.items():
                parsed = _split_variant(entity["mention"])
                if parsed is None:
                    return error_result(
                        ctx,
                        self.source,
                        start,
                        f"{entity['mention']!r} names no variant; "
                        "resolve_target_variants needs a mention like 'KRAS G12C'",
                    )
                gene, written, label = parsed
                resolved[ref] = {
                    **resolve_mention(
                        gene, "target", entity.get("entity_id"), resolver=resolve_entity
                    ),
                    "entity_type": "target",
                    "mention": entity["mention"],
                    "variant": label,
                    "variant_as_written": written,
                    "variant_evidence_scope": "gene_level_only",
                }
        except OpenTargetsError as exc:
            return error_result(ctx, self.source, start, str(exc))
        return StepResult(
            step_id=ctx.step_id,
            operation=ctx.operation,
            status="success",
            source=self.source,
            payload=resolved,
            provides=["resolved_target", "resolved_target_variants"],
            total_count=len(resolved),
            fetched_count=len(resolved),
            elapsed_seconds=time.monotonic() - start,
        )


def _filter_values(
    filters: dict[str, Any], name: str, *, upper: bool = False, lower: bool = False
) -> set[str] | None:
    if name not in filters:
        return None
    condition = filters[name]
    if isinstance(condition, dict):
        if set(condition) - {"in", "eq"}:
            raise ValueError(f"{name} filter supports only 'in' and 'eq'")
        condition = condition.get("in", condition.get("eq"))
    if condition is None:
        raise ValueError(f"{name} filter has no value")
    values = condition if isinstance(condition, list) else [condition]
    cleaned = {str(value).strip() for value in values}
    if upper:
        cleaned = {value.upper() for value in cleaned}
    if lower:
        cleaned = {value.lower() for value in cleaned}
    return cleaned


class RetrieveSafetyEvidenceAdapter:
    """Known target safety liabilities, quoted with their source."""

    source = "open_targets"

    def run(self, ctx: StepContext) -> StepResult:
        start = time.monotonic()
        unsupported = sorted(set(ctx.filters) - {"safety_evidence"})
        if unsupported:
            return error_result(
                ctx, self.source, start, f"unsupported filter(s): {unsupported}"
            )
        try:
            wanted = _flag(ctx.filters, "safety_evidence", True)
        except ValueError as exc:
            return error_result(ctx, self.source, start, str(exc))
        if not wanted:
            return error_result(
                ctx, self.source, start, "safety_evidence filter can only be true here"
            )
        targets = _targets_for_step(ctx)
        if not targets:
            return error_result(
                ctx, self.source, start, "retrieve_safety_evidence needs at least one resolved target"
            )
        by_target, failed = _collect_per_target(
            targets, lambda target: get_target_safety_liabilities(target["id"])
        )
        errors = "; ".join(f"{tid}: {msg}" for tid, msg in failed.items())
        if not by_target:
            return error_result(ctx, self.source, start, errors)
        total = sum(entry["event_count"] for entry in by_target.values())
        if failed:
            status = "partial_error"
        else:
            status = "success" if total else "no_records"
        return StepResult(
            step_id=ctx.step_id,
            operation=ctx.operation,
            status=status,
            source=self.source,
            payload={
                "by_target": by_target,
                "failed_targets": failed,
                "limitations": [
                    "Safety liabilities are curated target-level records; a target with no "
                    "record has no evidence here, which is not evidence of safety.",
                    "An event is a reported effect; it does not measure risk or frequency.",
                    "Each event keeps its datasource, literature and URL; text is quoted, "
                    "not re-interpreted.",
                ],
            },
            provides=["safety_evidence"],
            total_count=total,
            fetched_count=total,
            error=errors or None,
            elapsed_seconds=time.monotonic() - start,
        )


WITHDRAWAL_SOURCE_NOTE = (
    "A market withdrawal is a drug taken off the market, read from the drug's own "
    "Open Targets warnings (ChEMBL withdrawn records: country, year, toxicity class, "
    "reason). It is separate from trial terminations, which stop one trial. A drug "
    "without such a record is not shown never to have been withdrawn."
)


def withdrawal_check(checked: int, withdrawn: list[dict]) -> str:
    """One line saying how many of the drugs were looked at for a market
    withdrawal and which have one, so that none found reads as checked."""
    if not withdrawn:
        return f"{checked} drugs checked; none has a market withdrawal record"
    names = ", ".join(sorted(w["drug_name"] or w["drug_id"] for w in withdrawn))
    return f"{checked} drugs checked; {len(withdrawn)} withdrawn from the market: {names}"


class RetrieveTrialTerminationsAdapter:
    """Stopped trials linked to the target's drugs, with the recorded reason:
    TERMINATED by default, or the statuses the step's trial_status names."""

    source = "open_targets"
    default_statuses = ("TERMINATED",)

    def run(self, ctx: StepContext) -> StepResult:
        start = time.monotonic()
        unsupported = sorted(set(ctx.filters) - {"trial_status"})
        if unsupported:
            return error_result(
                ctx, self.source, start, f"unsupported filter(s): {unsupported}"
            )
        try:
            statuses = _filter_values(ctx.filters, "trial_status", upper=True) or set(
                self.default_statuses
            )
        except ValueError as exc:
            return error_result(ctx, self.source, start, str(exc))
        targets = _targets_for_step(ctx)
        if not targets:
            return error_result(
                ctx, self.source, start, "retrieve_trial_terminations needs at least one resolved target"
            )
        fetched_by_target, failed = _collect_per_target(
            targets, lambda target: get_target_clinical_reports(target["id"])
        )
        errors = "; ".join(f"{tid}: {msg}" for tid, msg in failed.items())
        if not fetched_by_target:
            return error_result(ctx, self.source, start, errors)
        by_target = {}
        truncated = False
        checked: set[str] = set()
        withdrawn: dict[str, dict] = {}
        for target_id, found in fetched_by_target.items():
            drug_ids = found.get("drug_ids_checked_for_withdrawal") or []
            checked.update(drug_ids)
            for item in found.get("market_withdrawals") or []:
                entry = withdrawn.setdefault(item["drug_id"], {**item, "target_symbols": []})
                if found["target_symbol"] not in entry["target_symbols"]:
                    entry["target_symbols"].append(found["target_symbol"])
            terminations = []
            for report in found["reports"]:
                if str(report.get("overall_status") or "").upper() not in statuses:
                    continue
                reason = report.get("why_stopped")
                terminations.append({**report, "reason_recorded": bool(reason and reason.strip())})
            by_target[target_id] = {
                "target_id": target_id,
                "target_symbol": found["target_symbol"],
                "total_drug_row_count": found["total_drug_row_count"],
                "fetched_drug_row_count": found["fetched_drug_row_count"],
                "report_count_scanned": len(found["reports"]),
                "terminated_count": len(terminations),
                "without_reason_count": sum(1 for t in terminations if not t["reason_recorded"]),
                "terminations": terminations,
                "drugs_checked_for_withdrawal": len(drug_ids),
                "market_withdrawal_count": len(found.get("market_withdrawals") or []),
            }
            truncated = truncated or (
                found["fetched_drug_row_count"] < found["total_drug_row_count"]
            )
        kept = sum(entry["terminated_count"] for entry in by_target.values())
        if failed:
            status = "partial_error"
        elif not kept and not withdrawn:
            status = "no_records"
        elif truncated:
            status = "partial_truncated"
        else:
            status = "success"
        return StepResult(
            step_id=ctx.step_id,
            operation=ctx.operation,
            status=status,
            source=self.source,
            payload={
                "market_withdrawal_check": withdrawal_check(len(checked), list(withdrawn.values())),
                "market_withdrawals": sorted(
                    withdrawn.values(), key=lambda w: (w["drug_name"], w["drug_id"])
                ),
                "by_target": by_target,
                "failed_targets": failed,
                "status_filter": sorted(statuses),
                "truncated": truncated,
                "limitations": [
                    WITHDRAWAL_SOURCE_NOTE,
                    "Reports come from Open Targets clinical-report records; each report "
                    "names its own source, provider and URL. ClinicalTrials.gov is not "
                    "queried directly.",
                    "A termination reason is quoted exactly as recorded (why_stopped); "
                    "reason_recorded is false when none exists and no reason is inferred. "
                    "stop_reason_categories are Open Targets' own grouping of that text.",
                    "Only reports linked to a drug or clinical candidate of the target are "
                    "covered; finding none is not proof that no trial was terminated.",
                    "Only trials whose status is in status_filter are kept (TERMINATED "
                    "unless the step names others, such as WITHDRAWN or SUSPENDED); a "
                    "WITHDRAWN trial was stopped before enrolling and is not a drug "
                    "withdrawn from the market.",
                ],
            },
            provides=["trial_termination_evidence"],
            total_count=kept,
            fetched_count=kept,
            truncated=truncated,
            error=errors or None,
            elapsed_seconds=time.monotonic() - start,
        )


# Tissues named per source in highest_tissues.
HIGHEST_TISSUES_SHOWN = 5


def highest_tissues(symbol: str, groups: dict[str, dict]) -> list[dict]:
    """Where a target is most expressed, read at a glance: for every
    tissue-level group (one source, data type and unit, never merged), its
    first tissues in the group's order, each as "tissue (median unit)".
    Cell-type groups stay in groups."""
    summary = []
    for group in groups.values():
        if group.get("level") != "tissue":
            continue
        summary.append({
            "target_symbol": symbol,
            "source": f"{group['datasource_id']} {group['datatype_id']} ({group['unit']})",
            "tissues": [
                f"{row.get('tissue_name')} ({row.get('median'):.4g} {group['unit']})"
                if isinstance(row.get("median"), (int, float))
                else f"{row.get('tissue_name')} (no median)"
                for row in group["top"][:HIGHEST_TISSUES_SHOWN]
            ],
        })
    return summary


class RetrieveNormalTissueExpressionAdapter:
    """Baseline (normal tissue) expression, grouped by source and unit, never merged."""

    source = "open_targets"
    default_top_n = 10
    _METRICS = {"expression_by_tissue", "median_expression", "median"}

    def run(self, ctx: StepContext) -> StepResult:
        start = time.monotonic()
        unsupported = sorted(set(ctx.filters) - {"top_n", "tissue", "normal_tissue"})
        if unsupported:
            return error_result(
                ctx, self.source, start, f"unsupported filter(s): {unsupported}"
            )
        try:
            normal = _flag(ctx.filters, "normal_tissue", True)
            tissues = _filter_values(ctx.filters, "tissue", lower=True)
        except ValueError as exc:
            return error_result(ctx, self.source, start, str(exc))
        if not normal:
            return error_result(
                ctx, self.source, start, "only baseline (normal tissue) expression is supported"
            )
        top_n = ctx.filters.get("top_n", self.default_top_n)
        if isinstance(top_n, bool) or not isinstance(top_n, int) or not 1 <= top_n <= 100:
            return error_result(
                ctx, self.source, start, "top_n must be an integer between 1 and 100"
            )
        direction = "descending"
        if ctx.ranking is not None:
            if ctx.ranking["primary_metric"] not in self._METRICS:
                return error_result(
                    ctx,
                    self.source,
                    start,
                    "retrieve_normal_tissue_expression ranks by median expression only, "
                    f"not {ctx.ranking['primary_metric']!r}",
                )
            if ctx.ranking.get("secondary_metrics"):
                return error_result(
                    ctx, self.source, start, "secondary ranking metrics are not supported"
                )
            direction = ctx.ranking["direction"]
        targets = _targets_for_step(ctx)
        if not targets:
            return error_result(
                ctx,
                self.source,
                start,
                "retrieve_normal_tissue_expression needs at least one resolved target",
            )
        fetched_by_target, failed = _collect_per_target(
            targets, lambda target: get_target_baseline_expression(target["id"])
        )
        errors = "; ".join(f"{tid}: {msg}" for tid, msg in failed.items())
        if not fetched_by_target:
            return error_result(ctx, self.source, start, errors)
        by_target = {}
        truncated = False
        for target_id, found in fetched_by_target.items():
            grouped: dict[str, list[dict[str, Any]]] = {}
            tissue_index: dict[str, list[dict[str, Any]]] = {}
            for row in found["rows"]:
                if tissues is not None and not (
                    str(row.get("tissue_name") or "").lower() in tissues
                    or str(row.get("tissue_id") or "").lower() in tissues
                ):
                    continue
                level = "cell_type" if row.get("celltype_name") else "tissue"
                key = f"{row['datasource_id']}|{row['datatype_id']}|{row['unit']}|{level}"
                grouped.setdefault(key, []).append(row)
                if level == "tissue" and row.get("tissue_id"):
                    tissue_index.setdefault(row["tissue_id"], []).append(
                        {
                            "datasource_id": row["datasource_id"],
                            "datatype_id": row["datatype_id"],
                            "unit": row["unit"],
                            "median": row["median"],
                        }
                    )
            groups = {}
            for key, rows in grouped.items():
                ranked = rank_rows(rows, "median", direction)
                groups[key] = {
                    "datasource_id": rows[0]["datasource_id"],
                    "datatype_id": rows[0]["datatype_id"],
                    "unit": rows[0]["unit"],
                    "level": key.rsplit("|", 1)[1],
                    "row_count": len(rows),
                    "top": ranked[:top_n],
                }
            by_target[target_id] = {
                "target_id": target_id,
                "target_symbol": found["target_symbol"],
                "total_row_count": found["total_row_count"],
                "fetched_row_count": found["fetched_row_count"],
                "groups": groups,
                "tissue_index": tissue_index,
            }
            truncated = truncated or found["fetched_row_count"] < found["total_row_count"]
        has_rows = any(entry["groups"] for entry in by_target.values())
        if failed:
            status = "partial_error"
        elif not has_rows:
            status = "no_records"
        elif truncated:
            status = "partial_truncated"
        else:
            status = "success"
        return StepResult(
            step_id=ctx.step_id,
            operation=ctx.operation,
            status=status,
            source=self.source,
            payload={
                "highest_tissues": [
                    line
                    for entry in by_target.values()
                    for line in highest_tissues(entry["target_symbol"], entry["groups"])
                ],
                "by_target": by_target,
                "failed_targets": failed,
                "ranking_spec": ctx.ranking,
                "truncated": truncated,
                "limitations": [
                    "Expression is not toxicity: high expression in a tissue does not show "
                    "a safety risk.",
                    "Each datasource, datatype and unit is its own group; values from "
                    "different groups are never compared or merged.",
                    "Tissues are ranked by median expression inside a group; a missing "
                    "median stays missing and is listed last, never zero.",
                    "Key findings should be confirmed in a specialized expression source "
                    "(for example GTEx or the Human Protein Atlas) before they are relied on.",
                ],
            },
            provides=["normal_tissue_expression"],
            total_count=sum(e["total_row_count"] for e in by_target.values()),
            fetched_count=sum(e["fetched_row_count"] for e in by_target.values()),
            truncated=truncated,
            error=errors or None,
            elapsed_seconds=time.monotonic() - start,
        )


class IntegrateSafetyAndExpressionAdapter:
    """Lay safety events, terminations and tissue expression side by side; facts only."""

    source = "local_analysis"
    _SOURCES = ("safety_evidence", "trial_termination_evidence", "normal_tissue_expression")

    def run(self, ctx: StepContext) -> StepResult:
        start = time.monotonic()
        if ctx.filters:
            return error_result(
                ctx, self.source, start, f"unsupported filter(s): {sorted(ctx.filters)}"
            )
        data = {name: ctx.board.get(name) for name in self._SOURCES}
        present = [name for name in self._SOURCES if data[name]]
        if not present:
            return error_result(
                ctx,
                self.source,
                start,
                "integrate_safety_and_expression needs safety_evidence, "
                "trial_termination_evidence or normal_tissue_expression",
            )
        by = {name: (data[name] or {}).get("by_target") or {} for name in self._SOURCES}
        target_ids = list(dict.fromkeys(tid for name in present for tid in by[name]))
        targets_out = []
        for target_id in target_ids:
            symbol = next(
                (
                    by[name][target_id].get("target_symbol")
                    for name in present
                    if target_id in by[name] and by[name][target_id].get("target_symbol")
                ),
                "",
            )
            expression = by["normal_tissue_expression"].get(target_id)
            index = expression["tissue_index"] if expression else None
            safety = by["safety_evidence"].get(target_id)
            risks = None
            if safety is not None:
                risks = []
                for event in safety["events"]:
                    tissues = []
                    for sample in event.get("biosamples") or []:
                        tissue_id = sample.get("tissue_id")
                        tissues.append(
                            {
                                "tissue_id": tissue_id,
                                "tissue_label": sample.get("tissue_label"),
                                "cell_label": sample.get("cell_label"),
                                "expression": (
                                    None
                                    if index is None or not tissue_id
                                    else index.get(tissue_id, [])
                                ),
                            }
                        )
                    risks.append(
                        {
                            "event": event.get("event"),
                            "event_id": event.get("event_id"),
                            "datasource": event.get("datasource"),
                            "literature": event.get("literature"),
                            "url": event.get("url"),
                            "effects": event.get("effects"),
                            "tissues": tissues,
                        }
                    )
            terminated = by["trial_termination_evidence"].get(target_id)
            targets_out.append(
                {
                    "target_id": target_id,
                    "target_symbol": symbol,
                    "risks": risks,
                    "terminations": terminated["terminations"] if terminated else None,
                    "expression_groups": expression["groups"] if expression else None,
                }
            )
        failed_targets = {name: data[name].get("failed_targets") or {} for name in present}
        truncated = any(bool(data[name].get("truncated")) for name in present)
        has_content = any(
            item["risks"] or item["terminations"] or item["expression_groups"]
            for item in targets_out
        )
        if any(failed_targets.values()):
            status = "partial_error"
        elif not has_content:
            status = "no_records"
        elif truncated:
            status = "partial_truncated"
        else:
            status = "success"
        return StepResult(
            step_id=ctx.step_id,
            operation=ctx.operation,
            status=status,
            source=self.source,
            payload={
                "targets": targets_out,
                "sources_present": present,
                "sources_missing": [name for name in self._SOURCES if name not in present],
                "failed_targets": failed_targets,
                "truncated": truncated,
                "limitations": [
                    "This step lists facts side by side and draws no risk conclusion; "
                    "expression is not toxicity and a termination reason is only what the "
                    "report states.",
                    "In risks[].tissues[].expression, null means expression for that tissue "
                    "is unavailable (not retrieved, or the event names no tissue id) and an "
                    "empty list means no expression row carries the same tissue id; neither "
                    "means zero expression.",
                    "A safety event with no tissue id cannot be matched to expression data.",
                ],
            },
            provides=["safety_expression_integration"],
            total_count=len(targets_out),
            fetched_count=len(targets_out),
            truncated=truncated,
            elapsed_seconds=time.monotonic() - start,
        )