"""Stable data contracts exchanged by the target-evidence agents."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any, Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, model_validator


REQUIRED_RESEARCH_SOURCES = {
    "open_targets",
    "europe_pmc",
    "clinicaltrials_gov",
    "chembl",
}


class DiseaseTargetInput(BaseModel):
    disease: str = Field(min_length=1, description="Disease name")
    target: str = Field(min_length=1, description="Gene symbol or target name")


class DiseaseDiscoveryInput(BaseModel):
    disease: str = Field(min_length=1, description="Disease name")
    top_n: int = Field(default=10, ge=1, le=100)


class DataSourceEvidence(BaseModel):
    datasource_id: str
    score: float = Field(ge=0, le=1)


class CandidateTarget(BaseModel):
    rank: int = Field(ge=1)
    target_id: str
    target_symbol: str
    target_name: str
    overall_association_score: float = Field(ge=0, le=1)
    datasource_scores: list[DataSourceEvidence] = Field(default_factory=list)


class TargetDiscoveryResult(BaseModel):
    schema_version: str = "1.0"
    mode: Literal["disease_only_target_discovery"] = "disease_only_target_discovery"
    disease_query: str
    disease_id: str
    disease_name: str
    ranking_method: Literal["Open Targets overall association score"] = (
        "Open Targets overall association score"
    )
    requested_target_count: int = Field(ge=1, le=100)
    returned_target_count: int = Field(ge=0)
    total_associated_target_count: int = Field(ge=0)
    targets: list[CandidateTarget] = Field(default_factory=list)
    source: str = "Open Targets Platform GraphQL API"
    source_url: str = "https://platform.opentargets.org/"
    retrieved_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    score_warning: str = (
        "Open Targets overall association scores are initial ranking references, "
        "not causality, efficacy, clinical-success, or project-confidence probabilities."
    )
    limitations: list[str] = Field(default_factory=list)


class Agent1DiscoveryRunOutput(BaseModel):
    producer: Literal["agent1"]
    run_id: UUID
    generated_at: datetime
    target_discovery: TargetDiscoveryResult


class VerifiedEntity(BaseModel):
    query: str
    entity_id: str
    canonical_name: str
    symbol: str | None = None
    verified_synonyms: list[str] = Field(default_factory=list)
    source: Literal["Open Targets"] = "Open Targets"


class QueryManifest(BaseModel):
    """Machine-checkable contract created before any evidence retrieval."""

    schema_version: Literal["1.0"] = "1.0"
    manifest_id: UUID = Field(default_factory=uuid4)
    original_question: str = Field(min_length=1)
    query_type: Literal[
        "single_hop",
        "multi_hop",
        "evidence_directed",
        "filter_and_rank",
        "comparison_and_aggregation",
        "safety_and_negative_knowledge",
    ]
    disease: VerifiedEntity
    targets: list[VerifiedEntity] = Field(min_length=1, max_length=10)
    query_path: list[Literal["disease", "target", "drug", "evidence"]] = Field(
        min_length=2
    )
    target_expansion_strategy: Literal[
        "specified_target",
        "select_then_expand",
        "expand_all_top10",
    ]
    required_evidence: list[str] = Field(min_length=1)
    selected_sources: list[
        Literal["open_targets", "europe_pmc", "clinicaltrials_gov", "chembl"]
    ] = Field(min_length=1)
    filters: dict[str, Any] = Field(default_factory=dict)
    ranking: dict[str, Any] | None = None
    selection_reason: str = Field(min_length=1)
    created_before_retrieval: Literal[True] = True
    generated_at: datetime

    @model_validator(mode="after")
    def validate_manifest_strategy(self) -> "QueryManifest":
        if len(set(self.selected_sources)) != len(self.selected_sources):
            raise ValueError("selected_sources cannot contain duplicates")
        if self.target_expansion_strategy == "specified_target" and len(self.targets) != 1:
            raise ValueError("specified_target requires exactly one target")
        if self.target_expansion_strategy == "expand_all_top10" and len(self.targets) != 10:
            raise ValueError("expand_all_top10 requires exactly 10 targets")
        return self


class PlannedEntityV2(BaseModel):
    """Entity mentioned by the user and carried into a plan without invention."""

    entity_ref: str = Field(min_length=1)
    entity_type: Literal["disease", "target", "drug", "tissue", "mechanism"]
    mention: str = Field(min_length=1)
    entity_id: str | None = None
    canonical_name: str | None = None
    resolution_status: Literal["verified", "ambiguous", "unresolved"]
    # A disease only: every disease the question's names for it fit, from
    # the names-first lookup (the chosen entity_id included). Empty when the
    # names fit one disease or were not looked up first.
    same_name_ids: list[str] = Field(default_factory=list)


class RankingSpecV2(BaseModel):
    """Deterministic ranking contract with conservative legacy normalization."""

    model_config = ConfigDict(extra="forbid")

    primary_metric: str = Field(min_length=1)
    direction: Literal["ascending", "descending"]
    secondary_metrics: list[str] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def normalize_legacy_ranking(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return value
        if "criteria" in value:
            raise ValueError(
                "ranking.criteria is ambiguous; specify primary_metric, direction, "
                "and optional secondary_metrics"
            )

        normalized = dict(value)
        direction_aliases = {
            "asc": "ascending",
            "ascending": "ascending",
            "desc": "descending",
            "descending": "descending",
        }
        if "primary_metric" in normalized:
            direction = normalized.get("direction", normalized.get("order"))
            if isinstance(direction, str):
                normalized["direction"] = direction_aliases.get(
                    direction.casefold(), direction
                )
            normalized.pop("order", None)
            return normalized

        metric = next(
            (
                normalized[key]
                for key in ("sort_by", "rank_by", "order_by")
                if isinstance(normalized.get(key), str)
            ),
            None,
        )
        secondary: list[str] = []
        if metric is None and isinstance(normalized.get("sort"), list):
            metrics = [item for item in normalized["sort"] if isinstance(item, str)]
            if metrics:
                metric, secondary = metrics[0], metrics[1:]

        direction = normalized.get("direction", normalized.get("order"))
        if metric is not None:
            return {
                "primary_metric": metric,
                "direction": direction_aliases.get(
                    direction.casefold(), direction
                )
                if isinstance(direction, str)
                else "descending",
                "secondary_metrics": secondary,
            }

        # Backward compatibility for the former {metric: direction} form.
        if len(normalized) == 1:
            legacy_metric, legacy_direction = next(iter(normalized.items()))
            if isinstance(legacy_direction, str) and legacy_direction.casefold() in direction_aliases:
                return {
                    "primary_metric": legacy_metric,
                    "direction": direction_aliases[legacy_direction.casefold()],
                    "secondary_metrics": [],
                }
        return normalized

class StepInputRef(BaseModel):
    model_config = ConfigDict(extra="forbid")
    step_id: str = Field(min_length=1)
    output: str = Field(min_length=1)



class ResearchPlanStepV2(BaseModel):
    """One executable or analytical operation in a research plan."""

    model_config = ConfigDict(validate_assignment=True)

    step_id: str = Field(min_length=1)
    operation: str = Field(min_length=1)
    operation_status: Literal["approved", "proposed"] = "approved"
    proposed_operation_name: str | None = None
    proposal_reason: str | None = None
    description: str = Field(min_length=1)
    depends_on: list[str] = Field(default_factory=list)
    entity_refs: list[str] = Field(default_factory=list)
    sources: list[
        Literal["open_targets", "europe_pmc", "clinicaltrials_gov", "chembl"]
    ] = Field(default_factory=list)
    outputs: list[str] = Field(min_length=1)
    filters: dict[str, Any] = Field(default_factory=dict)
    ranking: RankingSpecV2 | None = None
    aggregation: dict[str, Any] | None = None
    safeguards: list[str] = Field(default_factory=list)
    provides: list[str] = []
    inputs: dict[str, StepInputRef] = {}

    @model_validator(mode="after")
    def validate_operation_review_state(self) -> "ResearchPlanStepV2":
        if self.operation_status == "proposed":
            if self.operation != "proposed_new_operation":
                raise ValueError(
                    "proposed operations must use operation='proposed_new_operation'"
                )
            if not self.proposed_operation_name or not self.proposal_reason:
                raise ValueError(
                    "proposed operations require proposed_operation_name and proposal_reason"
                )
        elif self.proposed_operation_name is not None or self.proposal_reason is not None:
            raise ValueError(
                "approved operations cannot include proposal fields"
            )
        return self


class EntityResolution(BaseModel):
    status: Literal["verified", "ambiguous", "unresolved"]
    entity_id: str | None = None
    canonical_name: str | None = None
    candidates: list[dict[str, str]] = Field(default_factory=list)


class QueryCharacteristicsV2(BaseModel):
    """Descriptive labels for indexing; they do not determine the plan."""

    primary: Literal[
        "single_hop",
        "multi_hop",
        "evidence_directed",
        "filter_and_rank",
        "comparison_and_aggregation",
        "safety_and_negative_knowledge",
    ]
    secondary: list[
        Literal[
            "single_hop",
            "multi_hop",
            "evidence_directed",
            "filter_and_rank",
            "comparison_and_aggregation",
            "safety_and_negative_knowledge",
        ]
    ] = Field(default_factory=list)

    @model_validator(mode="after")
    def characteristics_must_be_unique(self) -> "QueryCharacteristicsV2":
        if self.primary in self.secondary or len(set(self.secondary)) != len(self.secondary):
            raise ValueError("query characteristics must be unique")
        return self


class QueryManifestV2(BaseModel):
    """Plan-first contract for complex natural-language research questions."""

    _reference_corrections: list[str] = PrivateAttr(default_factory=list)

    schema_version: Literal["2.0"] = "2.0"
    manifest_id: UUID = Field(default_factory=uuid4)
    original_question: str = Field(min_length=1)
    research_objective: str = Field(min_length=1)
    entities: list[PlannedEntityV2] = Field(min_length=1)
    plan_steps: list[ResearchPlanStepV2] = Field(min_length=1)
    evidence_requirements: list[str] = Field(min_length=1)
    completion_criteria: list[str] = Field(min_length=1)
    global_safeguards: list[str] = Field(min_length=1)
    characteristics: QueryCharacteristicsV2
    created_before_retrieval: Literal[True] = True
    generated_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc)
    )

    @model_validator(mode="after")
    def validate_plan_graph(self) -> "QueryManifestV2":
        entity_refs = [entity.entity_ref for entity in self.entities]
        if len(set(entity_refs)) != len(entity_refs):
            raise ValueError("entity_ref values must be unique")
        step_ids = [step.step_id for step in self.plan_steps]
        if len(set(step_ids)) != len(step_ids):
            raise ValueError("step_id values must be unique")
        known_steps: set[str] = set()
        ancestors_by_step: dict[str, set[str]] = {}
        known_entities = set(entity_refs)
        output_producers: dict[str, list[str]] = {}
        for step in self.plan_steps:
            unknown_dependencies = set(step.depends_on) - known_steps
            if unknown_dependencies:
                raise ValueError(
                    f"step {step.step_id} has non-prior dependencies: "
                    f"{sorted(unknown_dependencies)}"
                )
            ancestors = set(step.depends_on)
            for dependency in step.depends_on:
                ancestors.update(ancestors_by_step[dependency])
            unknown_entities = set(step.entity_refs) - known_entities
            removable_output_refs: set[str] = set()
            for reference in unknown_entities:
                producers = output_producers.get(reference, [])
                if len(producers) == 1 and producers[0] in ancestors:
                    removable_output_refs.add(reference)
                    self._reference_corrections.append(
                        f"{step.step_id}: removed upstream-step output {reference!r} "
                        "from entity_refs; depends_on preserves the data flow"
                    )
            if removable_output_refs:
                step.entity_refs = [
                    reference
                    for reference in step.entity_refs
                    if reference not in removable_output_refs
                ]
                unknown_entities -= removable_output_refs
            if unknown_entities:
                raise ValueError(
                    f"step {step.step_id} references unknown entities: "
                    f"{sorted(unknown_entities)}"
                )
            known_steps.add(step.step_id)
            ancestors_by_step[step.step_id] = ancestors
            for output in step.outputs:
                output_producers.setdefault(output, []).append(step.step_id)
        return self

    @property
    def reference_corrections(self) -> list[str]:
        return list(self._reference_corrections)


class PlannedToolQuery(BaseModel):
    datasource: Literal[
        "open_targets", "europe_pmc", "clinicaltrials_gov", "chembl"
    ]
    tool_name: Literal[
        "open_targets_search",
        "europe_pmc_search",
        "clinicaltrials_gov_search",
        "chembl_search",
    ]
    query_purpose: str = Field(min_length=1)
    rationale: str = Field(min_length=1)
    verified_search_terms: list[str] = Field(default_factory=list)
    unvalidated_search_terms: list[str] = Field(default_factory=list)
    parameters: dict[str, Any] = Field(default_factory=dict)
    expected_question: str = Field(min_length=1)
    execution_order: int = Field(ge=1)
    collection_policy_status: Literal["configured", "not_configured"]

    @model_validator(mode="after")
    def datasource_must_match_tool(self) -> "PlannedToolQuery":
        expected = {
            "open_targets": "open_targets_search",
            "europe_pmc": "europe_pmc_search",
            "clinicaltrials_gov": "clinicaltrials_gov_search",
            "chembl": "chembl_search",
        }[self.datasource]
        if self.tool_name != expected:
            raise ValueError(f"{self.datasource} must use {expected}")
        if self.collection_policy_status != "not_configured":
            raise ValueError("collection policy is not configured in the current phase")
        return self


class TargetResearchSubplan(BaseModel):
    target: VerifiedEntity
    objective: str = Field(min_length=1)
    queries: list[PlannedToolQuery] = Field(min_length=1)
    anticipated_data_gaps: list[str] = Field(min_length=1)

    @model_validator(mode="after")
    def require_registered_unique_sources(self) -> "TargetResearchSubplan":
        sources = {query.datasource for query in self.queries}
        if not sources or not sources.issubset(REQUIRED_RESEARCH_SOURCES):
            raise ValueError("queries must use at least one registered source")
        if len(sources) != len(self.queries):
            raise ValueError("a target subplan cannot repeat a datasource")
        return self


class Agent1ResearchPlan(BaseModel):
    schema_version: Literal["1.1"] = "1.1"
    producer: Literal["agent1_research_planner"] = "agent1_research_planner"
    mode: Literal["disease_only", "disease_target"]
    original_question: str
    query_manifest: QueryManifest
    disease: VerifiedEntity
    overall_objective: str = Field(min_length=1)
    required_sources: list[
        Literal["open_targets", "europe_pmc", "clinicaltrials_gov", "chembl"]
    ]
    target_subplans: list[TargetResearchSubplan] = Field(min_length=1)
    first_round_completion_criteria: list[str] = Field(min_length=1)
    supplemental_round_policy: Literal["at_most_one_round"] = "at_most_one_round"
    generated_at: datetime
    model_provider: str
    model_name: str
    validation_repair_count: int = Field(default=0, ge=0, le=2)

    @model_validator(mode="after")
    def validate_plan_scope(self) -> "Agent1ResearchPlan":
        if not self.required_sources or not set(self.required_sources).issubset(
            REQUIRED_RESEARCH_SOURCES
        ):
            raise ValueError("required_sources must contain registered sources")
        queried_sources = {
            query.datasource
            for subplan in self.target_subplans
            for query in subplan.queries
        }
        if queried_sources != set(self.required_sources):
            raise ValueError("required_sources must match the planned tool queries")
        if self.mode == "disease_only" and len(self.target_subplans) > 10:
            raise ValueError("disease-only plan cannot contain more than 10 targets")
        if self.mode == "disease_target" and len(self.target_subplans) != 1:
            raise ValueError("disease-target plan must contain exactly one target")
        manifest_target_ids = {target.entity_id for target in self.query_manifest.targets}
        subplan_target_ids = {subplan.target.entity_id for subplan in self.target_subplans}
        if manifest_target_ids != subplan_target_ids:
            raise ValueError("query_manifest targets must match target_subplans")
        if self.query_manifest.disease.entity_id != self.disease.entity_id:
            raise ValueError("query_manifest disease must match plan disease")
        if set(self.query_manifest.selected_sources) != set(self.required_sources):
            raise ValueError("query_manifest selected_sources must match required_sources")
        return self


class PlannedExecutionOutput(BaseModel):
    producer: Literal["agent1"] = "agent1"
    run_id: UUID
    generated_at: datetime
    research_plan: Agent1ResearchPlan
    execution_status: Literal["collection_policy_not_configured"]
    executed_tools: list[str] = Field(default_factory=list)
    message: str


class DataSourceEvidenceDetails(BaseModel):
    """Underlying evidence rows contributing to one aggregated datasource score."""

    datasource_id: str
    aggregated_score: float | None = Field(default=None, ge=0, le=1)
    total_evidence_count: int = Field(ge=0)
    fetched_evidence_count: int = Field(ge=0)
    truncated: bool
    estimated_complete_size_bytes: int | None = Field(default=None, ge=0)
    evidence_fields: list[str] = Field(default_factory=list)
    collection_warnings: list[str] = Field(default_factory=list)
    records: list[dict[str, Any]] = Field(default_factory=list)


class FieldProfile(BaseModel):
    field_name: str
    plain_language_description: str
    populated_record_count: int = Field(ge=0)
    populated_percentage: float = Field(ge=0, le=100)
    value_type: str
    example_values: list[Any] = Field(default_factory=list)


class DrugEvidenceGroup(BaseModel):
    canonical_drug_name: str
    source_name_variants: list[str] = Field(default_factory=list)
    evidence_record_count: int = Field(ge=0)
    clinical_stage_counts: dict[str, int] = Field(default_factory=dict)
    highest_clinical_stage: str | None = None
    evidence_score_counts: dict[str, int] = Field(default_factory=dict)
    report_ids: list[str] = Field(default_factory=list)
    literature_ids: list[str] = Field(default_factory=list)
    direction_on_target_counts: dict[str, int] = Field(default_factory=dict)
    direction_on_trait_counts: dict[str, int] = Field(default_factory=dict)
    stopped_trial_record_count: int = Field(ge=0)
    negative_stop_record_count: int = Field(ge=0)
    safety_stop_record_count: int = Field(ge=0)
    stop_reason_categories: dict[str, int] = Field(default_factory=dict)
    stop_reason_examples: list[str] = Field(default_factory=list)


class DataSourceReviewView(BaseModel):
    datasource_id: str
    datasource_explanation: str
    aggregated_score: float | None = None
    score_interpretation_warning: str
    total_records: int = Field(ge=0)
    fetched_records: int = Field(ge=0)
    complete: bool
    raw_schema_field_count: int = Field(ge=0)
    populated_field_count: int = Field(ge=0)
    field_profiles: list[FieldProfile] = Field(default_factory=list)
    drug_groups: list[DrugEvidenceGroup] = Field(default_factory=list)
    review_questions: list[str] = Field(default_factory=list)


class ExpertReviewView(BaseModel):
    schema_version: str = "1.0"
    purpose: str = (
        "Human-readable inventory for domain experts to decide future database "
        "classification. It does not replace raw evidence."
    )
    disease: str
    disease_id: str
    target: str
    target_id: str
    datasource_reviews: list[DataSourceReviewView] = Field(default_factory=list)


class SynthesizerInterpretation(BaseModel):
    schema_version: str = "1.0"
    producer: Literal["agent1_evidence_synthesizer"] = "agent1_evidence_synthesizer"
    factual_inventory_summary: list[str] = Field(default_factory=list)
    potentially_supportive_signals: list[str] = Field(default_factory=list)
    potentially_conflicting_or_negative_signals: list[str] = Field(default_factory=list)
    missing_or_unresolved_information: list[str] = Field(default_factory=list)
    questions_for_domain_experts: list[str] = Field(default_factory=list)
    interpretation_warning: str = (
        "Model-generated interpretation of supplied evidence inventory; not a "
        "database fact, clinical conclusion, or success probability."
    )


class DiseaseTargetEvidence(BaseModel):
    schema_version: str = "1.1"
    disease_query: str
    target_query: str
    disease_id: str
    disease_name: str
    target_id: str
    target_symbol: str
    target_name: str
    overall_association_score: float | None = Field(default=None, ge=0, le=1)
    datasource_scores: list[DataSourceEvidence] = Field(default_factory=list)
    datasource_evidence: list[DataSourceEvidenceDetails] = Field(default_factory=list)
    rank_within_fetched_targets: int | None = None
    fetched_target_count: int
    source: str = "Open Targets Platform GraphQL API"
    source_url: str = "https://platform.opentargets.org/"
    retrieved_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    limitations: list[str] = Field(default_factory=list)


class Agent1RunOutput(BaseModel):
    """Strict handoff contract proving evidence came from an Agent 1 run."""

    producer: Literal["agent1"]
    run_id: UUID
    generated_at: datetime
    expert_review_view: ExpertReviewView | None = None
    model_interpretation: SynthesizerInterpretation | None = None
    agent_1_evidence: DiseaseTargetEvidence


class EvidenceInterpretation(BaseModel):
    schema_version: str = "1.0"
    disease: str
    target: str
    summary: str
    supporting_evidence: list[str]
    weak_or_missing_evidence: list[str]
    data_limitations: list[str]
    confidence_score_status: str = "pending_research_team_definition"
    confidence_score: float | None = None
    research_disclaimer: str = (
        "Research-use output only. This is not a clinical recommendation."
    )


# ---------------------------------------------------------------------------
# Evidence-Gap Report (步驟 1：Dossier schema)
#
# 兩個互相垂直的軸，不要混為一談：
#   維度 DIMENSION — 證據在講哪一件事，共六個，對應四個來源的查詢。
#   段別 SECTION   — 證據在報告裡放哪一段，共三段（12.25 簡報決定）。
# 同一筆證據同時有維度與段別。例如一筆「該標的的試驗因安全性終止」屬於
# 臨床試驗維度，但放在風險證據段。
#
# 整份 dossier 不含自由文字的詮釋欄位：事實與詮釋分離，判斷留給讀的人。
# ---------------------------------------------------------------------------

EvidenceDimension = Literal[
    "genetic_association",   # 遺傳關聯
    "tissue_expression",     # 組織表現
    "druggability",          # 可成藥性
    "known_drugs",           # 已知藥物
    "clinical_trials",       # 臨床試驗
    "literature",            # 文獻
]

EvidenceSection = Literal["supporting", "risk", "unknown"]

EvidenceSourceName = Literal[
    "open_targets",
    "europe_pmc",
    "clinicaltrials_gov",
    "chembl",
    "reactome",
]

# 一次查詢的結果狀態。這是 NO_EVIDENCE 與 NOT_RETRIEVABLE 的分界：
# 沒有這個區分，「查了沒有」與「沒查成」會被混成同一件事。
RetrievalStatus = Literal["ok", "empty", "failed"]

GapClassification = Literal["NO_EVIDENCE", "NOT_RETRIEVABLE", "CONFLICTING"]

# 風險證據的嚴重度，由規則判定，不由模型判定。
RiskSeverity = Literal["blocker", "major", "minor"]


def _require_aware(value: datetime, field_name: str) -> datetime:
    if value.tzinfo is None or value.tzinfo.utcoffset(value) is None:
        raise ValueError(f"{field_name} must be timezone-aware")
    return value


class Provenance(BaseModel):
    """一筆證據的出處。少任何一項，這筆證據就不可追溯，驗證器直接拒絕。"""

    model_config = ConfigDict(extra="forbid")

    source: EvidenceSourceName
    query: str = Field(min_length=1, description="實際送出的查詢，不是查詢的描述")
    record_id: str = Field(min_length=1, description="該來源自己的記錄識別碼")
    retrieved_at: datetime
    source_url: str | None = None

    @model_validator(mode="after")
    def validate_provenance(self) -> "Provenance":
        _require_aware(self.retrieved_at, "retrieved_at")
        for name in ("query", "record_id"):
            if not str(getattr(self, name)).strip():
                raise ValueError(f"{name} cannot be blank")
        return self


class EvidenceRecord(BaseModel):
    """一筆有出處的事實。

    `claim` 只放來源回報的內容，不放推論。`confidence` 不接受模型估計，
    一定要說明它是來源回報的還是規則推導的。
    """

    model_config = ConfigDict(extra="forbid")

    record_id: UUID = Field(default_factory=uuid4)
    dimension: EvidenceDimension
    section: EvidenceSection
    claim: str = Field(min_length=1)
    provenance: Provenance
    confidence: float | None = Field(default=None, ge=0, le=1)
    confidence_basis: Literal["source_reported", "rule_derived"] | None = None
    severity: RiskSeverity | None = None
    severity_rule_id: str | None = None

    @model_validator(mode="after")
    def validate_record(self) -> "EvidenceRecord":
        if not self.claim.strip():
            raise ValueError("claim cannot be blank")
        if self.confidence is not None and self.confidence_basis is None:
            raise ValueError("confidence requires confidence_basis")
        if self.confidence is None and self.confidence_basis is not None:
            raise ValueError("confidence_basis requires confidence")
        # severity 只用在風險段，且一定要說得出是哪條規則判的。
        if self.severity is not None:
            if self.section != "risk":
                raise ValueError("severity is only valid on risk evidence")
            if not (self.severity_rule_id or "").strip():
                raise ValueError("severity requires severity_rule_id")
        if self.severity is None and self.severity_rule_id is not None:
            raise ValueError("severity_rule_id requires severity")
        return self


class QueryAttempt(BaseModel):
    """一次查詢做了什麼、結果如何。缺口規則讀的是這個，不是證據本身。"""

    model_config = ConfigDict(extra="forbid")

    operation: str = Field(min_length=1)
    source: EvidenceSourceName
    dimension: EvidenceDimension
    status: RetrievalStatus
    query: str = Field(min_length=1)
    attempted_at: datetime
    returned_count: int = Field(default=0, ge=0)
    total_count: int | None = Field(default=None, ge=0)
    truncated: bool = False
    entity_resolved: bool = True
    error: str | None = None

    @model_validator(mode="after")
    def validate_attempt(self) -> "QueryAttempt":
        _require_aware(self.attempted_at, "attempted_at")
        if self.status == "failed" and not (self.error or "").strip():
            raise ValueError("a failed attempt must record its error")
        if self.status != "failed" and self.error:
            raise ValueError("error is only valid on a failed attempt")
        if self.status == "empty" and self.returned_count:
            raise ValueError("an empty attempt cannot have returned rows")
        if self.status == "ok" and not self.returned_count:
            raise ValueError("an ok attempt must have returned at least one row")
        return self


class ConflictPosition(BaseModel):
    """來源矛盾時的其中一方立場，各自帶自己的出處。"""

    model_config = ConfigDict(extra="forbid")

    position: str = Field(min_length=1)
    records: list[EvidenceRecord] = Field(min_length=1)


class ConflictRecord(BaseModel):
    """兩個以上來源對同一件事給出互斥結果。

    規則只負責偵測，不負責裁決：`resolution` 預設 unresolved，由人工裁決後
    才會改變。裁決結果留存，重跑時沿用。
    """

    model_config = ConfigDict(extra="forbid")

    conflict_id: UUID = Field(default_factory=uuid4)
    dimension: EvidenceDimension
    subject: str = Field(min_length=1, description="雙方在爭的是哪一件事")
    detected_by_rule_id: str = Field(min_length=1)
    positions: list[ConflictPosition] = Field(min_length=2)
    resolution: Literal["unresolved", "human_adjudicated"] = "unresolved"
    adjudicated_position_index: int | None = Field(default=None, ge=0)
    adjudicated_by: str | None = None
    adjudicated_at: datetime | None = None

    @model_validator(mode="after")
    def validate_conflict(self) -> "ConflictRecord":
        if self.resolution == "unresolved":
            if any(
                value is not None
                for value in (
                    self.adjudicated_position_index,
                    self.adjudicated_by,
                    self.adjudicated_at,
                )
            ):
                raise ValueError("an unresolved conflict cannot carry an adjudication")
            return self
        if self.adjudicated_position_index is None:
            raise ValueError("an adjudicated conflict must name the position chosen")
        if self.adjudicated_position_index >= len(self.positions):
            raise ValueError("adjudicated_position_index is out of range")
        if not (self.adjudicated_by or "").strip():
            raise ValueError("an adjudicated conflict must record who decided")
        if self.adjudicated_at is None:
            raise ValueError("an adjudicated conflict must record when it was decided")
        _require_aware(self.adjudicated_at, "adjudicated_at")
        return self


class GapRecord(BaseModel):
    """一個維度上「還不知道什麼」，以及規則為什麼這樣判。

    `rationale` 由規則模板產生，不由模型撰寫，所以一定要附觸發的規則 id。
    """

    model_config = ConfigDict(extra="forbid")

    gap_id: UUID = Field(default_factory=uuid4)
    target: str = Field(min_length=1)
    indication: str = Field(min_length=1)
    dimension: EvidenceDimension
    classification: GapClassification
    rule_id: str = Field(min_length=1)
    rationale: str = Field(min_length=1)
    queries_attempted: list[QueryAttempt] = Field(min_length=1)
    supporting_record_ids: list[UUID] = Field(default_factory=list)
    conflict_id: UUID | None = None

    @model_validator(mode="after")
    def validate_gap(self) -> "GapRecord":
        statuses = {a.status for a in self.queries_attempted}
        if self.classification == "NO_EVIDENCE":
            # 只要有任何一次查詢沒查成，就不能宣稱「沒有證據」。
            if "failed" in statuses:
                raise ValueError(
                    "NO_EVIDENCE cannot be claimed when an attempt failed; "
                    "NOT_RETRIEVABLE takes precedence"
                )
            if any(a.truncated or not a.entity_resolved for a in self.queries_attempted):
                raise ValueError(
                    "NO_EVIDENCE cannot be claimed from a truncated or unresolved attempt"
                )
            if statuses != {"empty"}:
                raise ValueError("NO_EVIDENCE requires every attempt to be empty")
        if self.classification == "NOT_RETRIEVABLE" and not (
            "failed" in statuses
            or any(a.truncated or not a.entity_resolved for a in self.queries_attempted)
        ):
            raise ValueError(
                "NOT_RETRIEVABLE requires a failed, truncated or unresolved attempt"
            )
        if self.classification == "CONFLICTING" and self.conflict_id is None:
            raise ValueError("CONFLICTING requires conflict_id")
        if self.classification != "CONFLICTING" and self.conflict_id is not None:
            raise ValueError("conflict_id is only valid on CONFLICTING")
        return self


class RunMetadata(BaseModel):
    """重現這次執行需要知道的一切。"""

    model_config = ConfigDict(extra="forbid")

    run_id: UUID = Field(default_factory=uuid4)
    started_at: datetime
    completed_at: datetime
    plan_hash: str = Field(min_length=1)
    model_provider: str | None = None
    model_id: str | None = None
    temperature: float | None = None
    # 時間截止：只回答在這個日期前已經存在的證據。None 表示不設截止。
    cutoff_date: datetime | None = None

    @model_validator(mode="after")
    def validate_run(self) -> "RunMetadata":
        _require_aware(self.started_at, "started_at")
        _require_aware(self.completed_at, "completed_at")
        if self.completed_at < self.started_at:
            raise ValueError("completed_at cannot precede started_at")
        if self.cutoff_date is not None:
            _require_aware(self.cutoff_date, "cutoff_date")
        return self


class TargetAssessmentDossier(BaseModel):
    """一個 target × indication 的完整證據檔，附缺口報告。

    這份檔案只陳列證據與缺口，不給「值不值得投入」的結論：那是人的判斷。
    """

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0"] = "1.0"
    target: str = Field(min_length=1)
    indication: str = Field(min_length=1)
    evidence: list[EvidenceRecord] = Field(default_factory=list)
    gaps: list[GapRecord] = Field(default_factory=list)
    conflicts: list[ConflictRecord] = Field(default_factory=list)
    queries_attempted: list[QueryAttempt] = Field(default_factory=list)
    run_metadata: RunMetadata
    plan_trace: list[dict[str, Any]] = Field(default_factory=list)
    research_disclaimer: str = (
        "Research-use output only. Evidence is presented for a human to judge; "
        "this is not a recommendation to pursue or drop a target."
    )

    @model_validator(mode="after")
    def validate_dossier(self) -> "TargetAssessmentDossier":
        known_records = {r.record_id for r in self.evidence}
        for gap in self.gaps:
            missing = [str(i) for i in gap.supporting_record_ids if i not in known_records]
            if missing:
                raise ValueError(
                    f"gap {gap.gap_id} cites records not in the dossier: {', '.join(missing)}"
                )
        known_conflicts = {c.conflict_id for c in self.conflicts}
        for gap in self.gaps:
            if gap.conflict_id is not None and gap.conflict_id not in known_conflicts:
                raise ValueError(f"gap {gap.gap_id} cites an unknown conflict")
        for gap in self.gaps:
            if gap.target != self.target or gap.indication != self.indication:
                raise ValueError("every gap must be about the dossier's target and indication")
        return self

    def section(self, name: EvidenceSection) -> list[EvidenceRecord]:
        """報告的一段。風險段依 severity 排序，blocker 置頂。"""
        rows = [r for r in self.evidence if r.section == name]
        if name != "risk":
            return rows
        order = {"blocker": 0, "major": 1, "minor": 2, None: 3}
        return sorted(rows, key=lambda r: order[r.severity])

    def unresolved_conflicts(self) -> list[ConflictRecord]:
        """還沒有人裁決的矛盾。自動化評估必須把這些另外報，不能算進對錯。"""
        return [c for c in self.conflicts if c.resolution == "unresolved"]


def compute_plan_hash(plan: Any) -> str:
    """同一個計畫永遠算出同一個值，不同計畫算出不同值。

    JSON 以排序過的 key 序列化，所以 dict 的建立順序不影響結果；但 list 的
    順序會影響，因為步驟的先後本來就是計畫的一部分。重現性驗收靠這個值：
    兩次執行的 plan_hash 相同，才談得上比較它們的 gap report。
    """
    canonical = json.dumps(
        plan, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
