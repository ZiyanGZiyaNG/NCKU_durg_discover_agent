"""Helpers shared by the adapter modules."""

from __future__ import annotations

import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from execution.contracts import StepContext, StepResult
from query_opentargets import OpenTargetsError


def _resolved_for_step(
    ctx: StepContext, entity_type: str, capability: str
) -> list[dict]:
    on_board = ctx.board.get(capability, {})
    named = [
        ref
        for ref, entity in ctx.entities.items()
        if entity.get("entity_type") == entity_type
    ]
    if not named:
        return [
            entity
            for entity in on_board.values()
            if entity.get("entity_type", entity_type) == entity_type
        ]
    return [on_board[ref] for ref in named if ref in on_board]


# Capabilities whose payload lists drugs, in the order a step without its own
# drug list falls back on them.
DRUG_LISTS = ("target_drug_evidence", "disease_drug_evidence", "intervention_evidence")


def listed_drugs(payload: Any) -> list[dict]:
    """The drugs a drug-list payload names, first appearance first: the drug
    records under by_target or by_disease (drug_id, drug_name), or the drugs
    trial interventions were resolved to (id, name)."""
    drugs: dict[str, dict] = {}
    if not isinstance(payload, dict):
        return []
    for group in ("by_target", "by_disease"):
        for record in (payload.get(group) or {}).values():
            for drug in (record or {}).get("drugs") or []:
                if isinstance(drug, dict) and drug.get("drug_id"):
                    drugs.setdefault(
                        drug["drug_id"], {"id": drug["drug_id"], "name": drug.get("drug_name") or ""}
                    )
    if "by_target" not in payload and "by_disease" not in payload:
        for drug in payload.get("drugs") or []:
            if isinstance(drug, dict) and drug.get("id"):
                drugs.setdefault(drug["id"], {"id": drug["id"], "name": drug.get("name") or ""})
    return list(drugs.values())


def _drugs_for_step(ctx: StepContext) -> list[dict]:
    """The drugs a per-drug step works on: the resolved drug entities, else the
    drugs of the drug list the plan connects to this step, however the plan
    reached them (a target's drugs, a disease's drugs, trial interventions),
    else the first drug list on the board."""
    explicit = _resolved_for_step(ctx, "drug", "resolved_drug")
    if explicit:
        return explicit
    lists = [ctx.board.get(capability) for capability in DRUG_LISTS]
    lists = [payload for payload in lists if payload]
    inputs = list(ctx.inputs.values())
    connected = [p for p in lists if any(p is item or p == item for item in inputs)]
    for payload in connected or lists:
        drugs = listed_drugs(payload)
        if drugs:
            return drugs
    return []


def _targets_for_step(ctx: StepContext) -> list[dict]:
    explicit = _resolved_for_step(ctx, "target", "resolved_target")
    if explicit:
        return explicit
    candidates = ctx.board.get("target_candidates") or {}
    return [
        {
            "id": target["target_id"],
            "symbol": target["target_symbol"],
            "name": target["target_name"],
        }
        for target in candidates.get("targets", [])
    ]


# Per-item source calls run this many at a time.
FETCH_WORKERS = 8


def _collect_per_target(
    targets: list[dict], fetch: Callable[[dict], dict], workers: int = FETCH_WORKERS
) -> tuple[dict[str, dict], dict[str, str]]:
    """fetch(item) for each item, keyed by its id in input order; an
    OpenTargetsError is recorded per item. workers > 1 fetches in parallel."""
    by_target: dict[str, dict] = {}
    failed_targets: dict[str, str] = {}
    if workers > 1 and len(targets) > 1:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [(target, pool.submit(fetch, target)) for target in targets]
            for target, future in futures:
                try:
                    by_target[target["id"]] = future.result()
                except OpenTargetsError as exc:
                    failed_targets[target["id"]] = str(exc)
        return by_target, failed_targets
    for target in targets:
        try:
            by_target[target["id"]] = fetch(target)
        except OpenTargetsError as exc:
            failed_targets[target["id"]] = str(exc)
    return by_target, failed_targets


def error_result(
    ctx: StepContext, source: str, start: float, message: str
) -> StepResult:
    return StepResult(
        step_id=ctx.step_id,
        operation=ctx.operation,
        status="error",
        source=source,
        error=message,
        elapsed_seconds=time.monotonic() - start,
    )


def association_rows(board: dict[str, Any]) -> list[dict[str, Any]]:
    """Flatten the disease-target association data on the board into one list
    of rows (one per disease-target pair), whichever step produced it."""

    assoc = board.get("disease_target_association") or {}
    rows: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()

    def add(row: dict[str, Any]) -> None:
        key = (row.get("disease_id") or "", row.get("target_id") or "")
        if not key[1] or key in seen:
            return
        seen.add(key)
        rows.append(row)

    for pair in assoc.get("pairs") or []:
        add(dict(pair))
    if assoc.get("target_id") and assoc.get("disease_id") and "datasource_scores" in assoc:
        add(
            {
                key: assoc.get(key)
                for key in (
                    "disease_id",
                    "disease_name",
                    "target_id",
                    "target_symbol",
                    "target_name",
                    "overall_association_score",
                    "datasource_scores",
                )
            }
        )
    by_disease = assoc.get("by_disease")
    if by_disease:
        sources = [(found.get("disease_id"), found) for found in by_disease.values()]
    elif assoc.get("targets"):
        sources = [(assoc.get("disease_id"), assoc)]
    else:
        sources = []
    for disease_id, found in sources:
        for target in found.get("targets") or []:
            add(
                {
                    "disease_id": disease_id,
                    "disease_name": found.get("disease_name"),
                    "target_id": target.get("target_id"),
                    "target_symbol": target.get("target_symbol"),
                    "target_name": target.get("target_name"),
                    "rank": target.get("rank"),
                    "overall_association_score": target.get("overall_association_score"),
                    "datasource_scores": target.get("datasource_scores") or [],
                }
            )
    return rows



def variant_payload(targets: list[dict[str, Any]]) -> dict[str, Any]:
    """{"variant_context": ...} when any target was named with a variant, else {}."""
    requested = [
        {
            "target_id": target["id"],
            "target_symbol": target.get("symbol") or "",
            "variant": target["variant"],
        }
        for target in targets
        if target.get("variant")
    ]
    if not requested:
        return {}
    return {
        "variant_context": {
            "requested_variants": requested,
            "evidence_scope": "gene_level_only",
            "statement": (
                "Open Targets holds drug and mechanism records per target, not per variant. "
                "These results describe the target as a whole and do not show that a drug "
                "acts on the named variant."
            ),
        }
    }

ASSOCIATION_SCOPES = ("direct", "indirect")


def association_scope(ctx: StepContext, default: str) -> str:
    """The association scope a step asks for (filters.association_scope)."""
    scope = ctx.filters.get("association_scope", default)
    if scope not in ASSOCIATION_SCOPES:
        raise ValueError(f"association_scope must be one of {ASSOCIATION_SCOPES}, got {scope!r}")
    return scope


# How many top targets a disease's target list takes when the question states
# no number: the targets themselves as the answer, or a pool that later steps
# filter, join or count (ten would leave them a small sample).
ANSWER_TOP_N = 10
POOL_TOP_N = 50

# Threshold fields that read an Open Targets association score, and the
# scores to read in order so every target that can pass is fetched: a target
# passes max_genetic_somatic_score >= x when either of its scores does.
FLOOR_SCORES = {
    "overall_association_score": ("score",),
    "max_genetic_somatic_score": ("genetic_association", "somatic_mutation"),
    "genetic_evidence_score": ("genetic_association",),
    "somatic_evidence_score": ("somatic_mutation",),
}


def default_top_n(ctx: StepContext) -> int:
    """The number of top targets to fetch when the plan sets none."""
    return POOL_TOP_N if ctx.downstream_filters else ANSWER_TOP_N


def score_floors(downstream_filters: dict[str, dict]) -> dict[str, dict[str, float]] | None:
    """Score id -> the loosest lower bound later steps put on it ({"gt": 0.6} or
    {"gte": 0.5}), or None when no later step sets one."""
    bounds: dict[str, list] = {}
    for filters in downstream_filters.values():
        for field, condition in filters.items():
            if field not in FLOOR_SCORES or not isinstance(condition, dict):
                continue
            for op in ("gte", "gt"):
                value = condition.get(op)
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    for score_id in FLOOR_SCORES[field]:
                        bounds.setdefault(score_id, []).append((value, op != "gte", op))
    if not bounds:
        return None
    floors = {}
    for score_id, found in bounds.items():
        value, _, op = min(found)
        floors[score_id] = {op: value}
    return floors
