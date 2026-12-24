"""Slot planner: the model fills a small table, Python assembles the Plan.

The model answers only what needs language understanding:

* entities - what the question names and its type;
* paths    - which entity types the question walks through (disease -> target);
* ranking, checks, evidence - conditions the question states explicitly.

Everything else in a ``QueryManifestV2`` (step IDs, ``depends_on``, inputs,
outputs, sources, safeguards) is filled from ``OPERATION_TABLE`` and its path
index, so the planner and the executor always read the same names.
"""

from __future__ import annotations

import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter
from typing import Any, Callable, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from planner_acceptance import (
    ANALYSIS_INDEX,
    ATTRIBUTE_INDEX,
    CHECK_INDEX,
    CLASSIFY_INDEX,
    COMBINE_INDEX,
    COUNT_FIELDS,
    DEFAULT_HOPS,
    DEFAULT_PRODUCERS,
    FILTER_MEANINGS,
    FILTER_RULES,
    FILTER_SAFEGUARDS,
    FILTER_STEPS,
    FILTER_VALUES,
    HOP_INDEX,
    OPERATION_TABLE,
    PER_ENTITY_HOPS,
    RANK_INDEX,
    RESOLVE_INDEX,
    RANKING_KEY_EQUIVALENCES,
    PlanAcceptanceResult,
    PlannerAcceptanceCase,
    evaluate_plan,
)
from operation_rules import (
    _METRIC_REQUIREMENTS,
    OperationRuleEvaluation,
    _grounding_text,
    evaluate_operation_rules,
    mention_is_grounded,
)
from schemas import (
    PlannedEntityV2,
    QueryCharacteristicsV2,
    QueryManifestV2,
    ResearchPlanStepV2,
    StepInputRef,
)
from query_opentargets import (
    OpenTargetsError,
    _normalized_entity_name,
    exact_name_matches,
    mention_variants,
    search_entity_candidates,
)


# clinical_trial: trial records, 「臨床」 in the table; only a path walks to them.
SlotEntityType = Literal["disease", "target", "drug", "clinical_trial"]
# Filters and evidence may also be about the association edge itself.
SlotRowType = Literal["disease", "target", "drug", "clinical_trial", "association"]
# A count's groups are rows too (drug categories are mechanism rows).
SlotRankType = Literal["disease", "target", "drug", "clinical_trial", "mechanism"]


# Steps that fetch association scores, and steps that order them. Listing
# scores side by side (compare_association_evidence after an intersection) is
# not an ordering: with direct scores KRAS and TP53 drop out of PDAC's top
# targets, because their PDAC evidence is filed on subtypes (26.09).
ASSOCIATION_STEPS = frozenset({
    "discover_targets", "discover_targets_per_disease", "retrieve_associated_diseases",
})
SCORE_COMPARISONS = frozenset({"compare_disease_rank"})
ASSOCIATION_METRIC = "overall_association_score"


class SlotEntity(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mention: str = Field(min_length=1)
    type: Literal["disease", "target", "drug", "mechanism", "tissue"]
    variants: list[str] = Field(default_factory=list)
    # Other names the question uses for the same entity ("胰臟癌 ... PDAC").
    aliases: list[str] = Field(default_factory=list)
    # The name to look the entity up by in Open Targets, whose search is
    # English. Only the lookup reads it; the label comparison ignores it.
    english_name: str = ""
    # "context": named to scope the question (a family, pathway or tissue
    # group); it is recorded but not resolved or walked.
    role: Literal["named", "context"] = "named"

    @model_validator(mode="after")
    def only_context_can_be_mechanism_or_tissue(self) -> "SlotEntity":
        if self.type in {"mechanism", "tissue"} and self.role != "context":
            raise ValueError(f"{self.type} entities are context: set role to context")
        return self


class SlotPath(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start: str = Field(min_length=1)
    types: list[SlotEntityType] = Field(min_length=2)
    # Named entities on a middle node, e.g. "PDAC drugs (such as erlotinib)".
    via: list[str] = Field(default_factory=list)
    # A named entity the path ends at: the one edge between start and end.
    end: str | None = None


class SlotRanking(BaseModel):
    model_config = ConfigDict(extra="forbid")

    on_type: SlotRankType
    metric: str = Field(min_length=1)
    direction: Literal["descending", "ascending"] = "descending"


class SlotCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: str = Field(min_length=1)
    entity: str = Field(min_length=1)


class SlotEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid")

    attribute: str = Field(min_length=1)
    of_type: SlotRowType


class SlotFilter(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    on_type: SlotRowType
    value: Any = True


class SlotClassify(BaseModel):
    """Sort rows of on_type into categories by a reviewed rule."""

    model_config = ConfigDict(extra="forbid")

    on_type: SlotRowType
    rule: str = Field(min_length=1)


class SlotCount(BaseModel):
    """Count rows of on_type per value of one field."""

    model_config = ConfigDict(extra="forbid")

    on_type: SlotRowType
    by: str = Field(min_length=1)


class SlotAnalysis(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)


class SlotCombine(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: str = Field(min_length=1)
    paths: list[int] = Field(min_length=1)  # indexes into QuerySlots.paths


class QuerySlots(BaseModel):
    """The small table the model fills; nothing in it is a Plan field."""

    model_config = ConfigDict(extra="forbid")

    entities: list[SlotEntity] = Field(min_length=1)
    paths: list[SlotPath] = Field(default_factory=list)
    combine: list[SlotCombine] = Field(default_factory=list)
    filters: list[SlotFilter] = Field(default_factory=list)
    ranking: list[SlotRanking] = Field(default_factory=list)
    checks: list[SlotCheck] = Field(default_factory=list)
    evidence: list[SlotEvidence] = Field(default_factory=list)
    classify: list[SlotClassify] = Field(default_factory=list)
    count: list[SlotCount] = Field(default_factory=list)
    analyses: list[SlotAnalysis] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def drop_empty_unknown_fields(cls, value: Any) -> Any:
        # An empty extra list ("filters": []) carries no claim; a non-empty one
        # is a condition this table cannot express yet and must stay an error.
        if isinstance(value, dict):
            return {
                key: item
                for key, item in value.items()
                if key in cls.model_fields or item not in (None, [], {}, "")
            }
        return value


class SlotError(ValueError):
    """The table is inconsistent with the question or the operation table."""

    def __init__(self, problems: list[str]) -> None:
        self.problems = problems
        super().__init__("; ".join(problems))


def _norm(text: str) -> str:
    return unicodedata.normalize("NFKC", text).strip().casefold()


def _find_entity(slots: QuerySlots, mention: str) -> int | None:
    """Index of the entity a path/check names: exact, else unique containment."""
    wanted = _norm(mention)
    for index, entity in enumerate(slots.entities):
        if wanted in {_norm(name) for name in [entity.mention, *entity.aliases]}:
            return index
    contained = [
        index
        for index, entity in enumerate(slots.entities)
        if wanted in _norm(entity.mention) or _norm(entity.mention) in wanted
    ]
    return contained[0] if len(contained) == 1 else None


def _merge_groups(slots: QuerySlots) -> list[list[int]]:
    """Paths of the same shape from different named entities.

    Their results must live in one per-entity step: two separate steps would
    publish the same capability and the second would overwrite the first.
    """
    by_shape: dict[tuple, list[int]] = {}
    for position, path in enumerate(slots.paths):
        end = _find_entity(slots, path.end) if path.end else None
        by_shape.setdefault((tuple(path.types), end), []).append(position)
    groups = []
    for members in by_shape.values():
        starts = {_find_entity(slots, slots.paths[i].start) for i in members}
        if len(starts - {None}) >= 2:
            groups.append(members)
    return groups


_THRESHOLD_OPERATORS = {"gt", "gte", "lt", "lte"}
# Stated thresholds the adapters apply themselves (no filter step).
_THRESHOLD_FILTERS = {"max_genetic_somatic_score"}


def _is_threshold(value: Any) -> bool:
    return (
        isinstance(value, dict)
        and bool(value)
        and set(value) <= _THRESHOLD_OPERATORS
        and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in value.values())
    )


def _relation(path: SlotPath) -> str:
    """Relation of a path's first hop: "exact" for an edge to a named end."""
    if path.end:
        return "exact"
    operation = DEFAULT_HOPS.get((path.types[0], path.types[1]))
    return OPERATION_TABLE[operation].path_role.name if operation else "default"


def _group_resolver(path: SlotPath) -> tuple[str, str]:
    return (path.types[-1], "pairs") if path.end else (path.types[0], "many")


def _join_shapes() -> list[tuple[str, ...]]:
    return sorted(shape for kind, shape in COMBINE_INDEX if kind == "join_path")


def _join_advice(slots: QuerySlots, path: SlotPath) -> str | None:
    """How a path join_path cannot join becomes one it can: one path that
    starts earlier, at another named entity, with the starts of every path of
    this shape in its via (one path per entity loses all but one of them).
    None when the table names no entity to start from, so no join can keep
    the path's links."""
    types = tuple(path.types)
    middle = list(dict.fromkeys(
        name for alike in slots.paths if tuple(alike.types) == types
        for name in [alike.start, *alike.via]
    ))
    taken = {_find_entity(slots, name) for name in middle}
    for shape in _join_shapes():
        extra = len(shape) - len(types)
        if extra <= 0 or shape[extra:] != types:
            continue
        starts = [
            entity.mention for index, entity in enumerate(slots.entities)
            if entity.type == shape[0] and index not in taken
        ]
        if starts:
            at = repr(starts[0]) if len(starts) == 1 else f"one of {starts}"
            via = repr(middle[0]) if len(middle) == 1 else f"all of {middle}"
            return (
                f"make one path that starts at {at} and walks {' -> '.join(shape)}, "
                f"list {via} in its via, and add combine join_path for it"
            )
    return None


def validate_slots(question: str, slots: QuerySlots) -> list[str]:
    """Deterministic checks on the small table; each problem names one row."""

    problems: list[str] = []
    grounded_question = _grounding_text(question)
    mentions = [_norm(entity.mention) for entity in slots.entities]
    if len(set(mentions)) != len(mentions):
        problems.append("entities: the same mention is listed twice")
    for entity in slots.entities:
        for name in [entity.mention, *entity.aliases]:
            if not mention_is_grounded(name, grounded_question):
                problems.append(
                    f"entities: {name!r} is not written in the question; "
                    "copy the mention exactly"
                )
        if entity.variants and entity.type != "target":
            problems.append(f"entities: only targets have variants ({entity.mention!r})")
        for variant in entity.variants:
            if _grounding_text(variant) not in grounded_question:
                problems.append(
                    f"entities: variant {variant!r} of {entity.mention!r} is not "
                    "written in the question"
                )
        variant_key = "variant" if entity.variants else "default"
        if entity.role == "named" and (entity.type, variant_key) not in RESOLVE_INDEX:
            problems.append(
                f"entities: no resolver for {entity.type} ({variant_key})"
            )

    used: set[int] = set()
    reached: set[str] = set()
    starts: set[str] = set()
    for path in slots.paths:
        index = _find_entity(slots, path.start)
        if index is None:
            problems.append(f"paths: start {path.start!r} is not one of the entities")
            continue
        used.add(index)
        entity = slots.entities[index]
        starts.add(entity.type)
        if path.types[0] != entity.type:
            problems.append(
                f"paths: path from {path.start!r} must begin with {entity.type!r}, "
                f"not {path.types[0]!r}"
            )
        for before, after in zip(path.types, path.types[1:]):
            if (before, after) not in DEFAULT_HOPS:
                problems.append(f"paths: no operation walks {before} -> {after}")
            reached.add(after)
        if path.end:
            end_index = _find_entity(slots, path.end)
            if end_index is None:
                problems.append(f"paths: end {path.end!r} is not one of the entities")
            else:
                used.add(end_index)
                end_type = slots.entities[end_index].type
                if len(path.types) != 2 or path.types[-1] != end_type:
                    problems.append(
                        f"paths: a path ending at {path.end!r} is one hop ending at {end_type!r}"
                    )
                elif (path.types[0], end_type, "exact") not in HOP_INDEX:
                    problems.append(
                        f"paths: no operation reads the edge {path.types[0]} -> {end_type}"
                    )
                elif (end_type, "pair") not in RESOLVE_INDEX:
                    problems.append(f"paths: no resolver for a {path.types[0]}-{end_type} pair")
        middle = set(path.types[1:-1])
        via_types = set()
        for name in path.via:
            via_index = _find_entity(slots, name)
            if via_index is None:
                problems.append(f"paths: via {name!r} is not one of the entities")
                continue
            used.add(via_index)
            via_types.add(slots.entities[via_index].type)
            if slots.entities[via_index].type not in middle:
                problems.append(
                    f"paths: via {name!r} is a {slots.entities[via_index].type}, "
                    "not a middle node of the path"
                )
        for via_type in via_types:
            if (entity.type, f"with_{via_type}s") not in RESOLVE_INDEX:
                problems.append(
                    f"paths: no resolver for a {entity.type} together with {via_type}s"
                )

    for group in _merge_groups(slots):
        types = slots.paths[group[0]].types
        shape = " -> ".join(types)
        names = [slots.paths[i].start for i in group]
        # The usual cause: named drugs (or targets) that pick out part of a
        # path from another named entity were written as starts, not as via.
        via_hint = (
            "; if they are the middle of a path from another named entity, "
            "start the path at that entity and list them in via"
        )
        if len(types) != 2:
            problems.append(
                f"paths: {names} all walk {shape}; only a single hop can keep "
                "several entities apart in one step" + via_hint
            )
        elif (*types, _relation(slots.paths[group[0]])) not in PER_ENTITY_HOPS:
            problems.append(
                f"paths: {names} all walk {shape}, and no operation keeps their "
                "results apart, so they would overwrite each other" + via_hint
            )
        elif _group_resolver(slots.paths[group[0]]) not in RESOLVE_INDEX:
            problems.append(f"paths: no resolver for several {types[0]} entities")
        for i in group:
            index = _find_entity(slots, slots.paths[i].start)
            if index is not None and slots.entities[index].variants:
                problems.append(
                    f"paths: {slots.paths[i].start!r} has variants and cannot be "
                    "merged with other entities"
                )

    # What each row type carries, so a ranking metric is checked against the
    # rows it orders rather than against the plan as a whole.
    carried: dict[str, set[str]] = {}
    for path in slots.paths:
        for before, after in zip(path.types, path.types[1:]):
            operation = DEFAULT_HOPS.get((before, after))
            if operation:
                carried.setdefault(after, set()).update(OPERATION_TABLE[operation].provides)
    for item in slots.evidence:
        operation = ATTRIBUTE_INDEX.get((item.of_type, item.attribute))
        if operation:
            carried.setdefault(item.of_type, set()).update(OPERATION_TABLE[operation].provides)

    combine_kinds = {name for name, _ in COMBINE_INDEX}
    for combine in slots.combine:
        if any(i < 0 or i >= len(slots.paths) for i in combine.paths):
            problems.append(
                f"combine: path index {combine.paths} is outside paths "
                f"(0 to {len(slots.paths) - 1})"
            )
        elif combine.kind not in combine_kinds:
            hint = (
                f"; {combine.kind} is an analysis: put it in analyses"
                if combine.kind in ANALYSIS_INDEX else ""
            )
            problems.append(f"combine: unknown kind {combine.kind!r}{hint}")
        elif combine.kind == "join_path":
            if len(combine.paths) != 1:
                problems.append("combine: join_path joins exactly one path")
                continue
            types = slots.paths[combine.paths[0]].types
            if ("join_path", tuple(types)) not in COMBINE_INDEX:
                shapes = "; ".join(" -> ".join(shape) for shape in _join_shapes())
                advice = _join_advice(slots, slots.paths[combine.paths[0]])
                problem = (
                    f"combine: no operation joins {' -> '.join(types)} (join_path "
                    f"joins only {shapes}); {advice or 'remove this join_path'}"
                )
                if problem not in problems:
                    problems.append(problem)
                continue
            # A joined row keeps the evidence of every edge on its path.
            for before, after in zip(types, types[1:]):
                carried.setdefault(types[-1], set()).update(
                    OPERATION_TABLE[DEFAULT_HOPS[(before, after)]].provides
                )
        else:
            shapes = {tuple(slots.paths[i].types) for i in combine.paths}
            starts = {_find_entity(slots, slots.paths[i].start) for i in combine.paths}
            if len(combine.paths) < 2 or len(starts) != len(combine.paths):
                problems.append(
                    f"combine: {combine.kind} needs paths from at least two different entities"
                )
            elif len(shapes) != 1:
                problems.append(f"combine: {combine.kind} needs paths of the same shape")
            elif (combine.kind, next(iter(shapes))) not in COMBINE_INDEX:
                problems.append(
                    f"combine: no operation does {combine.kind} over "
                    f"{' -> '.join(next(iter(shapes)))}"
                )

    edges = any(path.end for path in slots.paths)
    for item in slots.filters:
        if item.name not in FILTER_MEANINGS:
            problems.append(f"filters: {item.name!r} is not a filter the table supports")
        elif item.on_type not in reached and not (item.on_type == "association" and edges):
            problems.append(
                f"filters: no path reaches {item.on_type!r} rows to filter"
                + (" (a path's start entity is not one of its rows)"
                   if item.on_type != "association" else "")
            )
        rule = FILTER_RULES.get(item.name)
        if rule is not None:
            if item.on_type not in FILTER_STEPS:
                problems.append(
                    f"filters: {item.on_type} rows have no filter step; {item.name} "
                    f"filters {' or '.join(sorted(FILTER_STEPS))} rows (on_type)"
                )
            if "condition" in rule:
                if item.value is not True:
                    problems.append(f"filters: {item.name} takes value true")
            elif not _is_threshold(item.value):
                problems.append(
                    f'filters: {item.name} needs a threshold such as {{"gt": 0.7}}, '
                    f"not {item.value!r}"
                )
        elif item.name in _THRESHOLD_FILTERS and not _is_threshold(item.value):
            problems.append(
                f'filters: {item.name} needs a threshold such as {{"gte": 0.5}}, '
                f"not {item.value!r}"
            )
        allowed = FILTER_VALUES.get(item.name)
        if allowed is not None:
            values = item.value if isinstance(item.value, list) else [item.value]
            unknown = [v for v in values if v not in allowed]
            if unknown or not values:
                problems.append(
                    f"filters: {item.name} values {unknown or values} are not among {allowed}"
                )
    for analysis in slots.analyses:
        if analysis.name not in ANALYSIS_INDEX:
            problems.append(f"analyses: {analysis.name!r} is not an analysis the table has")

    # Records an evidence attribute fetched and a classification sorted are
    # rows a count can group, like rows a path reaches.
    classified: set[str] = set()
    for item in slots.classify:
        if (item.on_type, item.rule) not in CLASSIFY_INDEX:
            rules = sorted(rule for row_type, rule in CLASSIFY_INDEX if row_type == item.on_type)
            problems.append(
                f"classify: {item.rule!r} is not a rule for {item.on_type} rows"
                + (f"; one of {rules}" if rules else "")
            )
        elif not _classify_fed(slots, item.on_type, item.rule, reached):
            feeders = _classify_feeders(question, item.on_type, item.rule, reached | starts)
            problems.append(
                f"classify: no path reaches {item.on_type!r} rows to classify, and no "
                "evidence in the table fetches them"
                + (
                    "; to sort them, add the evidence that fetches them, one of "
                    + ", ".join(
                        f'{{"attribute": "{attribute}", "of_type": "{of_type}"}}'
                        for of_type, attribute in feeders
                    )
                    if feeders else ""
                )
            )
        elif item.on_type not in reached:
            classified.add(item.on_type)
    for item in slots.count:
        operation = COUNT_FIELDS.get((item.on_type, item.by))
        if operation is None:
            fields = sorted(field for row_type, field in COUNT_FIELDS if row_type == item.on_type)
            problems.append(
                f"count: {item.on_type} rows cannot be counted by {item.by!r}"
                + (f"; one of {fields}" if fields else "")
            )
            continue
        if item.on_type not in reached | classified:
            problems.append(f"count: no path reaches {item.on_type!r} rows to count")
        # The groups are rows of their own, which a ranking can order.
        groups = OPERATION_TABLE[operation].path_role.object_type
        reached.add(groups)
        carried.setdefault(groups, set()).update(OPERATION_TABLE[operation].provides)

    for ranking in slots.ranking:
        if ranking.on_type not in reached:
            problems.append(
                f"ranking: no path reaches {ranking.on_type!r} rows to rank"
            )
        if (ranking.on_type, "default") not in RANK_INDEX:
            problems.append(f"ranking: {ranking.on_type!r} rows cannot be ranked")
        if ranking.metric not in _METRIC_REQUIREMENTS:
            problems.append(f"ranking: {ranking.metric!r} is not a reviewed metric")
        elif (
            ranking.on_type in reached
            and _METRIC_REQUIREMENTS[ranking.metric] not in carried.get(ranking.on_type, set())
        ):
            need = _METRIC_REQUIREMENTS[ranking.metric]
            # Advise a join only where one exists and one of its edges gives the
            # metric; advice the table cannot follow only sends it back and forth.
            joinable = any(
                path.types[-1] == ranking.on_type
                and ("join_path", tuple(path.types)) in COMBINE_INDEX
                and any(
                    need in OPERATION_TABLE[DEFAULT_HOPS[(before, after)]].provides
                    for before, after in zip(path.types, path.types[1:])
                    if (before, after) in DEFAULT_HOPS
                )
                for path in slots.paths
            )
            if joinable:
                problems.append(
                    f"ranking: {ranking.on_type} rows do not carry {ranking.metric}; it "
                    "comes from an earlier hop, so the path must be joined (combine join_path)"
                )
            else:
                holders = sorted(t for t, caps in carried.items() if need in caps)
                problems.append(
                    f"ranking: {ranking.on_type} rows do not carry {ranking.metric}, and no "
                    "join_path brings it to them; "
                    + (
                        f"rank the rows that carry it ({', '.join(holders)}) or remove this ranking"
                        if holders else "remove this ranking"
                    )
                )

    for check in slots.checks:
        index = _find_entity(slots, check.entity)
        if index is None:
            problems.append(f"checks: {check.entity!r} is not one of the entities")
            continue
        used.add(index)
        entity_type = slots.entities[index].type
        if (entity_type, check.kind) not in CHECK_INDEX:
            problems.append(
                f"checks: {check.kind!r} cannot be checked for a {entity_type}"
            )

    for item in slots.evidence:
        if (item.of_type, item.attribute) not in ATTRIBUTE_INDEX:
            problems.append(
                f"evidence: {item.attribute!r} is not available for {item.of_type}"
            )
        elif item.of_type in reached | starts or (item.of_type == "association" and edges):
            pass
        else:
            named = [
                i for i, e in enumerate(slots.entities)
                if e.type == item.of_type and e.role == "named"
            ]
            if named:
                used.update(named)  # evidence about the named entities themselves
            else:
                problems.append(f"evidence: no path or named entity yields {item.of_type!r} rows")

    if not slots.paths and not slots.evidence:
        problems.append("paths: the table needs a path, or evidence about named entities")
    for index, entity in enumerate(slots.entities):
        if entity.role == "context":
            continue
        if index not in used:
            problems.append(
                f"entities: {entity.mention!r} is not used by any path or check"
            )
    problems.extend(question_grounding_problems(question, slots))
    return problems


# ------------------------------------------------- question <-> table grounding
#
# The model may read a condition into the question that it does not state, or
# leave out one it does. Both pass the structural checks, assemble, and run, so
# nothing downstream would notice. These checks tie the table to the wording:
# every filter, ranking and extra fact needs its topic in the question, and a
# condition the question states outright (a threshold such as "> 0.7", the
# evidence types it names, 「已核准用於」) must be in the table. A problem goes back
# to the model like any other check. The word lists are short on purpose: a
# missing word means a fix-up the model cannot satisfy, so a word is listed only
# when it names the topic itself.

_EVIDENCE_TYPE_WORDS: dict[str, tuple[str, ...]] = {
    "somatic_mutation": ("體細胞突變", "somatic"),
    "rna_expression": ("表現量", "rna expression", "expression data"),
    "literature": ("文獻", "literature", "text mining"),
    "genetic_association": ("遺傳關聯", "germline", "gwas", "genetic association"),
    "clinical": ("臨床證據", "clinical evidence", "clinical precedence"),
    "animal_model": ("動物模型", "animal model"),
    "affected_pathway": ("通路證據", "affected pathway"),
}
# A filter, ranking or extra fact is grounded when the question has one of
# these words. Thresholds are grounded by their number instead.
_TOPIC_WORDS: dict[tuple[str, str], tuple[str, ...]] = {
    ("filter", "cancer_only"): ("癌別", "癌症", "腫瘤", "cancer", "tumor", "oncolog"),
    ("filter", "exclude_index_disease"): ("其他", "以外", "除了", "other", "besides"),
    ("filter", "approved_for_index_disease"): ("已核准用於",),
    ("filter", "small_molecule_pocket"): ("小分子", "口袋", "pocket"),
    ("evidence", "mechanism_of_action"): ("機制", "mechanism", "moa"),
    ("evidence", "tractability"): ("可成藥", "成藥性", "tractab", "口袋", "pocket"),
    ("evidence", "safety_risk"): ("安全", "風險", "毒性", "safety", "toxic", "adverse"),
    ("evidence", "normal_tissue_expression"): ("表現", "組織", "expression", "tissue"),
    ("evidence", "evidence_by_type"): ("證據", "evidence"),
}
_TOPIC_WORDS.update({
    ("evidence", "status_and_stop_reason"): ("終止", "停止", "撤回", "狀態", "stop", "terminat", "withdraw", "status"),
    ("evidence", "mechanism_and_modality"): ("機制", "機轉", "劑型", "mechanism", "modalit"),
    ("evidence", "clinical_stage"): ("臨床階段", "phase", "臨床開發", "clinical stage"),
    ("evidence", "genetic_evidence"): ("遺傳", "genetic", "germline"),
    ("evidence", "genetic_somatic_evidence"): ("遺傳", "體細胞", "突變", "genetic", "somatic", "mutation"),
    ("evidence", "trial_terminations"): (
        "終止", "停止", "中止", "撤回", "撤銷", "暫停", "terminat", "withdr", "suspend", "stopped",
    ),
    ("evidence", "negative_publications"): ("失敗", "負面", "negative", "failure"),
    ("evidence", "datasource_scores"): ("資料來源", "datasource", "data source"),
    ("evidence", "datasource_evidence"): ("資料來源", "證據", "datasource", "evidence"),
    ("classify", "mechanism_category"): ("機制", "機轉", "類", "mechanism", "categor"),
    ("classify", "termination_reason"): ("原因", "理由", "安全", "療效", "reason", "why", "safety", "efficacy"),
    ("classify", "kinase_family"): ("kinase", "激酶"),
    ("classify", "evidence_layer"): ("分層", "層級", "layer", "tier"),
    ("count", "mechanism_categories"): ("分布", "比例", "多數", "多少", "數量", "distribution", "proportion", "how many", "majority"),
    ("count", "modality"): ("分布", "比例", "劑型", "distribution", "proportion", "modalit"),
    ("count", "drug_program"): ("彙整", "計畫", "藥物", "program", "drug"),
    ("count", "drug_coverage"): ("覆蓋", "比例", "coverage", "proportion", "rate"),
})
# Words that ask for a classification's categories. Stricter than the topic
# words above, which only let a classification stay: when the question writes
# one of these and the table already fetches the records the rule sorts, the
# plan must sort them (missing_classify_problems).
_SORT_WORDS: dict[str, tuple[str, ...]] = {
    "termination_reason": ("原因", "理由", "安全", "療效", "reason", "why", "safety", "efficacy"),
    "kinase_family": ("kinase", "激酶"),
    "mechanism_category": ("類別", "分類", "歸類", "categor", "classif"),
    "evidence_layer": ("分層", "層級", "layer", "tier"),
}
# Trial statuses a question names when it asks about stopped trials or drugs.
# A general stop word names all of them.
_STOP_STATUS_WORDS: dict[str, tuple[str, ...]] = {
    "TERMINATED": ("終止", "中止", "terminat"),
    "WITHDRAWN": ("撤回", "撤銷", "withdr"),
    "SUSPENDED": ("暫停", "suspend"),
}
_ANY_STOP_WORDS = ("停止", "stopped", "halted")
# Capabilities of steps that fetch stop records.
_STOP_RECORDS = {"trial_termination_evidence", "trial_status_evidence"}


def stated_trial_statuses(question: str) -> list[str]:
    """The trial statuses the question names, e.g. 撤回或終止 -> WITHDRAWN and
    TERMINATED; none when it names no stop."""
    text = _norm(question)
    if _says(text, _ANY_STOP_WORDS):
        return sorted(_STOP_STATUS_WORDS)
    return sorted(status for status, words in _STOP_STATUS_WORDS.items() if _says(text, words))


# Trials still under way. A question about drugs in development (臨床開發中,
# 進行中, ongoing) means trials in these statuses, on every step that lists
# trials or a disease's drugs.
ACTIVE_TRIAL_STATUSES = [
    "ACTIVE_NOT_RECRUITING", "ENROLLING_BY_INVITATION", "NOT_YET_RECRUITING", "RECRUITING",
]
_ACTIVE_WORDS = (
    "開發中", "進行中", "招募中", "正在進行", "尚在進行",
    "ongoing", "in development", "under development", "currently recruiting", "active trial",
)
_TRIAL_LISTS = {"clinical_trial_evidence", "disease_drug_evidence"}


def states_active_trials(question: str) -> bool:
    """Whether the question asks about trials still under way."""
    return _says(_norm(question), _ACTIVE_WORDS)


# A path through clinical trials (「臨床」) needs the question to ask about them.
_TRIAL_WORDS = (
    "臨床", "試驗", "終止", "撤回", "停止", "clinical", "trial", "terminat", "withdraw",
)
# "Therapeutic / drug targets" of a disease are the targets of drugs used or
# tested for it, not the genes most associated with it.
_THERAPEUTIC_TARGET_WORDS = (
    "治療標的", "藥物標的", "治療靶點", "藥物靶點", "therapeutic target", "drug target",
)
_ORDER_WORDS = (
    "最", "排序", "排名", "排行", "強度", "強弱", "高低", "多寡", "多數",
    "由高到低", "由低到高", "top", "rank", "order", "most", "strongest", "highest",
)
_COMPARE_WORDS = ("比較", "對比", "compare", "versus", " vs ")
_STATED_THRESHOLD = re.compile(r"(>=|<=|≥|≤|>|<)\s*(\d+(?:\.\d+)?)")
_OPERATOR_OF = {">": "gt", ">=": "gte", "≥": "gte", "<": "lt", "<=": "lte", "≤": "lte"}
# Comparisons written in words ("關聯分數高於 0.6"). The same words also count
# items (至少 3 個) and phases (Phase 2 以上), which are not filter thresholds;
# the threshold filters are scores from 0 to 1, so a worded comparison is read
# only for a number below 1.
_WORD_BEFORE_NUMBER = {
    "大於或等於": "gte", "大於等於": "gte", "不低於": "gte", "不小於": "gte", "至少": "gte",
    "小於或等於": "lte", "小於等於": "lte", "不高於": "lte", "不大於": "lte", "不超過": "lte",
    "至多": "lte", "高於": "gt", "大於": "gt", "超過": "gt", "低於": "lt", "小於": "lt",
    "不到": "lt", "未滿": "lt",
    "greater than or equal to": "gte", "at least": "gte", "no less than": "gte",
    "less than or equal to": "lte", "at most": "lte", "no more than": "lte",
    "greater than": "gt", "higher than": "gt", "more than": "gt", "above": "gt",
    "over": "gt", "exceeding": "gt", "less than": "lt", "lower than": "lt",
    "below": "lt", "under": "lt",
}
_WORD_AFTER_NUMBER = {
    "以上": "gte", "以下": "lte", "or more": "gte", "or above": "gte", "or higher": "gte",
    "or less": "lte", "or below": "lte", "or lower": "lte",
}


def _word_pattern(words: dict[str, str]) -> str:
    """Longest first, so 不低於 is read before 低於; English words whole."""
    parts = []
    for word in sorted(words, key=len, reverse=True):
        escaped = r"\s+".join(re.escape(part) for part in word.split())
        parts.append(rf"(?<![a-z]){escaped}" if word.isascii() else escaped)
    return "|".join(parts)


_WORDED_THRESHOLD = re.compile(
    rf"(?:({_word_pattern(_WORD_BEFORE_NUMBER)})\s*)?(\d+(?:\.\d+)?)"
    rf"(?:\s*({_word_pattern(_WORD_AFTER_NUMBER)}))?",
    re.IGNORECASE,
)


def stated_thresholds(question: str) -> set[tuple[str, float]]:
    """The comparisons a question writes, with symbols or in words."""
    text = unicodedata.normalize("NFKC", question)
    stated = {
        (_OPERATOR_OF[op], float(number)) for op, number in _STATED_THRESHOLD.findall(text)
    }
    with_symbols = {number for _, number in stated}
    for before, number, after in _WORDED_THRESHOLD.findall(text):
        value = float(number)
        if not (before or after) or value >= 1 or value in with_symbols:
            continue
        word, table = (before, _WORD_BEFORE_NUMBER) if before else (after, _WORD_AFTER_NUMBER)
        stated.add((table[" ".join(word.lower().split())], value))
    return stated


def _says(question: str, words: tuple[str, ...]) -> bool:
    return any(_norm(word) in question for word in words)


def _threshold_items(value: Any) -> list[tuple[str, float]]:
    if not _is_threshold(value):
        return []
    return [(op, float(number)) for op, number in value.items()]


def _classify_fed(slots: QuerySlots, on_type: str, rule: str, reached: set[str]) -> bool:
    """A classification has records to sort when a path reaches its rows, or
    when an evidence attribute in the table (with what it fetches along) gives
    what the rule sorts, e.g. stopped trials fetched for target rows."""
    if on_type in reached:
        return True
    entry = OPERATION_TABLE[CLASSIFY_INDEX[(on_type, rule)]]
    fetched: set[str] = set()
    for item in slots.evidence:
        attribute = ATTRIBUTE_INDEX.get((item.of_type, item.attribute))
        if attribute is None:
            continue
        role = OPERATION_TABLE[attribute].path_role
        for operation in [attribute, *(role.then if role else [])]:
            fetched.update(OPERATION_TABLE[operation].provides)
    if entry.requires_all:
        return set(entry.requires_all) <= fetched
    return bool(fetched & set(entry.requires_any))


def _classify_feeders(
    question: str, on_type: str, rule: str, rows: set[str]
) -> list[tuple[str, str]]:
    """Evidence attributes on rows the table has that fetch what the rule
    sorts, among those the question asks for (so the advice is never one the
    topic check would then remove)."""
    text = _norm(question)
    entry = OPERATION_TABLE[CLASSIFY_INDEX[(on_type, rule)]]
    needed = set(entry.requires_all) | set(entry.requires_any)
    feeders = []
    for (of_type, attribute), operation in sorted(ATTRIBUTE_INDEX.items()):
        if of_type not in rows:
            continue
        words = _TOPIC_WORDS.get(("evidence", attribute))
        if words and not _says(text, words):
            continue
        role = OPERATION_TABLE[operation].path_role
        fetched = {
            capability
            for op in [operation, *(role.then if role else [])]
            for capability in OPERATION_TABLE[op].provides
        }
        if fetched & needed:
            feeders.append((of_type, attribute))
    return feeders


def missing_classify_problems(
    question: str, slots: QuerySlots, plan: QueryManifestV2
) -> list[str]:
    """Classifications the question asks for that the assembled plan leaves out.

    One rule for every classify operation: when the question writes the words
    that ask for a rule's categories and the table already fetches the records
    the rule sorts, the plan has to sort them. A rule an analysis already
    brings in (kinase coverage classifies the targets itself) is in the plan.
    """
    text = _norm(question)
    reached = {row_type for path in slots.paths for row_type in path.types[1:]}
    in_plan = {step.operation for step in plan.plan_steps}
    problems = []
    for (on_type, rule), operation in sorted(CLASSIFY_INDEX.items()):
        if operation in in_plan or not _says(text, _SORT_WORDS.get(rule, ())):
            continue
        if _classify_fed(slots, on_type, rule, reached):
            meaning = OPERATION_TABLE[operation].path_role.meaning
            problems.append(
                f"classify: the question asks for {rule} ({meaning}) and the table "
                f"already fetches those {on_type} records; add "
                f'{{"on_type": "{on_type}", "rule": "{rule}"}} to classify'
            )
    return problems


def question_grounding_problems(question: str, slots: QuerySlots) -> list[str]:
    """Conditions in the table the question does not state, and the reverse."""
    text = _norm(question)
    problems: list[str] = []

    # Thresholds: every number in the table is written in the question with
    # the same comparison, and every stated comparison is in the table.
    stated = stated_thresholds(question)
    used_thresholds: set[tuple[str, float]] = set()
    for item in slots.filters:
        for op, number in _threshold_items(item.value):
            used_thresholds.add((op, number))
            if (op, number) not in stated:
                problems.append(
                    f"filters: {item.name} {op} {number:g} is not a threshold the "
                    "question writes; use only the comparison and number it states"
                )
    for op, number in sorted(stated - used_thresholds):
        problems.append(
            f"filters: the question states a threshold ({op} {number:g}) that no "
            "filter uses"
        )

    # Topic words for filters, rankings and extra facts.
    for item in slots.filters:
        words = _TOPIC_WORDS.get(("filter", item.name))
        if words and not _says(text, words):
            problems.append(
                f"filters: the question does not state {item.name}; remove it"
            )
    for item in slots.evidence:
        words = _TOPIC_WORDS.get(("evidence", item.attribute))
        if words and not _says(text, words):
            problems.append(
                f"evidence: the question does not ask for {item.attribute}; remove it"
            )
    for item in slots.classify:
        words = _TOPIC_WORDS.get(("classify", item.rule))
        if words and not _says(text, words):
            problems.append(
                f"classify: the question does not ask for {item.rule}; remove it"
            )
    for item in slots.count:
        words = _TOPIC_WORDS.get(("count", item.by))
        if words and not _says(text, words):
            problems.append(
                f"count: the question does not ask to count by {item.by}; remove it"
            )
    trial_rows = (
        any("clinical_trial" in path.types for path in slots.paths)
        or any(item.of_type == "clinical_trial" for item in slots.evidence)
    )
    if trial_rows and not _says(text, _TRIAL_WORDS):
        problems.append(
            "paths: the question does not ask about clinical trials (臨床); "
            "remove the clinical_trial step"
        )
    # Therapeutic targets: the targets of drugs for the disease, and beside
    # them the most associated targets, so key genes with no drug yet are kept
    # (decided 2026-12-17).
    if _says(text, _THERAPEUTIC_TARGET_WORDS):
        kinds = {tuple(path.types) for path in slots.paths if path.types[:1] == ["disease"]}
        if ("disease", "drug", "target") not in kinds:
            problems.append(
                "paths: the question asks for therapeutic targets (治療標的); add a path "
                "disease -> drug -> target for the targets of drugs for the disease"
            )
        if ("disease", "target") not in kinds:
            problems.append(
                "paths: the question asks for therapeutic targets (治療標的); also add a "
                "path disease -> target for the most associated targets, so key genes "
                "with no drug yet are listed"
            )
    for item in slots.ranking:
        if not _says(text, _ORDER_WORDS):
            problems.append(
                f"ranking: the question does not ask to order results or how strong "
                f"they are; remove the {item.metric} ranking"
            )

    # 「已核准用於」 is a condition on the drugs, also when they are named.
    if _says(text, _TOPIC_WORDS[("filter", "approved_for_index_disease")]) and not any(
        item.name == "approved_for_index_disease" for item in slots.filters
    ):
        problems.append(
            "filters: the question says 已核准用於; add approved_for_index_disease "
            "on drug rows"
        )

    # Evidence types the question names, when the table compares or filters
    # evidence types: the filter lists exactly those types.
    named_types = sorted(
        datatype for datatype, words in _EVIDENCE_TYPE_WORDS.items() if _says(text, words)
    )
    type_filters = [item for item in slots.filters if item.name == "evidence_type"]
    compares_types = any(a.name == "compare_evidence_types" for a in slots.analyses)
    if type_filters:
        for item in type_filters:
            values = item.value if isinstance(item.value, list) else [item.value]
            unstated = sorted(set(map(str, values)) - set(named_types))
            missing = sorted(set(named_types) - set(map(str, values)))
            if unstated:
                problems.append(
                    f"filters: evidence_type {unstated} are not named in the question"
                )
            if missing:
                problems.append(
                    f"filters: evidence_type leaves out {missing}, which the question names"
                )
    elif compares_types and named_types:
        problems.append(
            f"filters: the question names the evidence types {named_types}; add an "
            "evidence_type filter on association rows with exactly those"
        )

    # A question that asks to compare needs an analysis that sets several
    # entities side by side (its meaning says 並列比較). compare_evidence_types
    # only breaks one association down by type.
    side_by_side = sorted(
        name for name, op in ANALYSIS_INDEX.items()
        if "並列比較" in OPERATION_TABLE[op].path_role.meaning
    )
    if _says(text, _COMPARE_WORDS) and not any(
        a.name in side_by_side for a in slots.analyses
    ):
        problems.append(
            "analyses: the question asks to compare (比較); add the analysis that "
            f"sets the entities side by side, one of {side_by_side}"
        )

    # A multi-hop answer must keep the links it came through: without an
    # analysis on its rows, a path of two or more hops is joined. A shape no
    # join_path joins is reshaped when the table names an entity to start the
    # longer, joinable path from; otherwise it stands unjoined, since asking
    # for a join that does not exist only sends the table back and forth.
    joined = {i for c in slots.combine if c.kind == "join_path" for i in c.paths}
    if not slots.analyses and not slots.classify and not slots.count:
        advised: set[tuple[str, ...]] = set()
        for index, path in enumerate(slots.paths):
            if len(path.types) <= 2 or index in joined:
                continue
            walk = " -> ".join(path.types)
            if ("join_path", tuple(path.types)) in COMBINE_INDEX:
                problems.append(
                    f"combine: path {index} walks {walk} and no analysis uses its "
                    "rows; add combine join_path for it so each row keeps the links "
                    "it came through"
                )
            elif tuple(path.types) not in advised and (advice := _join_advice(slots, path)):
                advised.add(tuple(path.types))
                alike = [i for i, p in enumerate(slots.paths) if p.types == path.types]
                which = f"path {alike[0]} walks" if len(alike) == 1 else f"paths {alike} walk"
                problems.append(
                    f"combine: {which} {walk}, which join_path cannot join, "
                    f"and no analysis uses the rows; {advice}"
                )
    return problems


def _hop_for(before: str, after: str, slots: QuerySlots) -> str:
    """The default hop, unless a stated filter needs a variant that supports it."""
    default = DEFAULT_HOPS[(before, after)]
    wanted = {item.name for item in slots.filters if item.on_type == after}
    missing = wanted - set(OPERATION_TABLE[default].supported_filters)
    if not missing:
        return default
    variants = [
        operation
        for (start, end, _), operation in HOP_INDEX.items()
        if (start, end) == (before, after)
        and missing <= set(OPERATION_TABLE[operation].supported_filters)
    ]
    return variants[0] if len(variants) == 1 else default


class _Builder:
    """Collect steps in order; every field comes from OPERATION_TABLE."""

    def __init__(self) -> None:
        self.steps: list[dict[str, Any]] = []
        self.by_id: dict[str, dict[str, Any]] = {}
        self.notes: list[str] = []

    def add(
        self,
        operation: str,
        depends_on: list[str],
        entity_refs: list[str],
        description: str,
        filters: dict[str, Any] | None = None,
        ranking: dict[str, Any] | None = None,
        aggregation: dict[str, Any] | None = None,
    ) -> str:
        entry = OPERATION_TABLE[operation]
        depends_on = list(dict.fromkeys(depends_on))
        # The same operation on the same inputs and settings is fetched once
        # (an evidence attribute can bring along a step the table also asks for).
        same = (operation, depends_on, entity_refs, filters or {}, ranking, aggregation)
        for step in self.steps:
            if (
                step["operation"], step["depends_on"], step["entity_refs"],
                step["filters"], step["ranking"], step["aggregation"],
            ) == same:
                return step["step_id"]
        number = len(self.steps) + 1
        step_id = f"{operation}_{number}"
        output = (
            f"{entry.provides[0]}_{number}"
            if entry.provides
            else f"{operation}_result_{number}"
        )
        depends_on = list(dict.fromkeys(depends_on))
        step = {
            "step_id": step_id,
            "operation": operation,
            "description": description,
            "depends_on": depends_on,
            "entity_refs": entity_refs,
            "sources": list(entry.default_sources),
            "outputs": [output],
            "filters": filters or {},
            "ranking": ranking,
            "aggregation": aggregation,
            "safeguards": list(entry.required_safeguards),
            "provides": list(entry.provides),
            "inputs": {
                dependency: StepInputRef(
                    step_id=dependency, output=self.by_id[dependency]["outputs"][0]
                )
                for dependency in depends_on
            },
        }
        self.steps.append(step)
        self.by_id[step_id] = step
        return step_id

    def producers(self, capability: str) -> list[str]:
        return [
            step["step_id"]
            for step in self.steps
            if capability in OPERATION_TABLE[step["operation"]].provides
        ]

    def upstream_capabilities(self, step_ids: list[str]) -> set[str]:
        found: set[str] = set()
        pending = list(step_ids)
        seen: set[str] = set()
        while pending:
            step_id = pending.pop()
            if step_id in seen:
                continue
            seen.add(step_id)
            step = self.by_id[step_id]
            found.update(OPERATION_TABLE[step["operation"]].provides)
            pending.extend(step["depends_on"])
        return found


def assemble_plan(
    question: str,
    slots: QuerySlots,
    lookups: list[EntityLookup] | None = None,
) -> tuple[QueryManifestV2, list[str]]:
    """Build a QueryManifestV2 from a validated table. Returns (plan, notes).

    An entity whose lookup is verified carries that Open Targets ID into the
    plan, so execution resolves it by ID rather than searching its mention.
    """

    problems = validate_slots(question, slots)
    if problems:
        raise SlotError(problems)

    builder = _Builder()
    entities: list[PlannedEntityV2] = []
    refs_by_entity: dict[int, list[str]] = {}
    resolve_step: dict[int, str] = {}
    type_counts: dict[str, int] = {}

    def new_ref(entity_type: str) -> str:
        type_counts[entity_type] = type_counts.get(entity_type, 0) + 1
        return f"{entity_type}_{type_counts[entity_type]}"

    # 1. Every entity gets its resolve step; entities whose same-shape paths
    #    are merged share one per-entity resolve.
    groups = _merge_groups(slots)
    group_of_entity: dict[int, int] = {}
    group_of_path: dict[int, int] = {}
    for number, group in enumerate(groups):
        for i in group:
            group_of_path[i] = number
            group_of_entity[_find_entity(slots, slots.paths[i].start)] = number
    verified = {
        lookup.mention: lookup
        for lookup in lookups or []
        if lookup.status == "verified"
    }
    for index, entity in enumerate(slots.entities):
        mentions = (
            [f"{entity.mention} {variant}" for variant in entity.variants]
            if entity.variants
            else [entity.mention]
        )
        # A variant mention keeps the gene's ID; execution splits the variant.
        found = verified.get(entity.mention)
        refs = []
        for mention in mentions:
            ref = new_ref(entity.type)
            refs.append(ref)
            entities.append(
                PlannedEntityV2(
                    entity_ref=ref,
                    entity_type=entity.type,
                    mention=mention,
                    entity_id=found.entity_id if found else None,
                    canonical_name=found.canonical_name if found else None,
                    resolution_status="verified" if found else "unresolved",
                    same_name_ids=list(found.same_name_ids) if found else [],
                )
            )
        refs_by_entity[index] = refs
    group_refs: dict[int, list[str]] = {}

    def resolve_together(members: list[int], key: tuple[str, str]) -> list[str]:
        operation = RESOLVE_INDEX[key]
        refs = [ref for i in members for ref in refs_by_entity[i]]
        names = "」「".join(slots.entities[i].mention for i in members)
        step_id = builder.add(
            operation, [], refs,
            f"分別解析「{names}」。{OPERATION_TABLE[operation].description}",
        )
        for i in members:
            resolve_step[i] = step_id
        return refs

    # Same-shape paths share one resolver (with their shared end, if any).
    for number, group in enumerate(groups):
        first = slots.paths[group[0]]
        members = sorted({_find_entity(slots, slots.paths[i].start) for i in group})
        if first.end:
            members.append(_find_entity(slots, first.end))
        group_refs[number] = resolve_together(members, _group_resolver(first))
    # A path resolves its named middle entities, or its named end, with its
    # start, using the table's combined resolver.
    for path in slots.paths:
        first = _find_entity(slots, path.start)
        if first in resolve_step:
            continue
        if path.via:
            members = [first] + [_find_entity(slots, name) for name in path.via]
            via_type = slots.entities[members[1]].type
            resolve_together(members, (slots.entities[first].type, f"with_{via_type}s"))
        elif path.end:
            last = _find_entity(slots, path.end)
            resolve_together([first, last], (slots.entities[last].type, "pair"))
    # Several remaining named entities of one type resolve together.
    remaining: dict[str, list[int]] = {}
    for index, entity in enumerate(slots.entities):
        if index not in resolve_step and entity.role == "named" and not entity.variants:
            remaining.setdefault(entity.type, []).append(index)
    for entity_type, members in remaining.items():
        if len(members) >= 2 and (entity_type, "many") in RESOLVE_INDEX:
            resolve_together(members, (entity_type, "many"))
    for index, entity in enumerate(slots.entities):
        if index in resolve_step or entity.role == "context":
            continue
        operation = RESOLVE_INDEX[
            (entity.type, "variant" if entity.variants else "default")
        ]
        resolve_step[index] = builder.add(
            operation, [], refs_by_entity[index],
            f"解析「{entity.mention}」。{OPERATION_TABLE[operation].description}",
        )

    # 2. Every hop is looked up in the hop index.
    rows_of: dict[str, list[str]] = {}  # entity type -> steps yielding those rows
    tails: dict[int, str] = {}  # variant entity -> last step of its branch
    hop_memo: dict[tuple[str, str], str] = {}
    group_hop: dict[int, str] = {}
    path_labels: list[str] = []
    path_steps: list[list[str]] = []
    for path_index, path in enumerate(slots.paths):
        index = _find_entity(slots, path.start)
        entity = slots.entities[index]
        path_labels.append(f"「{entity.mention}」{' → '.join(path.types)}")
        if path_index in group_of_path:
            number = group_of_path[path_index]
            if number not in group_hop:
                before, after = path.types
                operation = PER_ENTITY_HOPS[(before, after, _relation(path))]
                role = OPERATION_TABLE[operation].path_role
                group_hop[number] = builder.add(
                    operation,
                    [resolve_step[index]],
                    group_refs[number],
                    f"取得{role.meaning}。{OPERATION_TABLE[operation].description}",
                    filters=dict(role.fixed_filters),
                )
                rows_of.setdefault(after, []).append(group_hop[number])
                if path.end:
                    rows_of.setdefault("association", []).append(group_hop[number])
            path_steps.append([group_hop[number]])
            continue
        resolve_role = OPERATION_TABLE[builder.by_id[resolve_step[index]]["operation"]].path_role
        current = resolve_step[index]
        path_steps.append([])
        via_refs: dict[str, list[str]] = {}
        for name in path.via:
            via_index = _find_entity(slots, name)
            via_refs.setdefault(slots.entities[via_index].type, []).extend(
                refs_by_entity[via_index]
            )
        for position, (before, after) in enumerate(zip(path.types, path.types[1:])):
            operation = (
                HOP_INDEX[(before, after, "exact")] if path.end else _hop_for(before, after, slots)
            )
            key = (current, operation)
            if key in hop_memo:
                current = hop_memo[key]
                path_steps[-1].append(current)
                continue
            role = OPERATION_TABLE[operation].path_role
            filters = dict(role.fixed_filters)
            if position == 0 and resolve_role.scope_filter:
                if resolve_role.scope_filter not in OPERATION_TABLE[operation].supported_filters:
                    raise SlotError(
                        [f"{operation} cannot keep the {resolve_role.scope_filter} scope"]
                    )
                filters[resolve_role.scope_filter] = list(entity.variants)
            if position == 0:
                entity_refs = list(refs_by_entity[index])
                if path.end:
                    entity_refs += refs_by_entity[_find_entity(slots, path.end)]
            else:
                entity_refs = via_refs.get(before, [])
            current = builder.add(
                operation,
                [current],
                entity_refs,
                f"取得{role.meaning}。{OPERATION_TABLE[operation].description}",
                filters=filters,
            )
            hop_memo[key] = current
            path_steps[-1].append(current)
            rows_of.setdefault(after, []).append(current)
            if path.end:
                rows_of.setdefault("association", []).append(current)
        if resolve_role.scope_grouping and len(entity.variants) >= 2:
            tails[index] = current

    # 3. Evidence attributes attach to the steps that yield those rows.
    for item in slots.evidence:
        operation = ATTRIBUTE_INDEX[(item.of_type, item.attribute)]
        role = OPERATION_TABLE[operation].path_role
        upstream = rows_of.get(item.of_type, [])
        entity_refs: list[str] = []
        if not upstream:
            # Evidence about a named entity itself, e.g. a named drug's mechanism.
            named = [
                i for i, e in enumerate(slots.entities)
                if e.type == item.of_type and e.role == "named"
            ]
            upstream = list(dict.fromkeys(resolve_step[i] for i in named))
            entity_refs = [ref for i in named for ref in refs_by_entity[i]]
        step_id = builder.add(
            operation,
            upstream,
            entity_refs,
            f"取得{role.meaning}。{OPERATION_TABLE[operation].description}",
            filters=dict(role.fixed_filters),
        )
        rows_of.setdefault(f"{item.of_type}:evidence", []).append(step_id)
        for follow_up in role.then:
            follow_role = OPERATION_TABLE[follow_up].path_role
            meaning = f"{follow_role.meaning}。" if follow_role and follow_role.meaning else ""
            follow_id = builder.add(
                follow_up,
                upstream,
                entity_refs,
                f"{meaning}{OPERATION_TABLE[follow_up].description}",
            )
            rows_of.setdefault(f"{item.of_type}:evidence", []).append(follow_id)
        for entity_index, tail in list(tails.items()):
            if tail in upstream:
                tails[entity_index] = step_id

    # 4. Combines: the combined result becomes the row table for its end type.
    for combine in slots.combine:
        path = slots.paths[combine.paths[0]]
        if combine.kind != "join_path":
            operation = COMBINE_INDEX[(combine.kind, tuple(path.types))]
            role = OPERATION_TABLE[operation].path_role
            inputs = list(dict.fromkeys(path_steps[i][-1] for i in combine.paths))
            refs = [
                ref
                for i in combine.paths
                for ref in refs_by_entity[_find_entity(slots, slots.paths[i].start)]
            ]
            refs = list(dict.fromkeys(refs))
            step_id = builder.add(
                operation,
                inputs,
                [],
                f"{role.meaning}。{OPERATION_TABLE[operation].description}",
                filters=dict(role.fixed_filters),
                aggregation={
                    role.aggregation_key: {"entity_refs": refs, "per_entity_steps": inputs}
                } if role.aggregation_key else None,
            )
            rows_of[path.types[-1]] = [step_id]
            for follow_up in role.then:
                follow_role = OPERATION_TABLE[follow_up].path_role
                builder.add(
                    follow_up,
                    [step_id],
                    [],
                    f"{follow_role.meaning}。{OPERATION_TABLE[follow_up].description}",
                    aggregation={
                        follow_role.aggregation_key: {
                            "entity_refs": refs,
                            "within_step": step_id,
                            "combined_score": False,
                        }
                    } if follow_role.aggregation_key else None,
                )
            continue
        operation = COMBINE_INDEX[(combine.kind, tuple(path.types))]
        role = OPERATION_TABLE[operation].path_role
        edges = path_steps[combine.paths[0]]
        start = _find_entity(slots, path.start)
        aggregation = {
            role.aggregation_key: {
                "path": " -> ".join(path.types),
                "edge_steps": edges,
                "start_entity_refs": refs_by_entity[start],
            }
        } if role.aggregation_key else None
        step_id = builder.add(
            operation,
            edges,
            [],
            f"{role.meaning}。{OPERATION_TABLE[operation].description}",
            filters=dict(role.fixed_filters),
            aggregation=aggregation,
        )
        rows_of[path.types[-1]] = [step_id]

    # 5. Analyses the question names; their prerequisites come from the table.
    def ensure(capability: str, wanted_by: str) -> str:
        found = builder.producers(capability)
        if found:
            return found[-1]
        candidates = sorted(
            op for op, entry in OPERATION_TABLE.items() if capability in entry.provides
        )
        operation = DEFAULT_PRODUCERS.get(capability) or (
            candidates[0] if len(candidates) == 1 else None
        )
        if operation is None:
            raise SlotError([
                f"analyses: {wanted_by} needs {capability}; the paths must provide it "
                f"(one of {candidates})"
            ])
        step_id = add_with_prerequisites(operation)
        builder.notes.append(f"{wanted_by} needs {capability}; added {step_id} from the table")
        return step_id

    def add_with_prerequisites(operation: str) -> str:
        entry = OPERATION_TABLE[operation]
        role = entry.path_role
        if role is not None and role.needs_stated_filter and not any(
            item.name == role.needs_stated_filter for item in slots.filters
        ):
            # A strength the question names without a number ("strong") becomes
            # the order, not a cutoff: allowed when a named analysis orders the
            # rows by that same field, strongest first.
            ordering = next(
                (
                    analysis.name for analysis in slots.analyses
                    if (named := OPERATION_TABLE[ANALYSIS_INDEX[analysis.name]].path_role)
                    is not None
                    and named.default_metric == role.needs_stated_filter
                ),
                None,
            )
            if ordering is None:
                raise SlotError([
                    f"analyses: {operation} needs a stated {role.needs_stated_filter} "
                    "threshold; the question gives none and the project has not defined one"
                ])
            builder.notes.append(
                f"{operation}: the question states no {role.needs_stated_filter} number, "
                f"so no cutoff is applied; {ordering} orders the rows by it, strongest first"
            )
        depends = [ensure(capability, operation) for capability in entry.requires_all]
        if entry.requires_any:
            have = [
                builder.producers(capability)[-1]
                for capability in entry.requires_any
                if builder.producers(capability)
            ]
            depends += have or [ensure(entry.requires_any[0], operation)]
        # An analysis ranks by its default metric, so the evidence that metric
        # is registered against must be upstream too, even when another
        # producer already satisfied requires_any.
        if role is not None and role.kind == "analysis" and role.default_metric:
            needed = _METRIC_REQUIREMENTS.get(role.default_metric)
            if (
                needed
                and needed not in entry.provides
                and needed not in builder.upstream_capabilities(depends)
            ):
                depends.append(ensure(needed, operation))
        depends = list(dict.fromkeys(depends))
        ranking = None
        if role is not None and role.kind == "analysis" and role.default_metric:
            ranking = {
                "primary_metric": role.default_metric,
                "direction": "descending",
                "secondary_metrics": [],
            }
        aggregation = None
        if role is not None and role.aggregation_key:
            aggregation = {role.aggregation_key: {"within_steps": depends}}
        meaning = f"{role.meaning}。" if role is not None and role.meaning else ""
        return builder.add(
            operation,
            depends,
            [],
            f"{meaning}{entry.description}",
            filters=dict(role.fixed_filters) if role is not None else {},
            ranking=ranking,
            aggregation=aggregation,
        )

    # Conditions that need a filter step: one step per row type, after the
    # evidence each condition's field needs.
    rule_filters: dict[str, list[SlotFilter]] = {}
    for item in slots.filters:
        if item.name in FILTER_RULES:
            rule_filters.setdefault(item.on_type, []).append(item)
    for on_type, items in rule_filters.items():
        operation = FILTER_STEPS[on_type]
        depends = list(rows_of.get(on_type, []))
        conditions: dict[str, Any] = {}
        for item in items:
            rule = FILTER_RULES[item.name]
            depends.append(ensure(rule["requires"], operation))
            conditions[rule["field"]] = rule.get("condition", item.value)
        step_id = builder.add(
            operation,
            depends,
            [],
            f"依題目條件篩選{on_type}。{OPERATION_TABLE[operation].description}",
            filters=conditions,
        )
        rows_of[on_type] = [step_id]

    # Tools on rows: classify, then count. A capability the tool needs that
    # an attribute of the same rows provides is fetched for those rows.
    def add_tool(operation: str, on_type: str, upstream: list[str], description: str,
                 aggregation: dict[str, Any] | None = None) -> str:
        entry = OPERATION_TABLE[operation]
        depends = list(upstream)

        def provide(capability: str) -> str:
            found = builder.producers(capability)
            if found:
                return found[-1]
            attribute = next(
                (
                    op for (row_type, _), op in sorted(ATTRIBUTE_INDEX.items())
                    if row_type == on_type and capability in OPERATION_TABLE[op].provides
                ),
                None,
            )
            if attribute and rows_of.get(on_type):
                role = OPERATION_TABLE[attribute].path_role
                step_id = builder.add(
                    attribute,
                    rows_of[on_type],
                    [],
                    f"取得{role.meaning}。{OPERATION_TABLE[attribute].description}",
                    filters=dict(role.fixed_filters),
                )
                rows_of.setdefault(f"{on_type}:evidence", []).append(step_id)
                builder.notes.append(f"{operation} needs {capability}; added {step_id} for {on_type} rows")
                return step_id
            return ensure(capability, operation)

        depends += [provide(capability) for capability in entry.requires_all]
        if entry.requires_any:
            have = [
                builder.producers(capability)[-1]
                for capability in entry.requires_any
                if builder.producers(capability)
            ]
            depends += have or [provide(entry.requires_any[0])]
        return builder.add(
            operation, list(dict.fromkeys(depends)), [], description, aggregation=aggregation
        )

    for item in slots.classify:
        operation = CLASSIFY_INDEX[(item.on_type, item.rule)]
        role = OPERATION_TABLE[operation].path_role
        upstream = rows_of.get(item.on_type, []) + rows_of.get(f"{item.on_type}:evidence", [])
        step_id = add_tool(
            operation,
            item.on_type,
            upstream,
            f"{role.meaning}。{OPERATION_TABLE[operation].description}",
            aggregation={role.aggregation_key: {"within_steps": upstream}}
            if role.aggregation_key else None,
        )
        rows_of.setdefault(f"{item.on_type}:classified", []).append(step_id)

    for item in slots.count:
        operation = COUNT_FIELDS[(item.on_type, item.by)]
        role = OPERATION_TABLE[operation].path_role
        upstream = rows_of.get(f"{item.on_type}:classified") or (
            rows_of.get(item.on_type, []) + rows_of.get(f"{item.on_type}:evidence", [])
        )
        step_id = add_tool(
            operation,
            item.on_type,
            upstream,
            f"依 {item.by} {role.meaning}。{OPERATION_TABLE[operation].description}",
            aggregation={role.aggregation_key: {"metrics": [item.by], "within_steps": upstream}}
            if role.aggregation_key else None,
        )
        rows_of[role.object_type] = [step_id]

    for analysis in slots.analyses:
        add_with_prerequisites(ANALYSIS_INDEX[analysis.name])

    # Other stated filters go on the latest step whose operation supports them.
    for item in slots.filters:
        if item.name in FILTER_RULES:
            continue
        target = next(
            (
                step["step_id"]
                for step in reversed(builder.steps)
                if item.name in OPERATION_TABLE[step["operation"]].supported_filters
            ),
            None,
        )
        if target is None:
            raise SlotError([f"filters: no step on the paths supports {item.name}"])
        value = {"in": item.value} if isinstance(item.value, list) else item.value
        builder.by_id[target]["filters"][item.name] = value
        safeguards = builder.by_id[target]["safeguards"]
        safeguards += [g for g in FILTER_SAFEGUARDS.get(item.name, []) if g not in safeguards]

    # 6. Rankings order the rows (and any evidence) gathered for that type.
    ranked: dict[str, str] = {}

    def add_rank(on_type: str, metric: str, direction: str) -> str:
        operation = RANK_INDEX[(on_type, "default")]
        upstream = rows_of.get(on_type, []) + rows_of.get(f"{on_type}:evidence", [])
        step_id = builder.add(
            operation,
            upstream,
            [],
            f"依 {metric} 排序{on_type}。{OPERATION_TABLE[operation].description}",
            ranking={
                "primary_metric": metric,
                "direction": direction,
                "secondary_metrics": [],
            },
        )
        ranked[on_type] = step_id
        return step_id

    for ranking in slots.ranking:
        add_rank(ranking.on_type, ranking.metric, ranking.direction)

    # 7. Checks: find the upstream capability in the table; add a ranking only
    #    when the check needs one the question did not spell out.
    for check in slots.checks:
        index = _find_entity(slots, check.entity)
        entity = slots.entities[index]
        operation = CHECK_INDEX[(entity.type, check.kind)]
        entry = OPERATION_TABLE[operation]
        upstream: list[str] = []
        for capability in entry.requires_all:
            found = builder.producers(capability)
            if not found:
                rank_operation = RANK_INDEX.get((entity.type, "default"))
                rank_entry = OPERATION_TABLE.get(rank_operation or "")
                if rank_entry and capability in rank_entry.provides and entity.type in rows_of:
                    metric = rank_entry.path_role.default_metric
                    found = [add_rank(entity.type, metric, "descending")]
                    builder.notes.append(
                        f"{check.kind} needs {capability}; added {found[0]} "
                        f"ranked by the table default {metric}"
                    )
                else:
                    raise SlotError(
                        [f"checks: {check.kind} needs {capability}, which no path provides"]
                    )
            upstream.extend(found)
        aggregation = None
        if entry.path_role.aggregation_key:
            within = upstream[-1]
            ranking = builder.by_id[within].get("ranking") or {}
            aggregation = {
                entry.path_role.aggregation_key: {
                    "entity_refs": refs_by_entity[index],
                    "within_step": within,
                    "metric": ranking.get("primary_metric", "ranked_position"),
                }
            }
        builder.add(
            operation,
            upstream + [resolve_step[index]],
            refs_by_entity[index],
            f"核對「{entity.mention}」：{entry.path_role.meaning}。{entry.description}",
            aggregation=aggregation,
        )

    # 8. Variant scope: results of each named variant stay apart at the end.
    for index, tail in tails.items():
        entity = slots.entities[index]
        grouping = OPERATION_TABLE[
            builder.by_id[resolve_step[index]]["operation"]
        ].path_role.scope_grouping
        step = builder.by_id[tail]
        step["aggregation"] = {
            **(step["aggregation"] or {}),
            grouping: {"variants": list(entity.variants), "entity_refs": refs_by_entity[index]},
        }

    # 9. A note on the resolve step of a target written as an isoform, which
    #    Open Targets resolves at gene level (from the mention itself, so it
    #    holds without a lookup).
    for index, entity in enumerate(slots.entities):
        if index not in resolve_step:
            continue
        step = builder.by_id[resolve_step[index]]
        gene = _isoform_gene(entity.mention) if entity.type == "target" else None
        if gene:
            if ISOFORM_SAFEGUARD not in step["safeguards"]:
                step["safeguards"].append(ISOFORM_SAFEGUARD)
            step["description"] += (
                f" 「{entity.mention}」是 {gene} 的異構體；Open Targets 以基因為單位，"
                f"結果是 {gene} 整個基因的證據，分不出異構體。"
            )
            builder.notes.append(f"{entity.mention}: resolved at gene level {gene} ({ISOFORM_SAFEGUARD})")

    # 10. A ranking of association scores (or a named disease's place in one)
    #     uses direct scores; a list keeps the source's default and its payload
    #     says which it is
    #     (decision of 2026-11-22). Open Targets' defaults differ by direction:
    #     a disease's targets are indirect, a target's diseases are direct.
    for step in builder.steps:
        metric = (step.get("ranking") or {}).get("primary_metric")
        if step["operation"] not in SCORE_COMPARISONS and metric != ASSOCIATION_METRIC:
            continue
        pending, seen = list(step["depends_on"]), set()
        while pending:
            upstream = builder.by_id[pending.pop()]
            if upstream["step_id"] in seen:
                continue
            seen.add(upstream["step_id"])
            if upstream["operation"] in ASSOCIATION_STEPS:
                if upstream["filters"].get("association_scope") != "direct":
                    upstream["filters"]["association_scope"] = "direct"
                    builder.notes.append(
                        f"{upstream['step_id']}: direct association scores, because "
                        f"{step['step_id']} ranks or compares them"
                    )
            else:
                pending.extend(upstream["depends_on"])

    # 11. Stop records keep the stop statuses the question names (撤回 is
    #     WITHDRAWN, 暫停 SUSPENDED, 終止 TERMINATED, 停止 any of them); a
    #     question that names none keeps the operation's default. The same
    #     rule for every step that fetches stop records and takes trial_status.
    named_statuses = stated_trial_statuses(question)
    for step in builder.steps:
        entry = OPERATION_TABLE[step["operation"]]
        if (
            named_statuses
            and "trial_status" in entry.supported_filters
            and set(entry.provides) & _STOP_RECORDS
            and "trial_status" not in step["filters"]
        ):
            step["filters"]["trial_status"] = {"in": named_statuses}
            builder.notes.append(
                f"{step['step_id']}: trial statuses {named_statuses}, as the question names them"
            )
    # 11b. A question about drugs in development (臨床開發中, 進行中, ongoing)
    #     keeps trials still under way: the same statuses on every step that
    #     lists trials or a disease's drugs and takes trial_status.
    if states_active_trials(question):
        for step in builder.steps:
            entry = OPERATION_TABLE[step["operation"]]
            if (
                "trial_status" in entry.supported_filters
                and set(entry.provides) & _TRIAL_LISTS
                and "trial_status" not in step["filters"]
            ):
                step["filters"]["trial_status"] = {"in": list(ACTIVE_TRIAL_STATUSES)}
                builder.notes.append(
                    f"{step['step_id']}: trials still under way, as the question asks about "
                    "drugs in development"
                )

    steps = [ResearchPlanStepV2.model_validate(step) for step in builder.steps]
    safeguards = sorted({item for step in steps for item in step.safeguards})
    multi_hop = any(len(path.types) > 2 for path in slots.paths) or any(
        combine.kind == "intersect" for combine in slots.combine
    )
    secondary: list[str] = []
    if slots.evidence or any(c.kind == "approved_indication" for c in slots.checks):
        secondary.append("evidence_directed")
    if any(c.kind == "rank_position" for c in slots.checks) or any(
        combine.kind == "intersect" for combine in slots.combine
    ):
        secondary.append("comparison_and_aggregation")
    elif slots.ranking:
        secondary.append("filter_and_rank")

    checks_text = "".join(
        f"；核對「{check.entity}」的 {check.kind}" for check in slots.checks
    ) + ("；連接路徑上的每條邊" if slots.combine else "")
    plan = QueryManifestV2(
        manifest_id=uuid4(),
        original_question=question,
        research_objective="沿 " + "、".join(path_labels) + " 規劃查詢" + checks_text + "。",
        entities=entities,
        plan_steps=steps,
        evidence_requirements=[
            f"{step.operation}: {OPERATION_TABLE[step.operation].description}"
            for step in steps
            if OPERATION_TABLE[step.operation].operation_kind == "retrieval"
        ],
        completion_criteria=[
            "每個步驟回傳結果或明確標示缺失；缺失不等於否定。",
            "保留每筆紀錄的來源、分頁與截斷資訊。",
        ],
        global_safeguards=safeguards or ["missing_not_negative"],
        characteristics=QueryCharacteristicsV2(
            primary="multi_hop" if multi_hop else "single_hop",
            secondary=secondary,
        ),
        generated_at=datetime.now(timezone.utc),
    )
    return plan, builder.notes


# ---------------------------------------------------------------- acceptance


class SlotAcceptanceResult(BaseModel):
    passed: bool
    missing: list[str] = Field(default_factory=list)
    unexpected: list[str] = Field(default_factory=list)


def _entity_key(expected: QuerySlots, entity: SlotEntity) -> str:
    for index, item in enumerate(expected.entities):
        a, b = _norm(item.mention), _norm(entity.mention)
        if item.type == entity.type and (a in b or b in a):
            return f"entity#{index}"
    return f"{entity.type}:{entity.mention}"


def _slot_keys(reference: QuerySlots, slots: QuerySlots) -> set[str]:
    keys: set[str] = set()
    for entity in slots.entities:
        variants = ",".join(sorted(_norm(v) for v in entity.variants))
        role = " (context)" if entity.role == "context" else ""
        keys.add(f"entity {_entity_key(reference, entity)} {entity.type} [{variants}]{role}")

    def entity_of(mention: str) -> str:
        index = _find_entity(slots, mention)
        if index is None:
            return f"?{mention}"
        return _entity_key(reference, slots.entities[index])

    for path in slots.paths:
        extra = ""
        if path.via:
            extra += " via " + ",".join(sorted(entity_of(name) for name in path.via))
        if path.end:
            extra += f" end {entity_of(path.end)}"
        keys.add(f"path {entity_of(path.start)} {'->'.join(path.types)}{extra}")
    for item in slots.filters:
        value = sorted(map(str, item.value)) if isinstance(item.value, list) else item.value
        keys.add(f"filter {item.name} {item.on_type} {value}")
    for analysis in slots.analyses:
        keys.add(f"analysis {analysis.name}")
    for ranking in slots.ranking:
        keys.add(f"ranking {ranking.on_type} {ranking.metric} {ranking.direction}")
    for check in slots.checks:
        keys.add(f"check {check.kind} {entity_of(check.entity)}")
    for item in slots.evidence:
        keys.add(f"evidence {item.attribute} {item.of_type}")
    for item in slots.classify:
        keys.add(f"classify {item.rule} {item.on_type}")
    for item in slots.count:
        keys.add(f"count {item.by} {item.on_type}")
    for combine in slots.combine:
        joined = [
            "->".join(slots.paths[i].types) if 0 <= i < len(slots.paths) else f"?{i}"
            for i in combine.paths
        ]
        keys.add(f"combine {combine.kind} {' + '.join(sorted(joined))}")
    return keys


def _describe(reference: QuerySlots, key: str) -> str:
    for index, entity in enumerate(reference.entities):
        key = key.replace(f"entity#{index}", repr(entity.mention))
    return key


def evaluate_slots(expected: QuerySlots, actual: QuerySlots) -> SlotAcceptanceResult:
    """Compare the model's table with the question set's labels."""
    want = _slot_keys(expected, expected)
    got = _slot_keys(expected, actual)
    missing = sorted(_describe(expected, key) for key in want - got)
    unexpected = sorted(_describe(expected, key) for key in got - want)
    return SlotAcceptanceResult(
        passed=not missing and not unexpected, missing=missing, unexpected=unexpected
    )


def expected_slots(case: PlannerAcceptanceCase) -> QuerySlots | None:
    return QuerySlots.model_validate(case.expected_slots) if case.expected_slots else None


# ---------------------------------------------------------------- entity lookup

# (name, entity type) -> search hits [{"id", "name"}], best first.
EntitySearch = Callable[[str, str], list[dict[str, str]]]
_LOOKUP_TYPES = ("disease", "target", "drug")
ISOFORM_SAFEGUARD = "isoform_resolved_to_gene_level"

class EntityLookup(BaseModel):
    """What the Open Targets name search found for one named entity."""

    mention: str
    entity_type: str
    status: Literal["verified", "not_found", "ambiguous", "other_type"]
    tried: list[str] = Field(default_factory=list)
    entity_id: str | None = None
    canonical_name: str | None = None
    other_type: str | None = None
    candidates: list[dict[str, str]] = Field(default_factory=list)
    source: Literal["open_targets_search"] = "open_targets_search"
    # How the verified hit matched: its name, or one of its exact synonyms.
    matched_on: Literal["name", "synonym"] | None = None
    # A disease only: every Open Targets disease the question's names for it
    # fit, the chosen one included (胰臟癌: pancreatic neoplasm, malignant
    # pancreatic neoplasm, exocrine pancreatic carcinoma, PDAC). Empty when
    # the names fit one disease or were not compared.
    same_name_ids: list[str] = Field(default_factory=list)


def _search_names(entity: SlotEntity) -> list[str]:
    """english_name first, then the question's own names that are written in
    Latin letters: Open Targets search is English, so "胰臟癌" finds nothing
    and searching it only costs a request."""
    names = [entity.english_name.strip()]
    names += mention_variants(entity.mention)
    for alias in entity.aliases:
        names += mention_variants(alias)
    return list(dict.fromkeys(
        name for name in names
        if name and any(character.isascii() and character.isalnum() for character in name)
    ))


def _isoform_gene(mention: str) -> str | None:
    """The gene of a mention written as gene symbol plus isoform ("CLDN18.2").

    Gene symbols carry no dot, so "SYMBOL.N" names an isoform of SYMBOL.
    """
    match = re.fullmatch(r"([A-Za-z][A-Za-z0-9-]*)\.(\d+)", mention.strip())
    return match.group(1).upper() if match else None


def _named_exactly(hits: list[dict], name: str) -> list[dict[str, str]]:
    """Hits named exactly `name`, else hits listing it as an exact synonym
    (the rule resolve_entity applies at execution)."""
    return [_brief(hit) for hit in exact_name_matches(hits, name)]


def _brief(hit: dict) -> dict[str, str]:
    return {"id": hit["id"], "name": hit["name"]}


def _describe_hits(hits: list[dict[str, str]]) -> str:
    return ", ".join(f"{hit['name']} ({hit['id']})" for hit in hits)


def _look_up_one(entity: SlotEntity, search: EntitySearch) -> tuple[EntityLookup, str | None]:
    """One entity's lookup and, unless it is verified, why not."""
    lookup = EntityLookup(mention=entity.mention, entity_type=entity.type, status="not_found")
    unresolved = f"entities: {entity.mention!r} left unresolved"
    names = _search_names(entity)
    if not names:
        return lookup, f"{unresolved}: no English name to look up"
    nearby: dict[str, dict[str, str]] = {}
    same_name: list[dict[str, str]] = []
    for name in names:
        lookup.tried.append(name)
        hits = search(name, entity.type)
        for hit in hits:
            nearby.setdefault(hit["id"], _brief(hit))
        exact = _named_exactly(hits, name)
        if len(exact) == 1:
            lookup.status = "verified"
            lookup.entity_id = exact[0]["id"]
            lookup.canonical_name = exact[0]["name"]
            same = _normalized_entity_name(exact[0]["name"]) == _normalized_entity_name(name)
            lookup.matched_on = "name" if same else "synonym"
            return lookup, None
        same_name.extend(exact)
    tried = ", ".join(repr(name) for name in lookup.tried)
    if same_name:
        lookup.status = "ambiguous"
        lookup.candidates = list({hit["id"]: hit for hit in same_name}.values())
        return lookup, (
            f"{unresolved}: several Open Targets {entity.type}s are named {tried}: "
            f"{_describe_hits(lookup.candidates)}"
        )
    lookup.candidates = list(nearby.values())[:5]
    for other in (t for t in _LOOKUP_TYPES if t != entity.type):
        for name in names:
            exact = _named_exactly(search(name, other), name)
            if len(exact) == 1:
                lookup.status = "other_type"
                lookup.other_type = other
                lookup.candidates = exact
                return lookup, (
                    f"{unresolved}: typed {entity.type}, but Open Targets has no "
                    f"{entity.type} named {tried}, only the {other} {_describe_hits(exact)}"
                )
    closest = (
        f"; closest: {_describe_hits(lookup.candidates)}" if lookup.candidates else ""
    )
    return lookup, f"{unresolved}: Open Targets has no {entity.type} named {tried}{closest}"


def lookup_entities(
    slots: QuerySlots,
    search: EntitySearch,
    known: dict[tuple[str, str], EntityLookup] | None = None,
) -> tuple[list[EntityLookup], list[str]]:
    """Look every named entity up in Open Targets with the executor's rule.

    An entity is verified only when exactly one hit carries the searched name,
    the rule resolve_entity applies at execution, so a verified ID is the one
    execution would reach. Nothing else is taken, and nothing goes back to the
    model: search is fuzzy, and when the model picked from the closest hits,
    胰臟癌 ended up as three different diseases across the question set
    (outputs/plans/slot_lookup_all18_v1). An entity that is not verified stays
    unresolved, as before, and gets a warning. Returns the lookups in table
    order and the warnings. Entities are looked up concurrently. Raises
    OpenTargetsError when the search itself fails.

    known holds names already verified before the table, keyed by
    (normalized mention, type): such an entity takes that lookup as it is.
    """
    named = [
        entity for entity in slots.entities
        if entity.role == "named" and entity.type in _LOOKUP_TYPES
    ]
    if not named:
        return [], []

    def one(entity: SlotEntity) -> tuple[EntityLookup, str | None]:
        found = (known or {}).get((_norm(entity.mention), entity.type))
        if found is not None:
            return found.model_copy(update={"mention": entity.mention}), None
        return _look_up_one(entity, search)

    with ThreadPoolExecutor(max_workers=min(4, len(named))) as pool:
        results = list(pool.map(one, named))
    return [lookup for lookup, _ in results], [warning for _, warning in results if warning]


# ---------------------------------------------------------------- names first

# Looking the question's names up before the table is filled: one short model
# call lists the named diseases, targets and drugs with English names, the
# program looks them up with the same exact-name rule, and the table call gets
# what was verified. Verified names are then used as they are. Unverified
# names get no closest hits: when near hits went back to the model, 胰臟癌
# drifted onto three different diseases (outputs/plans/slot_lookup_all18_v1).


class NameCandidate(BaseModel):
    mention: str = Field(min_length=1)
    type: Literal["disease", "target", "drug"]
    # Other names the question writes for the same entity (an abbreviation,
    # a name in another language, a bracketed name).
    aliases: list[str] = Field(default_factory=list)
    english_names: list[str] = Field(default_factory=list)


class NamesFirstStep(BaseModel):
    duration_seconds: float = 0.0
    raw_response: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    names: list[NameCandidate] = Field(default_factory=list)
    # Names not looked up, with the reason: not in the question, or written
    # only as part of a group name ("KRAS pathway").
    dropped: list[str] = Field(default_factory=list)
    lookups: list[EntityLookup] = Field(default_factory=list)
    lookup_seconds: float | None = None
    # One more call when a name did not pick out exactly one entry: the model
    # is told which names failed and how (several entries share the name, or
    # none has it), never the entries themselves, and gives other names.
    retried: list[str] = Field(default_factory=list)
    retry_raw_response: str | None = None
    retry_seconds: float | None = None
    # When a disease's English names name more than one Open Targets disease
    # (on unless SLOT_SHARED_NAME_CHOICE=off), the model sees what each one
    # is and what data it holds for the question, and picks one. A name the
    # question itself writes that only one disease carries ("PDAC") is taken
    # instead.
    shared_names: list[str] = Field(default_factory=list)
    # mention -> the ids of every disease its names fit (before any is
    # dropped or chosen); copied onto the mention's verified lookup.
    same_name_ids: dict[str, list[str]] = Field(default_factory=dict)
    choice_raw_response: str | None = None
    choice_seconds: float | None = None
    # Short Open Targets profiles of the verified entities, by mention
    # (on unless SLOT_ENTITY_PROFILES=off): background for the model, not a
    # condition.
    profiles: dict[str, str] = Field(default_factory=dict)
    profile_seconds: float | None = None
    note: str = ""
    errors: list[str] = Field(default_factory=list)


def names_first_enabled() -> bool:
    """On unless SLOT_NAMES_FIRST=off. With an injected agent and no name
    agent (tests) the step is skipped, so tests make no extra calls."""
    return os.getenv("SLOT_NAMES_FIRST", "on").strip().lower() not in {"off", "0", "false", "no"}


def build_name_prompt() -> str:
    return """You read one biomedical research question and list the diseases, targets
(genes/proteins) and drugs it names, so a program can look them up in Open
Targets before the question is planned. Do not answer or plan the question.

Return exactly one JSON object and nothing else:
{"names": [{"mention": "<copied exactly from the question>", "type": "disease"|"target"|"drug", "aliases": [], "english_names": ["<name>", ...]}]}
- english_names: up to three English names Open Targets may use for it, most
  likely first: the English disease name (胃癌 -> gastric carcinoma, gastric
  cancer), the official gene symbol of a target (HER2 -> ERBB2), the generic
  name of a drug. The first names the entity as the question does, not a
  subtype of it or a broader group.
- A gene written with mutations is the gene only: "BRAF V600E" is mention "BRAF".
- An isoform keeps its mention ("CLDN18.2"); its gene symbol is CLDN18.
- List each entity once. If the question writes the same entity with more
  than one name (an abbreviation, a name in another language, a bracketed
  name), mention is the first name and aliases holds the others, each copied
  exactly from the question.
- Leave out families, pathways, tissues and other groups, and a name written
  only as part of a group name ("the X pathway", "the X family").
"""

# Words that make a name part of a group name when they follow it.
GROUP_WORDS = (
    "pathway", "family", "families", "signaling", "signalling",
    "通路", "路徑", "途徑", "家族", "訊號", "信號",
)


def only_in_group_name(question: str, mention: str) -> bool:
    """True when every place the question writes `mention` is followed by a
    group word ("KRAS pathway", "kinase 家族"): the question names the group,
    not the entity, so the entity is not looked up on its own."""
    text, name = _norm(question), _norm(mention)
    if not name:
        return False
    starts = [m.start() for m in re.finditer(re.escape(name), text)]
    if not starts:
        return False
    for start in starts:
        after = text[start + len(name):].lstrip(" -‐–")
        if not after.startswith(GROUP_WORDS):
            return False
    return True


def _parse_names(text: str) -> list[NameCandidate]:
    decoder = json.JSONDecoder()
    for index in (i for i, ch in enumerate(text) if ch == "{"):
        try:
            value, _ = decoder.raw_decode(text[index:])
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict) and isinstance(value.get("names"), list):
            names = []
            for item in value["names"]:
                try:
                    names.append(NameCandidate.model_validate(item))
                except ValidationError:
                    continue
            return names
    raise ValueError("model response did not contain a names JSON object")


_RETRY_STATUSES = {"ambiguous", "not_found"}
# Diseases a name can mean that are looked up and shown for the choice.
_MOST_CANDIDATES = 4
# The ontology term every cancer sits under in Open Targets (MONDO "cancer").
# "pancreatic neoplasm" covers benign tumours too and is not under it;
# "malignant pancreatic neoplasm" and the carcinomas are.
CANCER_TERM_ID = "MONDO_0004992"
_CANCER_WORDS = ("癌", "惡性", "cancer", "carcinoma", "malignan")
_PRECANCER_WORDS = ("癌前", "precancer", "pre-cancer", "premalignan")


def _says_cancer(name: NameCandidate) -> bool:
    """The question's own words for this disease name a cancer, not any
    tumour (胰臟癌, pancreatic cancer, carcinoma); a precancerous condition
    does not count."""
    for written in [name.mention, *name.aliases]:
        text = written.lower()
        for word in _PRECANCER_WORDS:
            text = text.replace(word, "")
        if any(word in text for word in _CANCER_WORDS):
            return True
    return False


# Evidence types a question asks about, for the disease term choice. Wider
# than _EVIDENCE_TYPE_WORDS (a condition the table must state): here a word
# only says which data a term should hold.
_CHOICE_TYPE_WORDS: dict[str, tuple[str, ...]] = {
    "genetic_association": _EVIDENCE_TYPE_WORDS["genetic_association"] + ("遺傳", "genetic"),
    "somatic_mutation": _EVIDENCE_TYPE_WORDS["somatic_mutation"],
    "rna_expression": _EVIDENCE_TYPE_WORDS["rna_expression"] + ("表現資料",),
    "literature": _EVIDENCE_TYPE_WORDS["literature"],
    "animal_model": _EVIDENCE_TYPE_WORDS["animal_model"],
    "affected_pathway": _EVIDENCE_TYPE_WORDS["affected_pathway"],
}


def asked_evidence_types(question: str) -> list[str]:
    text = _norm(question)
    return [t for t, words in _CHOICE_TYPE_WORDS.items() if _says(text, words)]


def _data_profile(
    record: dict | None,
    named_targets: list[tuple[str, str]],
    named_drugs: list[tuple[str, dict[str, str]]],
    types: list[str],
) -> list | None:
    """What a candidate term holds of the data the question asks about, one
    entry per thing asked: for each named target, the evidence types it has
    a score on (only the types the question names, when it names any); for
    each type the question names without naming a target, how many of the
    term's strongest targets on it have a score; for each named drug,
    whether the term has its record. None when the record is missing."""
    if not record:
        return None
    profile: list = []
    rows = {
        row["target"]["id"]: row
        for row in (record.get("named") or {}).get("rows") or [] if row.get("target")
    }
    for _, target_id in named_targets:
        scored = {
            s["id"] for s in (rows.get(target_id) or {}).get("datatypeScores") or []
            if (s.get("score") or 0) > 0
        }
        profile.append(frozenset(scored & set(types)) if types else frozenset(scored))
    if not named_targets:
        counts = record.get("type_counts") or {}
        profile += [counts.get(t, 0) for t in types]
    profile += [1 if record.get("id") in stages else 0 for _, stages in named_drugs]
    return profile


def _less_data(profile: list | None, others: list[list | None]) -> bool:
    """Another term holds all of this one's asked data and more: a superset
    of evidence types for every named target, at least as many targets per
    asked type and every named drug's record, with more somewhere."""
    if not profile:
        return False
    return any(
        other is not None and other != profile
        and all(mine <= theirs for mine, theirs in zip(profile, other))
        for other in others
    )


def _outside_cancer(record: dict | None) -> bool:
    """A candidate the ontology places outside cancer. A record without
    ancestor ids cannot tell, and is kept."""
    if not record or "ancestors" not in record:
        return False
    return record.get("id") != CANCER_TERM_ID and CANCER_TERM_ID not in (record.get("ancestors") or [])


def _retry_request(lookups: list[EntityLookup]) -> str:
    lines = ["These names did not pick out exactly one Open Targets entry:"]
    for lookup in lookups:
        tried = ", ".join(repr(name) for name in lookup.tried) or "no English name"
        why = (
            f"several {lookup.entity_type}s share the name"
            if lookup.status == "ambiguous"
            else f"no {lookup.entity_type} has the name"
        )
        lines.append(f"- {lookup.mention} ({lookup.entity_type}): tried {tried}; {why}")
    lines.append(
        "For each, give up to three other English names Open Targets may use, "
        "the most precise first, in the same JSON format. Do not repeat a name "
        "already tried."
    )
    return "\n".join(lines)


def _chosen_lookup(lookup: EntityLookup, name: str, hit: dict[str, str]) -> EntityLookup:
    """The lookup verified on one disease that carries `name`."""
    same = _normalized_entity_name(hit["name"]) == _normalized_entity_name(name)
    return EntityLookup(
        mention=lookup.mention, entity_type="disease", status="verified",
        tried=[name], entity_id=hit["id"], canonical_name=hit["name"],
        matched_on="name" if same else "synonym",
    )


def _choice_request(shared: list[tuple[str, list[str], list[str]]], aliases: dict[str, list[str]]) -> str:
    """shared: (mention, the English names tried, one line per disease they name)."""
    lines = [
        "The English names of these diseases name more than one Open Targets "
        "disease. Each is listed with what it is and the data Open Targets holds "
        "on it for this question. For each, choose the disease to plan with.",
        "Take a disease that is what the question means. Among those, the data "
        "decide first: when only some of them have data on what the question "
        "asks about (a target or drug it names, a kind of evidence it names such "
        "as expression, somatic mutation or literature, drug records when it asks "
        "about drugs), take one of those. Only when their data on it are alike, "
        "take the one as wide as the question's own word.",
    ]
    for mention, names, described in shared:
        also = aliases.get(mention) or []
        written = f" (also written {', '.join(also)})" if also else ""
        tried = ", ".join(repr(name) for name in names)
        lines.append(f"- {mention}{written}: {tried} name these diseases:")
        lines += [f"  - {line}" for line in described]
    lines.append(
        "Choose only from the diseases listed. Return exactly one JSON object and "
        'nothing else: {"choice": [{"mention": "<mention>", "id": "<chosen id>"}]}'
    )
    return "\n".join(lines)


def _parse_choice(text: str) -> dict[str, str]:
    """normalized mention -> chosen id, from the choice reply."""
    decoder = json.JSONDecoder()
    for index in (i for i, ch in enumerate(text) if ch == "{"):
        try:
            value, _ = decoder.raw_decode(text[index:])
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict) and isinstance(value.get("choice"), list):
            return {
                _norm(str(item["mention"])): str(item["id"]).strip()
                for item in value["choice"]
                if isinstance(item, dict) and item.get("mention") and item.get("id")
            }
    raise ValueError("model response did not contain a choice JSON object")


def _name_note(lookups: list[EntityLookup], aliases: dict[str, list[str]] | None = None) -> str:
    if not lookups:
        return ""
    lines = ["Names in this question, looked up in Open Targets before this table:"]
    for lookup in lookups:
        also = (aliases or {}).get(lookup.mention) or []
        written = f"; also written {', '.join(also)}" if also else ""
        head = f"- {lookup.mention} ({lookup.entity_type}{written}): "
        if lookup.status == "verified":
            lines.append(
                head + f"verified as {lookup.canonical_name} ({lookup.entity_id}); "
                f"write english_name \"{lookup.canonical_name}\""
            )
        else:
            tried = ", ".join(repr(name) for name in lookup.tried) or "no English name"
            lines.append(head + f"not verified (tried {tried}); write your own english_name")
    lines.append(
        "Write each mention exactly as the question does; names listed together "
        "are one entity. This list covers only named diseases, targets and drugs: "
        "still add the context entities the instructions ask for."
    )
    return "\n".join(lines)


class CachedSearch:
    """One Open Targets search per (name, type) for a planner's lifetime."""

    def __init__(self, search: EntitySearch) -> None:
        self._search = search
        self._cache: dict[tuple[str, str], list[dict[str, str]]] = {}

    def __call__(self, name: str, entity_type: str) -> list[dict[str, str]]:
        key = (name.strip().lower(), entity_type)
        if key not in self._cache:
            self._cache[key] = self._search(name, entity_type)
        return self._cache[key]


def default_entity_search() -> EntitySearch | None:
    """Open Targets search unless SLOT_ENTITY_LOOKUP turns the lookup off."""
    if os.getenv("SLOT_ENTITY_LOOKUP", "on").strip().lower() in {"off", "0", "false", "no"}:
        return None
    return search_entity_candidates


# ---------------------------------------------------------------- model step


def build_slot_prompt() -> str:
    """Model instructions, generated from the path index so they cannot drift."""

    hops = "\n".join(
        f"    {before} -> {after}: {OPERATION_TABLE[op].path_role.meaning}"
        for (before, after), op in sorted(DEFAULT_HOPS.items())
    )
    checks = "\n".join(
        f"    {name} (a named {entity_type}): {OPERATION_TABLE[op].path_role.meaning}"
        for (entity_type, name), op in sorted(CHECK_INDEX.items())
    )
    attributes = "\n".join(
        f"    {name} (of {entity_type} rows): {OPERATION_TABLE[op].path_role.meaning}"
        for (entity_type, name), op in sorted(ATTRIBUTE_INDEX.items())
    )
    combines = "\n".join(
        f"    {name} (paths of {' -> '.join(types)}): {OPERATION_TABLE[op].path_role.meaning}"
        for (name, types), op in sorted(COMBINE_INDEX.items())
    )
    filters = "\n".join(
        f"    {name}: {meaning}"
        + (f" (values: {', '.join(FILTER_VALUES[name])})" if name in FILTER_VALUES else "")
        for name, meaning in sorted(FILTER_MEANINGS.items())
    )
    classifies = "\n".join(
        f"    {rule} (of {row_type} rows): {OPERATION_TABLE[op].path_role.meaning}"
        for (row_type, rule), op in sorted(CLASSIFY_INDEX.items())
    )
    counts = "\n".join(
        f"    by {field} (of {row_type} rows; the groups are "
        f"{OPERATION_TABLE[op].path_role.object_type} rows): "
        f"{OPERATION_TABLE[op].path_role.meaning}"
        for (row_type, field), op in sorted(COUNT_FIELDS.items())
    )
    analyses = "\n".join(
        f"    {name} (on {OPERATION_TABLE[op].path_role.subject_type} rows): "
        f"{OPERATION_TABLE[op].path_role.meaning}"
        for name, op in sorted(ANALYSIS_INDEX.items())
    )
    metrics = ", ".join(sorted(_METRIC_REQUIREMENTS))
    example = json.dumps(
        {
            "entities": [
                {"mention": "asthma", "type": "disease", "english_name": "asthma", "variants": []}
            ],
            "paths": [{"start": "asthma", "types": ["disease", "target"]}],
            "combine": [],
            "filters": [],
            "ranking": [
                {
                    "on_type": "target",
                    "metric": "overall_association_score",
                    "direction": "descending",
                }
            ],
            "checks": [],
            "evidence": [],
            "classify": [],
            "count": [],
            "analyses": [],
        },
        ensure_ascii=False,
    )
    return f"""You read one biomedical research question and fill a small table.
Do not write a plan, step IDs, dependencies, outputs, sources or safeguards; a
program builds those from the table. Do not retrieve anything.

Return exactly one JSON object with these keys and nothing else:
{{"entities": [...], "paths": [...], "combine": [...], "filters": [...], "ranking": [...], "checks": [...], "evidence": [...], "classify": [...], "count": [...], "analyses": [...]}}

entities: every disease, target (gene/protein) or drug the question names.
  {{"mention": "<copied exactly from the question>", "type": "disease"|"target"|"drug", "english_name": "<name used in Open Targets>", "variants": [], "aliases": [], "role": "named"}}
  - english_name is the name a program looks the entity up by in Open
    Targets, which is English: the English disease name (胃癌 -> gastric
    carcinoma), the official gene symbol of a target (HER2 -> ERBB2), the
    generic name of a drug.
  - List each entity once. If the question names the same entity again with
    another name, put that name in aliases.
  - A bracketed alias written right after a name stays in the same mention:
    "X（Y, Z）" is one entity whose mention is "X（Y, Z）".
  - A family, pathway or tissue group named only to scope the question
    (e.g. "the kinase family", "a pathway", "normal tissues") is a context
    entity: {{"mention": "...", "type": "target"|"mechanism"|"tissue", "role": "context"}}.
  - A gene named with mutations is one target. mention is the gene only;
    list each mutation as written in variants, e.g. {{"mention": "BRAF", "type": "target", "variants": ["V600E"]}}.
paths: what the question asks to list, as the entity types walked from a named entity.
  {{"start": "<mention of a named entity>", "types": ["<start type>", "<next type>", ...]}}
  Allowed hops:
{hops}
  Use one hop unless the question walks through an intermediate type.
  clinical_trial rows (「臨床」) are trial records. Walk through them only when
  the question asks about clinical trials, clinical development or stopped
  trials; never as a step to reach drugs otherwise.
  A question that only asks facts about named entities needs no path; put
  those facts in evidence with of_type set to the named entities' type.
  A question with two separate asks from the same entity has two paths.
  Named entities that pick out a middle node, as examples or by name ("drugs
  for X, such as A and B", "the X drugs A and B"), go in via:
  {{"start": "X", "types": [...], "via": ["A", "B"]}}.
  A question about the link between two named entities (the association of
  A with B) is one hop that ends at B: {{"start": "A", "types": [...], "end": "B"}}.
  The same question about several named entities with one named end has one
  such path per entity.
  A named entity the question only asks about inside a result ("is X the
  strongest?", "is X one of them?") is not a path start; use checks.
combine: what to do with path results beyond listing them.
  {{"kind": "<kind>", "paths": [<index into paths, starting at 0>]}}
  Kinds:
{combines}
  Use join_path when the question asks for the last rows of a multi-hop path
  on the basis of the earlier links, so every edge must stay attached.
  Use intersect when the question asks what several named entities have in
  common: give each entity its own path, then combine those paths.
filters: conditions the question states on result rows.
  {{"name": "<filter>", "on_type": "<row type, or association for the link itself>", "value": true}}
  association rows exist only for a path that ends at a named entity. A
  score of a listed row (its association or genetic score with the start
  disease) belongs to that row: the targets of a disease take on_type target.
  Filters:
{filters}
ranking: only when the question asks to order results or how strong they are.
  {{"on_type": "<type of the rows ordered>", "metric": "<one of: {metrics}>", "direction": "descending"|"ascending"}}
checks: a yes/no or position question about a named entity.
  {{"kind": "<kind>", "entity": "<mention of the named entity>"}}
  Kinds:
{checks}
evidence: extra facts the question asks for about result rows. How strong the
  results are is a ranking, not evidence.
  {{"attribute": "<attribute>", "of_type": "<type of the rows>"}}
  Attributes:
{attributes}
classify: sort rows into categories, only when the question asks for
  categories, types or reasons. The rows may also be records an evidence
  attribute fetches for result rows.
  {{"on_type": "<type of the rows or records>", "rule": "<rule>"}}
  Rules:
{classifies}
count: count rows per value, only when the question asks how many, a
  distribution or a proportion. The groups become rows that a ranking can
  order (the categories of drugs are mechanism rows).
  {{"on_type": "<type of the rows>", "by": "<field>"}}
  Fields:
{counts}
analyses: a named analysis the question asks for; the program adds the
  evidence each one needs.
  {{"name": "<analysis>"}}
  Analyses:
{analyses}
Use [] for anything the question does not ask. Do not add filters, thresholds,
rankings, checks or evidence that the question does not state; a fact about a
named start entity (it is a cancer) is not a filter.

Example (not from the evaluation set)
Question: Which targets are associated with asthma, and which are most strongly associated?
Answer: {example}
"""


_LIST_FIELDS = (
    "entities", "paths", "combine", "filters", "ranking", "checks", "evidence",
    "classify", "count", "analyses",
)


_METRIC_SYNONYMS = {
    alias: canonical
    for canonical, aliases in RANKING_KEY_EQUIVALENCES.items()
    for alias in aliases
    if alias != canonical
}


def _normalize_slot_payload(payload: dict[str, Any]) -> list[str]:
    """Unambiguous form fixes only; each one is recorded.

    * a single object written where a list belongs is wrapped in a list;
    * a reviewed metric synonym becomes its canonical name;
    * a gene written together with its listed mutations ("KRAS G12C／G12D")
      keeps only the gene, which is the text before the first mutation.
    """
    notes = []
    for field in _LIST_FIELDS:
        if isinstance(payload.get(field), dict):
            payload[field] = [payload[field]]
            notes.append(f"{field}: wrapped a single object in a list")
    for item in payload.get("ranking") or []:
        if isinstance(item, dict) and item.get("metric") in _METRIC_SYNONYMS:
            canonical = _METRIC_SYNONYMS[item["metric"]]
            notes.append(f"ranking: {item['metric']} -> {canonical}")
            item["metric"] = canonical
    for entity in payload.get("entities") or []:
        if not isinstance(entity, dict):
            continue
        mention, variants = entity.get("mention"), entity.get("variants") or []
        if not isinstance(mention, str) or not variants:
            continue
        positions = [mention.find(v) for v in variants if isinstance(v, str) and v in mention]
        if positions:
            gene = mention[: min(positions)].strip(" ／/,，、-")
            if gene:
                notes.append(f"entities: {mention!r} -> gene {gene!r} with variants {variants}")
                entity["mention"] = gene
                for path in payload.get("paths") or []:
                    if isinstance(path, dict) and path.get("start") == mention:
                        path["start"] = gene
    return notes


def _extract_slot_payload(text: str) -> dict[str, Any]:
    decoder = json.JSONDecoder()
    found: list[dict[str, Any]] = []
    for index, character in enumerate(text):
        if character != "{":
            continue
        try:
            value, _ = decoder.raw_decode(text[index:])
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            found.append(value)
    for candidate in reversed(found):
        if {"entities", "paths"}.issubset(candidate):
            return candidate
    raise ValueError("model response did not contain a slot table JSON object")


class DirectJsonSlotAgent:
    """One model call per attempt; Python parses and validates the table."""

    def __init__(self, model: Any) -> None:
        self._model = model

    def invoke(self, request: dict[str, Any], config: dict | None = None) -> dict:
        from natural_language_planner import _message_text

        messages = [
            {"role": "system", "content": build_slot_prompt()},
            *request.get("messages", []),
        ]
        response = self._model.invoke(messages, config=config)
        return {"text": _message_text(response), "messages": [response]}


class DirectJsonNameAgent(DirectJsonSlotAgent):
    """The names-first call: lists the question's named entities."""

    def invoke(self, request: dict[str, Any], config: dict | None = None) -> dict:
        from natural_language_planner import _message_text

        messages = [{"role": "system", "content": build_name_prompt()}, *request.get("messages", [])]
        response = self._model.invoke(messages, config=config)
        return {"text": _message_text(response), "messages": [response]}


class SlotAttempt(BaseModel):
    attempt: int
    duration_seconds: float
    raw_response: str | None = None
    slots: QuerySlots | None = None
    errors: list[str] = Field(default_factory=list)
    normalizations: list[str] = Field(default_factory=list)
    input_tokens: int | None = None
    output_tokens: int | None = None
    entity_lookups: list[EntityLookup] = Field(default_factory=list)
    lookup_seconds: float | None = None
    lookup_error: str | None = None


class SlotPlannerReport(BaseModel):
    schema_version: Literal["1.0"] = "1.0"
    planner_mode: Literal["slots"] = "slots"
    question: str
    acceptance_case_id: str | None = None
    model: str
    status: Literal["passed", "failed"]
    attempts: list[SlotAttempt] = Field(default_factory=list)
    # Names looked up before the table (on unless SLOT_NAMES_FIRST=off), else None.
    names_first: NamesFirstStep | None = None
    slots: QuerySlots | None = None
    # Name lookups of the accepted table; entities not verified stay
    # unresolved in the plan, with the reason in lookup_warnings.
    entity_lookups: list[EntityLookup] = Field(default_factory=list)
    lookup_warnings: list[str] = Field(default_factory=list)
    assembly_notes: list[str] = Field(default_factory=list)
    final_plan: QueryManifestV2 | None = None
    plan_step_count: int | None = None
    slot_acceptance: SlotAcceptanceResult | None = None
    plan_acceptance: PlanAcceptanceResult | None = None
    operation_rules: OperationRuleEvaluation | None = None
    execution_compile_problems: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    total_duration_seconds: float
    evidence_collection_started: Literal[False] = False
    executed_retrieval_tools: list[str] = Field(default_factory=list)
    generated_at: datetime


def configured_model_label() -> str:
    provider = os.getenv("LLM_PROVIDER", "ollama").strip().lower()
    name = {
        "ollama": os.getenv("OLLAMA_MODEL", ""),
        "anthropic": os.getenv("ANTHROPIC_MODEL", ""),
        "nim": os.getenv("NIM_MODEL", ""),
    }.get(provider, "")
    return f"{provider}:{name}" if name else provider


def slot_reasoning_effort() -> str | None:
    """Reasoning effort for the table call on NIM (default "low").

    The table is small, so long hidden reasoning only adds latency: on the
    configured NIM model, low effort matched the question-set labels in 17 of
    18 runs at 4-17 s typical, versus up to 120 s with default reasoning.
    Set SLOT_PLANNER_REASONING_EFFORT=default to send no setting.
    """
    if os.getenv("LLM_PROVIDER", "ollama").strip().lower() != "nim":
        return None
    effort = os.getenv("SLOT_PLANNER_REASONING_EFFORT", "low").strip().lower()
    return None if effort in {"", "default", "none"} else effort


def slot_reasoning_budget() -> int | None:
    """Cap on hidden reasoning tokens for the table call on NIM (default 1000).

    Low effort alone did not bound the reasoning. In three runs of set v1.6 it
    wrote 70k-91k output tokens for the 18 questions and up to 27k for one
    call, and the runs took 819-1265 s. With a 1000-token budget the same
    questions wrote 27k tokens, every plan was runnable, and 14 of 15 passed
    the answer sheet, the same as uncapped. With thinking off, only 10 of 15
    passed (2026-11-25).
    NIM honours chat_template_kwargs.reasoning_budget: the reply is the budget
    plus the table. Set SLOT_PLANNER_REASONING_BUDGET=default to send none.
    """
    if os.getenv("LLM_PROVIDER", "ollama").strip().lower() != "nim":
        return None
    raw = os.getenv("SLOT_PLANNER_REASONING_BUDGET", "1000").strip().lower()
    if raw in {"", "default", "none", "off", "0"}:
        return None
    budget = int(raw)
    if budget < 1:
        raise ValueError("SLOT_PLANNER_REASONING_BUDGET must be a positive integer")
    return budget


def check_assembled_plan(
    plan: QueryManifestV2,
    acceptance_case: PlannerAcceptanceCase | None = None,
) -> tuple[OperationRuleEvaluation, list[str], PlanAcceptanceResult | None]:
    """Operation rules, execution compile check and (optionally) the plan rubric."""
    from execution.compiler import PlanRefusedError, compile_plan

    rules = evaluate_operation_rules(plan)
    try:
        compile_plan(plan)
        compile_problems: list[str] = []
    except PlanRefusedError as exc:
        compile_problems = exc.problems
    rubric = evaluate_plan(acceptance_case, plan) if acceptance_case else None
    return rules, compile_problems, rubric


def _plan_rule_problems(plan: QueryManifestV2) -> list[str]:
    """Hard operation-rule findings and compile problems, worded for a fix-up.

    Only runtime checks: the acceptance rubric is never shown to the model.
    """
    rules, compile_problems, _ = check_assembled_plan(plan)
    mentions = {entity.entity_ref: entity.mention for entity in plan.entities}
    problems = []
    for finding in rules.findings:
        if finding.severity != "hard_error":
            continue
        named = [f"{ref} = {mentions[ref]!r}" for ref in finding.missing if ref in mentions]
        problems.append(
            f"plan: {finding.problem} {finding.required_correction}"
            + (f" ({'; '.join(named)}: write the mention exactly as the question does)"
               if named else "")
        )
    problems.extend(f"plan: {problem}" for problem in compile_problems)
    if not rules.passed and not problems:
        problems.append("plan: the assembled plan fails the operation rules")
    return problems


_DEFAULT_SEARCH: Any = object()


class SlotPlanner:
    """Fill the table with one model call (plus up to two fix-ups), then assemble.

    entity_search looks the table's named entities up before assembly; by
    default it is the Open Targets search when the configured model is used,
    and off when an agent is injected (tests), unless one is passed.
    """

    def __init__(
        self,
        agent=None,
        timeout_cleanup=None,
        model_label: str | None = None,
        entity_search: EntitySearch | None = _DEFAULT_SEARCH,
        names_first: bool | None = None,
        name_agent=None,
        entity_profiles: bool | None = None,
        profile_fetch=None,
        shared_name_choice: bool | None = None,
        choice_fetch=None,
        stage_fetch=None,
        broad_fetch=None,
    ):
        if entity_search is _DEFAULT_SEARCH:
            entity_search = default_entity_search() if agent is None else None
        self.entity_search = CachedSearch(entity_search) if entity_search is not None else None
        self.names_first = names_first_enabled() if names_first is None else names_first
        self.name_agent = name_agent
        from entity_profiles import (
            fetch_disease_choice,
            fetch_drug_stages,
            fetch_profile,
            profiles_enabled,
            shared_name_choice_enabled,
        )

        self.entity_profiles = profiles_enabled() if entity_profiles is None else entity_profiles
        if profile_fetch is None and agent is None:
            profile_fetch = fetch_profile
        self.profile_fetch = profile_fetch
        self.shared_name_choice = (
            shared_name_choice_enabled() if shared_name_choice is None else shared_name_choice
        )
        if choice_fetch is None and agent is None:
            choice_fetch = fetch_disease_choice
        self.choice_fetch = choice_fetch
        if stage_fetch is None and agent is None:
            stage_fetch = fetch_drug_stages
        self.stage_fetch = stage_fetch
        if broad_fetch is None and agent is None:
            from query_opentargets import broad_synonym_carriers

            broad_fetch = broad_synonym_carriers
        self.broad_fetch = broad_fetch
        effort = budget = None
        if agent is None:
            from model_factory import get_chat_model

            model = get_chat_model()
            effort = slot_reasoning_effort()
            budget = slot_reasoning_budget()
            settings: dict[str, Any] = {}
            if effort:
                settings["reasoning_effort"] = effort
            if budget:
                settings["extra_body"] = {"chat_template_kwargs": {"reasoning_budget": budget}}
            if settings:
                model = model.bind(**settings)
            agent = DirectJsonSlotAgent(model)
            if self.name_agent is None:
                self.name_agent = DirectJsonNameAgent(model)
            if timeout_cleanup is None and os.getenv("LLM_PROVIDER", "ollama").strip().lower() == "ollama":
                from natural_language_planner import _cleanup_ollama_after_timeout

                timeout_cleanup = _cleanup_ollama_after_timeout
        self.agent = agent
        self.timeout_cleanup = timeout_cleanup
        notes = [f"reasoning_effort={effort}" if effort else "",
                 f"reasoning_budget={budget}" if budget else ""]
        notes = [note for note in notes if note]
        self.model_label = model_label or (
            configured_model_label() + (f" ({', '.join(notes)})" if notes else "")
        )

    def _names_first(self, question: str, timeout: float) -> NamesFirstStep:
        """List, look up and describe the question's names before the table."""
        from natural_language_planner import (
            ModelAttemptTimeout,
            _invoke_with_deadline,
            _usage_from_result,
        )

        step = NamesFirstStep()
        started = perf_counter()
        try:
            result = _invoke_with_deadline(
                self.name_agent,
                {"messages": [{"role": "user", "content": question}]},
                timeout,
                self.timeout_cleanup,
            )
            usage = _usage_from_result(result)
            step.input_tokens = usage["input_tokens"]
            step.output_tokens = usage["output_tokens"]
            step.raw_response = result.get("text")
            names = _parse_names(step.raw_response or "")
        except (ModelAttemptTimeout, ValueError) as exc:
            step.errors.append(f"{type(exc).__name__}: {exc}")
            step.duration_seconds = perf_counter() - started
            return step
        step.duration_seconds = perf_counter() - started
        in_question = _norm(question)
        seen: set[tuple[str, str]] = set()
        for name in names:
            key = (_norm(name.mention), name.type)
            if key[0] not in in_question:
                step.dropped.append(f"{name.mention}: not in the question")
                continue
            if only_in_group_name(question, name.mention):
                step.dropped.append(f"{name.mention}: written only as part of a group name")
                continue
            if key in seen:
                continue
            seen.add(key)
            name.aliases = [
                alias for alias in dict.fromkeys(name.aliases)
                if _norm(alias) in in_question and _norm(alias) != key[0]
            ]
            step.names.append(name)
        entities = [
            SlotEntity(
                mention=name.mention,
                type=name.type,
                english_name=(name.english_names or [""])[0],
                # The model's other English names first, then the question's
                # own other names (only Latin-letter names are searched).
                aliases=[*name.english_names[1:3], *name.aliases],
            )
            for name in step.names
        ]
        if not entities:
            return step
        lookup_started = perf_counter()
        try:
            step.lookups, _ = lookup_entities(
                QuerySlots(entities=entities, paths=[]), self.entity_search
            )
        except OpenTargetsError as exc:
            step.errors.append(f"lookup skipped: {type(exc).__name__}: {exc}")
        step.lookup_seconds = perf_counter() - lookup_started
        if self.shared_name_choice and self.choice_fetch is not None:
            self._choose_disease_terms(question, step, timeout)
            step.lookups = [
                lookup.model_copy(update={"same_name_ids": step.same_name_ids[lookup.mention]})
                if lookup.entity_type == "disease" and lookup.status == "verified"
                and lookup.mention in step.same_name_ids
                else lookup
                for lookup in step.lookups
            ]
        failed =[lookup for lookup in step.lookups if lookup.status in _RETRY_STATUSES]
        if failed:
            self._retry_names(question, step, failed, timeout)
        step.note = _name_note(step.lookups, {name.mention: name.aliases for name in step.names})
        if self.entity_profiles and self.profile_fetch is not None:
            self._profiles(step)
        return step

    def _profiles(self, step: NamesFirstStep) -> None:
        """Fetch and describe the verified entities; add them to the note."""
        from entity_profiles import describe

        started = perf_counter()
        verified = [lookup for lookup in step.lookups if lookup.status == "verified"]

        def one(lookup: EntityLookup) -> tuple[str, str | None, str | None]:
            try:
                record = self.profile_fetch(lookup.entity_type, lookup.entity_id)
                return lookup.mention, describe(lookup.entity_type, record), None
            except Exception as exc:  # a missing profile never stops planning
                return lookup.mention, None, f"profile {lookup.mention}: {type(exc).__name__}: {exc}"

        if verified:
            with ThreadPoolExecutor(max_workers=min(4, len(verified))) as pool:
                for mention, text, error in pool.map(one, verified):
                    if text:
                        step.profiles[mention] = text
                    if error:
                        step.errors.append(error)
        step.profile_seconds = perf_counter() - started
        if step.profiles:
            lines = [
                "Background on these entities from Open Targets, to read the "
                "question with. It adds no condition: fill the table only with "
                "what the question asks."
            ]
            lines += [f"- {mention}: {text}" for mention, text in step.profiles.items()]
            step.note = f"{step.note}\n\n" + "\n".join(lines)

    def _disease_candidates(
        self, name: NameCandidate, step: NamesFirstStep
    ) -> tuple[list[str], list[tuple[str, dict[str, str]]]]:
        """The English names tried and the diseases they name, each with the
        name that reached it, at most _MOST_CANDIDATES: first the diseases a
        name names exactly, then the narrower diseases that list a name as a
        broad synonym (exocrine pancreatic carcinoma for "pancreatic cancer"),
        so a term the model gave no name for can still be chosen."""
        written = [alias for alias in name.aliases if any(c.isascii() and c.isalpha() for c in alias)]
        names = list(dict.fromkeys(n.strip() for n in [*name.english_names[:3], *written] if n.strip()))
        found: dict[str, tuple[str, dict[str, str]]] = {}
        hits_by_name: dict[str, list[dict]] = {}
        for english in names:
            try:
                hits_by_name[english] = self.entity_search(english, "disease")
            except OpenTargetsError as exc:
                step.errors.append(f"disease terms {name.mention}: {type(exc).__name__}: {exc}")
                continue
            for hit in _named_exactly(hits_by_name[english], english):
                found.setdefault(hit["id"], (english, hit))
        if self.broad_fetch is not None:
            for english, hits in hits_by_name.items():
                try:
                    narrower = self.broad_fetch(hits, english)
                except OpenTargetsError as exc:
                    step.errors.append(f"broad synonyms {name.mention}: {type(exc).__name__}: {exc}")
                    continue
                for hit in narrower:
                    found.setdefault(hit["id"], (english, _brief(hit)))
        return names, list(found.values())[:_MOST_CANDIDATES]

    def _choose_disease_terms(self, question: str, step: NamesFirstStep, timeout: float) -> None:
        """When a disease's English names name more than one Open Targets
        disease (胰臟癌: "pancreatic cancer" is two diseases, "pancreatic
        carcinoma" a third), look up what each one holds for this question
        and let the model choose with that in view: its associated targets
        and drug records, its strongest targets, its association with each
        target the question names and the stage of each drug it names. The
        candidates differ in exactly that: breast cancer has fifteen times
        the drug records of breast carcinoma, and only exocrine pancreatic
        carcinoma has expression evidence for CLDN18.

        When the question itself writes a name that only one disease carries
        ("PDAC"), that disease is taken and no choice is asked. When the
        question's word names a cancer (癌, cancer, carcinoma), a candidate
        the ontology places outside cancer ("pancreatic neoplasm", which
        covers benign tumours too) is dropped. Then a candidate is dropped
        when another holds all the data it holds on what the question asks
        and more (_data_profile): the program, not the model, rules out terms
        without the data, and the model only picks among the rest. If one
        candidate is left it is taken without a choice. Only a candidate can
        be taken; a bad reply or a failed fetch keeps the lookup as it was."""
        from entity_profiles import describe_choice
        from natural_language_planner import ModelAttemptTimeout, _invoke_with_deadline

        started = perf_counter()
        by_key = {(_norm(lookup.mention), lookup.entity_type): lookup for lookup in step.lookups}
        verified = [lookup for lookup in step.lookups if lookup.status == "verified"]
        named_targets = [
            (lookup.canonical_name or lookup.mention, lookup.entity_id)
            for lookup in verified if lookup.entity_type == "target"
        ]
        target_ids = [target_id for _, target_id in named_targets]
        drugs = [lookup for lookup in verified if lookup.entity_type == "drug"]
        types = asked_evidence_types(question)
        named_drugs: list[tuple[str, dict[str, str]]] | None = None
        shared: list[tuple[str, list[str], list[tuple[str, dict[str, str]]], list[str], str]] = []
        for name in step.names:
            if name.type != "disease":
                continue
            names, candidates = self._disease_candidates(name, step)
            if len(candidates) < 2:
                continue
            step.same_name_ids[name.mention] = [hit["id"] for _, hit in candidates]
            listed = _describe_hits([hit for _, hit in candidates])
            written = self._written_name_alone(name, step)
            if written is not None:
                variant, hit = written
                lookup = by_key.get((_norm(name.mention), "disease"))
                if lookup is not None:
                    step.lookups[step.lookups.index(lookup)] = _chosen_lookup(lookup, variant, hit)
                step.shared_names.append(
                    f"{name.mention}: its names fit {listed}; the question writes "
                    f"{variant!r}, which names only {hit['name']} ({hit['id']})"
                )
                continue
            if named_drugs is None:
                named_drugs = self._drug_stages(drugs, step)
            try:
                with ThreadPoolExecutor(max_workers=min(4, len(candidates))) as pool:
                    records = list(pool.map(
                        lambda found: (
                            self.choice_fetch(found[1]["id"], target_ids, types=types)
                            if types else self.choice_fetch(found[1]["id"], target_ids)
                        ),
                        candidates,
                    ))
            except Exception as exc:  # a failed fetch keeps the lookup
                step.errors.append(f"disease terms {name.mention}: {type(exc).__name__}: {exc}")
                continue
            dropped_note = ""
            if _says_cancer(name):
                outside = [found[1] for found, record in zip(candidates, records) if _outside_cancer(record)]
                if outside and len(outside) < len(candidates):
                    kept = [
                        (found, record) for found, record in zip(candidates, records)
                        if not _outside_cancer(record)
                    ]
                    candidates, records = [k[0] for k in kept], [k[1] for k in kept]
                    dropped_note = (
                        f"; the question names a cancer, so {_describe_hits(outside)} "
                        "(not under cancer in the ontology) was left out"
                    )
            if len(candidates) > 1:
                profiles = [_data_profile(r, named_targets, named_drugs, types) for r in records]
                thinner = [
                    i for i, profile in enumerate(profiles)
                    if _less_data(profile, profiles[:i] + profiles[i + 1:])
                ]
                if thinner:
                    dropped_note += (
                        f"; {_describe_hits([candidates[i][1] for i in thinner])} held less of the "
                        "data the question asks about than another term and was left out"
                    )
                    candidates = [c for i, c in enumerate(candidates) if i not in thinner]
                    records = [r for i, r in enumerate(records) if i not in thinner]
            if len(candidates) == 1:
                english, hit = candidates[0]
                lookup = by_key.get((_norm(name.mention), "disease"))
                if lookup is not None:
                    step.lookups[step.lookups.index(lookup)] = _chosen_lookup(lookup, english, hit)
                step.shared_names.append(
                    f"{name.mention}: its names fit {listed}{dropped_note}; "
                    f"took {hit['name']} ({hit['id']})"
                )
                continue
            described = [
                describe_choice(record, named_targets, named_drugs)
                if record else f"{hit['name']} ({hit['id']})"
                for (_, hit), record in zip(candidates, records)
            ]
            shared.append((name.mention, names, candidates, described, listed + dropped_note))
        if not shared:
            return
        aliases = {name.mention: name.aliases for name in step.names}
        messages = [
            {"role": "user", "content": question},
            {"role": "assistant", "content": step.raw_response or ""},
            {"role": "user", "content": _choice_request(
                [(mention, names, described) for mention, names, _, described, _ in shared], aliases
            )},
        ]
        try:
            result = _invoke_with_deadline(
                self.name_agent, {"messages": messages}, timeout, self.timeout_cleanup
            )
            step.choice_raw_response = result.get("text")
            picks = _parse_choice(step.choice_raw_response or "")
        except (ModelAttemptTimeout, ValueError) as exc:
            step.errors.append(f"disease term choice: {type(exc).__name__}: {exc}")
            step.choice_seconds = perf_counter() - started
            return
        for mention, _, candidates, _, listed in shared:
            chosen = next(
                (found for found in candidates if found[1]["id"] == picks.get(_norm(mention))), None
            )
            lookup = by_key.get((_norm(mention), "disease"))
            if chosen is None or lookup is None:
                step.shared_names.append(f"{mention}: its names fit {listed}; none chosen")
                continue
            english, hit = chosen
            step.lookups[step.lookups.index(lookup)] = _chosen_lookup(lookup, english, hit)
            step.shared_names.append(
                f"{mention}: its names fit {listed}; chose {hit['name']} ({hit['id']})"
            )
        step.choice_seconds = perf_counter() - started

    def _drug_stages(
        self, drugs: list[EntityLookup], step: NamesFirstStep
    ) -> list[tuple[str, dict[str, str]]]:
        """(name, disease id -> highest stage) for each named drug; a drug
        whose indications cannot be fetched is left out."""
        if not drugs or self.stage_fetch is None:
            return []

        def one(lookup: EntityLookup) -> tuple[str, dict[str, str] | None]:
            try:
                return lookup.canonical_name or lookup.mention, self.stage_fetch(lookup.entity_id)
            except Exception as exc:  # a missing record never stops planning
                step.errors.append(f"drug stages {lookup.mention}: {type(exc).__name__}: {exc}")
                return lookup.mention, None

        with ThreadPoolExecutor(max_workers=min(4, len(drugs))) as pool:
            return [(name, stages) for name, stages in pool.map(one, drugs) if stages is not None]

    def _written_name_alone(
        self, name: NameCandidate, step: NamesFirstStep
    ) -> tuple[str, dict[str, str]] | None:
        """A name the question itself writes for this disease (searchable,
        so in Latin letters) that only one Open Targets disease carries."""
        for written in [name.mention, *name.aliases]:
            for variant in mention_variants(written):
                if not any(character.isascii() and character.isalnum() for character in variant):
                    continue
                try:
                    carriers = _named_exactly(self.entity_search(variant, "disease"), variant)
                except OpenTargetsError as exc:
                    step.errors.append(f"written name {name.mention}: {type(exc).__name__}: {exc}")
                    continue
                if len(carriers) == 1:
                    return variant, carriers[0]
        return None

    def _retry_names(
        self,
        question: str,
        step: NamesFirstStep,
        failed: list[EntityLookup],
        timeout: float,
    ) -> None:
        """Ask once for other names of the entities that did not resolve, and
        look those up. A verified result replaces the first lookup; otherwise
        the first lookup stays, with the new names added to what was tried."""
        from natural_language_planner import ModelAttemptTimeout, _invoke_with_deadline

        started = perf_counter()
        step.retried = [lookup.mention for lookup in failed]
        messages = [
            {"role": "user", "content": question},
            {"role": "assistant", "content": step.raw_response or ""},
            {"role": "user", "content": _retry_request(failed)},
        ]
        try:
            result = _invoke_with_deadline(
                self.name_agent, {"messages": messages}, timeout, self.timeout_cleanup
            )
            step.retry_raw_response = result.get("text")
            offered = _parse_names(step.retry_raw_response or "")
        except (ModelAttemptTimeout, ValueError) as exc:
            step.errors.append(f"retry: {type(exc).__name__}: {exc}")
            step.retry_seconds = perf_counter() - started
            return
        by_key = {(_norm(lookup.mention), lookup.entity_type): lookup for lookup in failed}
        for name in offered:
            first = by_key.get((_norm(name.mention), name.type))
            if first is None:
                continue
            tried = {_norm(n) for n in first.tried}
            fresh = [n for n in dict.fromkeys(name.english_names) if n and _norm(n) not in tried][:3]
            if not fresh:
                continue
            entity = SlotEntity(
                mention=first.mention, type=first.entity_type,
                english_name=fresh[0], aliases=fresh[1:],
            )
            try:
                again, _ = _look_up_one(entity, self.entity_search)
            except OpenTargetsError as exc:
                step.errors.append(f"retry lookup skipped: {type(exc).__name__}: {exc}")
                break
            index = step.lookups.index(first)
            if again.status == "verified":
                again.tried = [*first.tried, *[n for n in again.tried if _norm(n) not in tried]]
                step.lookups[index] = again
            else:
                first.tried.extend(n for n in again.tried if _norm(n) not in tried)
        step.retry_seconds = perf_counter() - started

    def _look_up(
        self,
        attempt: SlotAttempt,
        slots: QuerySlots,
        known: dict[tuple[str, str], EntityLookup] | None = None,
    ) -> list[str]:
        """Run the name lookup on the accepted table; a failed search skips it."""
        started = perf_counter()
        try:
            attempt.entity_lookups, warnings = lookup_entities(
                slots, self.entity_search, known
            )
        except OpenTargetsError as exc:
            attempt.lookup_error = f"{type(exc).__name__}: {exc}"
            warnings = [f"entity lookup skipped: {attempt.lookup_error}"]
        attempt.lookup_seconds = perf_counter() - started
        return warnings

    def run_with_report(
        self,
        question: str,
        acceptance_case: PlannerAcceptanceCase | None = None,
        checkpoint_path: str | Path | None = None,
        max_attempts: int = 3,
    ) -> SlotPlannerReport:
        from natural_language_planner import (
            ModelAttemptTimeout,
            _invoke_with_deadline,
            _usage_from_result,
        )

        question = question.strip()
        if not question:
            raise ValueError("question cannot be empty")
        timeout = float(os.getenv("SLOT_PLANNER_ATTEMPT_TIMEOUT_SECONDS", "600"))
        started = perf_counter()
        attempts: list[SlotAttempt] = []
        names_step: NamesFirstStep | None = None
        known: dict[tuple[str, str], EntityLookup] = {}
        asked = question
        if self.names_first and self.entity_search is not None and self.name_agent is not None:
            names_step = self._names_first(question, timeout)
            # A verified name is used for its mention and for the other
            # names the question writes for the same entity.
            aliases = {name.mention: name.aliases for name in names_step.names}
            known = {
                (_norm(written), lookup.entity_type): lookup
                for lookup in names_step.lookups
                if lookup.status == "verified"
                for written in [lookup.mention, *aliases.get(lookup.mention, [])]
            }
            if names_step.note:
                asked = f"{question}\n\n{names_step.note}"
        messages: list[dict[str, str]] = [{"role": "user", "content": asked}]
        slots: QuerySlots | None = None
        errors: list[str] = []
        lookups: list[EntityLookup] = []
        lookup_warnings: list[str] = []
        # The last table that passed the checks but failed assembly.
        rejected: tuple[QuerySlots, list[EntityLookup], list[str], list[str]] | None = None
        assembled: tuple[QueryManifestV2, list[str]] | None = None

        def report(status: Literal["passed", "failed"], **extra: Any) -> SlotPlannerReport:
            result = SlotPlannerReport(
                question=question,
                acceptance_case_id=acceptance_case.case_id if acceptance_case else None,
                model=self.model_label,
                status=status,
                attempts=attempts,
                names_first=names_step,
                slots=slots,
                entity_lookups=lookups,
                lookup_warnings=lookup_warnings,
                errors=errors,
                total_duration_seconds=perf_counter() - started,
                generated_at=datetime.now(timezone.utc),
                **extra,
            )
            if checkpoint_path:
                path = Path(checkpoint_path)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(result.model_dump_json(indent=2), encoding="utf-8")
            return result

        for number in range(1, max_attempts + 1):
            attempt_started = perf_counter()
            attempt = SlotAttempt(attempt=number, duration_seconds=0.0)
            attempts.append(attempt)
            try:
                result = _invoke_with_deadline(
                    self.agent, {"messages": messages}, timeout, self.timeout_cleanup
                )
            except ModelAttemptTimeout as exc:
                attempt.duration_seconds = perf_counter() - attempt_started
                attempt.errors.append(f"ModelAttemptTimeout: {exc}")
                errors.append("model attempt timed out")
                return report("failed")
            attempt.duration_seconds = perf_counter() - attempt_started
            usage = _usage_from_result(result)
            attempt.input_tokens = usage["input_tokens"]
            attempt.output_tokens = usage["output_tokens"]
            attempt.raw_response = result.get("text")
            try:
                payload = _extract_slot_payload(attempt.raw_response or "")
                attempt.normalizations = _normalize_slot_payload(payload)
                candidate = QuerySlots.model_validate(payload)
                attempt.slots = candidate
                problems = validate_slots(question, candidate)
            except (ValueError, ValidationError) as exc:
                problems = [str(exc)]
                candidate = None
            if not problems:
                found: list[EntityLookup] = []
                warnings: list[str] = []
                if self.entity_search is not None:
                    warnings = self._look_up(attempt, candidate, known)
                    found = attempt.entity_lookups
                try:
                    assembled = assemble_plan(question, candidate, found)
                except SlotError as exc:
                    # A table the checks accept can still fail assembly (a
                    # filter no step on its paths supports). The model gets
                    # the reason and the remaining attempts, as for a check.
                    problems = list(exc.problems)
                    rejected = (candidate, found, warnings, problems)
                else:
                    # The plan's own rules run here too, so a table that builds
                    # a plan they refuse (an entity mention the question does
                    # not contain) gets a fix-up. The last attempt is kept, as
                    # before, so the refused plan stays inspectable.
                    plan_problems = _plan_rule_problems(assembled[0])
                    plan_problems += missing_classify_problems(
                        question, candidate, assembled[0]
                    )
                    if plan_problems and number < max_attempts:
                        problems = plan_problems
                    else:
                        slots, lookups, lookup_warnings = candidate, found, warnings
                        break
            attempt.errors.extend(problems)
            messages = [
                {"role": "user", "content": asked},
                {"role": "assistant", "content": attempt.raw_response or ""},
                {
                    "role": "user",
                    "content": "The table has these problems. Return the whole "
                    "table again with only these fixed:\n- " + "\n- ".join(problems),
                },
            ]
            report("failed")  # checkpoint after each attempt
        expected = expected_slots(acceptance_case) if acceptance_case else None
        if slots is None:
            if rejected is None:
                errors.append("no valid slot table")
                return report("failed")
            # The last table passed the checks but did not assemble: report
            # it with its reading scored, as before the assembly retry.
            slots, lookups, lookup_warnings, problems = rejected
            errors.extend(problems)
            slot_result = evaluate_slots(expected, slots) if expected is not None else None
            return report("failed", slot_acceptance=slot_result)

        slot_result = evaluate_slots(expected, slots) if expected is not None else None
        plan, notes = assembled
        rules, compile_problems, rubric = check_assembled_plan(plan, acceptance_case)
        if not rules.passed:
            errors.append("assembled plan failed operation rules")
        if compile_problems:
            errors.append("assembled plan does not compile for execution")
        if slot_result is not None and not slot_result.passed:
            errors.append("slot table does not match the question set labels")
        if rubric is not None and not rubric.passed:
            errors.append("assembled plan failed the plan rubric")
        status = "failed" if errors else "passed"
        return report(
            status,
            assembly_notes=notes,
            final_plan=plan,
            plan_step_count=len(plan.plan_steps),
            slot_acceptance=slot_result,
            plan_acceptance=rubric,
            operation_rules=rules,
            execution_compile_problems=compile_problems,
        )
