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
                problems.append(f"combine: no operation joins {' -> '.join(types)}")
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

    for item in slots.classify:
        if (item.on_type, item.rule) not in CLASSIFY_INDEX:
            rules = sorted(rule for row_type, rule in CLASSIFY_INDEX if row_type == item.on_type)
            problems.append(
                f"classify: {item.rule!r} is not a rule for {item.on_type} rows"
                + (f"; one of {rules}" if rules else "")
            )
        elif item.on_type not in reached:
            problems.append(f"classify: no path reaches {item.on_type!r} rows to classify")
    for item in slots.count:
        operation = COUNT_FIELDS.get((item.on_type, item.by))
        if operation is None:
            fields = sorted(field for row_type, field in COUNT_FIELDS if row_type == item.on_type)
            problems.append(
                f"count: {item.on_type} rows cannot be counted by {item.by!r}"
                + (f"; one of {fields}" if fields else "")
            )
            continue
        if item.on_type not in reached:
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
            problems.append(
                f"ranking: {ranking.on_type} rows do not carry {ranking.metric}; it "
                "comes from an earlier hop, so the path must be joined (combine join_path)"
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
            available = sorted(
                row_type for row_type, name in ATTRIBUTE_INDEX if name == item.attribute
            )
            hint = f"; it is available for {', '.join(available)}" if available else ""
            problems.append(
                f"evidence: {item.attribute!r} is not available for {item.of_type}{hint}"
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
    ("evidence", "trial_terminations"): ("終止", "停止", "terminat"),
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
# A path through clinical trials (「臨床」) needs the question to ask about them.
_TRIAL_WORDS = (
    "臨床", "試驗", "終止", "撤回", "停止", "clinical", "trial", "terminat", "withdraw",
)
_ORDER_WORDS = (
    "最", "排序", "排名", "排行", "強度", "強弱", "高低", "多寡", "多數",
    "由高到低", "由低到高", "top", "rank", "order", "most", "strongest", "highest",
)
_COMPARE_WORDS = ("比較", "對比", "compare", "versus", " vs ")
_STATED_THRESHOLD = re.compile(r"(>=|<=|≥|≤|>|<)\s*(\d+(?:\.\d+)?)")
_OPERATOR_OF = {">": "gt", ">=": "gte", "≥": "gte", "<": "lt", "<=": "lte", "≤": "lte"}


def _says(question: str, words: tuple[str, ...]) -> bool:
    return any(_norm(word) in question for word in words)


def _without_mentions(text: str, slots: QuerySlots) -> str:
    """The normalized question with the named entities' own names taken out."""
    names = {
        _norm(name)
        for entity in slots.entities
        for name in [entity.mention, *entity.aliases, entity.english_name]
        if name.strip()
    }
    for name in sorted(names, key=len, reverse=True):
        text = text.replace(name, " ")
    return text


def _threshold_items(value: Any) -> list[tuple[str, float]]:
    if not _is_threshold(value):
        return []
    return [(op, float(number)) for op, number in value.items()]


def question_grounding_problems(question: str, slots: QuerySlots) -> list[str]:
    """Conditions in the table the question does not state, and the reverse."""
    text = _norm(question)
    problems: list[str] = []

    # Thresholds: every number in the table is written in the question with
    # the same comparison, and every stated comparison is in the table.
    stated = {
        (_OPERATOR_OF[op], float(number))
        for op, number in _STATED_THRESHOLD.findall(unicodedata.normalize("NFKC", question))
    }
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

    # A question that asks for cancers (「其他癌別」) among disease results keeps
    # only cancers. A word inside a named entity ("pancreatic cancer") names
    # that entity, not the result rows, so it does not count.
    disease_rows = any(path.types[-1] == "disease" and not path.end for path in slots.paths)
    if (
        disease_rows
        and _says(_without_mentions(text, slots), _TOPIC_WORDS[("filter", "cancer_only")])
        and not any(item.name == "cancer_only" for item in slots.filters)
    ):
        problems.append(
            "filters: the question asks for cancers (癌別); add cancer_only on "
            "disease rows"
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
    # analysis on its rows, a path of two or more hops is joined.
    joined = {i for c in slots.combine if c.kind == "join_path" for i in c.paths}
    if not slots.analyses and not slots.classify and not slots.count:
        for index, path in enumerate(slots.paths):
            if len(path.types) > 2 and index not in joined:
                problems.append(
                    f"combine: path {index} walks {' -> '.join(path.types)} and no "
                    "analysis uses its rows; add combine join_path for it so each row "
                    "keeps the links it came through"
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
            raise SlotError([
                f"analyses: {operation} needs a stated {role.needs_stated_filter} "
                "threshold; the question gives none and the project has not defined one"
            ])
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
    slots: QuerySlots, search: EntitySearch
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
    """
    named = [
        entity for entity in slots.entities
        if entity.role == "named" and entity.type in _LOOKUP_TYPES
    ]
    if not named:
        return [], []
    with ThreadPoolExecutor(max_workers=min(4, len(named))) as pool:
        results = list(pool.map(lambda entity: _look_up_one(entity, search), named))
    return [lookup for lookup, _ in results], [warning for _, warning in results if warning]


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
  categories, types or reasons.
  {{"on_type": "<type of the rows>", "rule": "<rule>"}}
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


def orient_named_pairs(slots: QuerySlots) -> list[str]:
    """Turn a link between two named entities to the direction the table reads.

    A one-hop path that ends at a named entity is the link between the two
    (their association), which has no direction of its own. The table reads
    it one way only (target -> disease), so "胰臟癌 -> KRAS" is the same link
    as "KRAS -> 胰臟癌". Written the other way, it would be refused with a
    message the model has misread (it removed the paths). Each turn is
    recorded; nothing else in the path changes.
    """
    notes = []
    for path in slots.paths:
        if not path.end or path.via or len(path.types) != 2:
            continue
        start, end = _find_entity(slots, path.start), _find_entity(slots, path.end)
        if start is None or end is None:
            continue
        before, after = path.types
        if (slots.entities[start].type, slots.entities[end].type) != (before, after):
            continue
        if (before, after, "exact") in HOP_INDEX or (after, before, "exact") not in HOP_INDEX:
            continue
        notes.append(
            f"paths: {path.start} -> {path.end} read as {path.end} -> {path.start} "
            f"(the {before}-{after} link is read {after} -> {before})"
        )
        path.start, path.end = path.end, path.start
        path.types = [after, before]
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
    ):
        if entity_search is _DEFAULT_SEARCH:
            entity_search = default_entity_search() if agent is None else None
        self.entity_search = entity_search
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

    def _look_up(self, attempt: SlotAttempt, slots: QuerySlots) -> list[str]:
        """Run the name lookup on the accepted table; a failed search skips it."""
        started = perf_counter()
        try:
            attempt.entity_lookups, warnings = lookup_entities(slots, self.entity_search)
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
        messages: list[dict[str, str]] = [{"role": "user", "content": question}]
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
                attempt.normalizations.extend(orient_named_pairs(candidate))
                attempt.slots = candidate
                problems = validate_slots(question, candidate)
            except (ValueError, ValidationError) as exc:
                problems = [str(exc)]
                candidate = None
            if not problems:
                found: list[EntityLookup] = []
                warnings: list[str] = []
                if self.entity_search is not None:
                    warnings = self._look_up(attempt, candidate)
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
                    if plan_problems and number < max_attempts:
                        problems = plan_problems
                    else:
                        slots, lookups, lookup_warnings = candidate, found, warnings
                        break
            attempt.errors.extend(problems)
            messages = [
                {"role": "user", "content": question},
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
