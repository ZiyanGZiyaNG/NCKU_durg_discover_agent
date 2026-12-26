"""Evidence-Gap Report 的資料契約：provenance、三分類優先順序、矛盾裁決。"""
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from pydantic import ValidationError

from schemas import (
    ConflictPosition,
    ConflictRecord,
    EvidenceRecord,
    GapRecord,
    Provenance,
    QueryAttempt,
    RunMetadata,
    TargetAssessmentDossier,
)

NOW = datetime(2026, 12, 26, tzinfo=timezone.utc)


def _prov(**kwargs):
    return Provenance(
        **{
            "source": "open_targets",
            "query": "target(ensemblId: ENSG1)",
            "record_id": "ENSG1",
            "retrieved_at": NOW,
            **kwargs,
        }
    )


def _record(**kwargs):
    return EvidenceRecord(
        **{
            "dimension": "genetic_association",
            "section": "supporting",
            "claim": "Open Targets reports a genetic association score of 0.86.",
            "provenance": _prov(),
            **kwargs,
        }
    )


def _attempt(**kwargs):
    return QueryAttempt(
        **{
            "operation": "get_target_associated_diseases",
            "source": "open_targets",
            "dimension": "genetic_association",
            "status": "empty",
            "query": "target(ensemblId: ENSG1)",
            "attempted_at": NOW,
            **kwargs,
        }
    )


def _run():
    return RunMetadata(started_at=NOW, completed_at=NOW + timedelta(seconds=5), plan_hash="h1")


# --- provenance ---------------------------------------------------------


def test_provenance_rejects_naive_timestamp():
    with pytest.raises(ValidationError, match="timezone-aware"):
        _prov(retrieved_at=datetime(2026, 12, 26))


@pytest.mark.parametrize("field", ["query", "record_id"])
def test_provenance_rejects_blank_fields(field):
    with pytest.raises(ValidationError):
        _prov(**{field: "   "})


def test_provenance_rejects_unknown_field():
    with pytest.raises(ValidationError):
        Provenance(
            source="open_targets",
            query="q",
            record_id="r",
            retrieved_at=NOW,
            note="模型補的說明",
        )


# --- 證據記錄 -----------------------------------------------------------


def test_confidence_must_say_where_it_came_from():
    """不接受模型估計的信心值：一定要說明是來源回報還是規則推導。"""
    with pytest.raises(ValidationError, match="confidence_basis"):
        _record(confidence=0.8)
    assert _record(confidence=0.8, confidence_basis="source_reported").confidence == 0.8


def test_severity_only_on_risk_evidence_and_must_name_its_rule():
    with pytest.raises(ValidationError, match="only valid on risk"):
        _record(section="supporting", severity="blocker", severity_rule_id="R1")
    with pytest.raises(ValidationError, match="severity_rule_id"):
        _record(section="risk", severity="blocker")
    assert _record(section="risk", severity="blocker", severity_rule_id="R1").severity == "blocker"


# --- 查詢狀態 -----------------------------------------------------------


def test_failed_attempt_must_record_its_error():
    with pytest.raises(ValidationError, match="must record its error"):
        _attempt(status="failed")
    assert _attempt(status="failed", error="HTTP 502").error == "HTTP 502"


def test_ok_and_empty_attempts_must_agree_with_their_row_counts():
    with pytest.raises(ValidationError):
        _attempt(status="empty", returned_count=3)
    with pytest.raises(ValidationError):
        _attempt(status="ok", returned_count=0)


# --- 三分類與優先順序 ---------------------------------------------------


def _gap(**kwargs):
    return GapRecord(
        **{
            "target": "APP",
            "indication": "Alzheimer disease",
            "dimension": "genetic_association",
            "classification": "NO_EVIDENCE",
            "rule_id": "GAP-001",
            "rationale": "All 2 attempts returned no rows.",
            "queries_attempted": [_attempt()],
            **kwargs,
        }
    )


def test_no_evidence_cannot_be_claimed_when_an_attempt_failed():
    """沒查成就不能說沒有證據，NOT_RETRIEVABLE 優先。"""
    with pytest.raises(ValidationError, match="NOT_RETRIEVABLE takes precedence"):
        _gap(queries_attempted=[_attempt(), _attempt(status="failed", error="timeout")])


def test_no_evidence_cannot_be_claimed_from_a_truncated_attempt():
    with pytest.raises(ValidationError, match="truncated"):
        _gap(queries_attempted=[_attempt(truncated=True)])


def test_no_evidence_cannot_be_claimed_when_the_entity_never_resolved():
    with pytest.raises(ValidationError, match="truncated or unresolved"):
        _gap(queries_attempted=[_attempt(entity_resolved=False)])


def test_no_evidence_accepts_attempts_that_all_came_back_empty():
    assert _gap().classification == "NO_EVIDENCE"


def test_not_retrievable_needs_an_actual_retrieval_problem():
    with pytest.raises(ValidationError, match="requires a failed, truncated or unresolved"):
        _gap(classification="NOT_RETRIEVABLE")
    assert _gap(
        classification="NOT_RETRIEVABLE",
        queries_attempted=[_attempt(status="failed", error="HTTP 502")],
    ).classification == "NOT_RETRIEVABLE"


def test_conflicting_must_point_at_a_conflict():
    with pytest.raises(ValidationError, match="requires conflict_id"):
        _gap(classification="CONFLICTING")
    with pytest.raises(ValidationError, match="only valid on CONFLICTING"):
        _gap(conflict_id=uuid4())


# --- 矛盾裁決 -----------------------------------------------------------


def _conflict(**kwargs):
    return ConflictRecord(
        **{
            "dimension": "known_drugs",
            "subject": "approval status of drug X",
            "detected_by_rule_id": "CONF-001",
            "positions": [
                ConflictPosition(position="approved", records=[_record()]),
                ConflictPosition(position="withdrawn", records=[_record()]),
            ],
            **kwargs,
        }
    )


def test_a_conflict_starts_unresolved_and_carries_both_positions():
    conflict = _conflict()
    assert conflict.resolution == "unresolved"
    assert len(conflict.positions) == 2


def test_an_unresolved_conflict_cannot_carry_an_adjudication():
    with pytest.raises(ValidationError, match="cannot carry an adjudication"):
        _conflict(adjudicated_by="生醫合作者")


def test_an_adjudicated_conflict_must_record_who_decided_and_when():
    with pytest.raises(ValidationError, match="must name the position chosen"):
        _conflict(resolution="human_adjudicated")
    with pytest.raises(ValidationError, match="who decided"):
        _conflict(resolution="human_adjudicated", adjudicated_position_index=0)
    with pytest.raises(ValidationError, match="when it was decided"):
        _conflict(
            resolution="human_adjudicated",
            adjudicated_position_index=0,
            adjudicated_by="生醫合作者",
        )
    resolved = _conflict(
        resolution="human_adjudicated",
        adjudicated_position_index=1,
        adjudicated_by="生醫合作者",
        adjudicated_at=NOW,
    )
    assert resolved.adjudicated_position_index == 1


def test_adjudicated_position_index_must_exist():
    with pytest.raises(ValidationError, match="out of range"):
        _conflict(
            resolution="human_adjudicated",
            adjudicated_position_index=5,
            adjudicated_by="x",
            adjudicated_at=NOW,
        )


# --- dossier ------------------------------------------------------------


def _dossier(**kwargs):
    return TargetAssessmentDossier(
        **{
            "target": "APP",
            "indication": "Alzheimer disease",
            "run_metadata": _run(),
            **kwargs,
        }
    )


def test_a_gap_cannot_cite_a_record_that_is_not_in_the_dossier():
    with pytest.raises(ValidationError, match="cites records not in the dossier"):
        _dossier(gaps=[_gap(supporting_record_ids=[uuid4()])])


def test_a_gap_cannot_cite_an_unknown_conflict():
    with pytest.raises(ValidationError, match="cites an unknown conflict"):
        _dossier(gaps=[_gap(classification="CONFLICTING", conflict_id=uuid4())])


def test_every_gap_must_be_about_the_dossiers_pair():
    with pytest.raises(ValidationError, match="dossier's target and indication"):
        _dossier(gaps=[_gap(target="BRCA1")])


def test_risk_section_puts_blockers_first():
    minor = _record(section="risk", severity="minor", severity_rule_id="R3")
    blocker = _record(section="risk", severity="blocker", severity_rule_id="R1")
    major = _record(section="risk", severity="major", severity_rule_id="R2")
    dossier = _dossier(evidence=[minor, blocker, major])
    assert [r.severity for r in dossier.section("risk")] == ["blocker", "major", "minor"]


def test_sections_only_return_their_own_evidence():
    dossier = _dossier(evidence=[_record(section="supporting"), _record(section="unknown")])
    assert len(dossier.section("supporting")) == 1
    assert len(dossier.section("unknown")) == 1
    assert dossier.section("risk") == []


def test_unresolved_conflicts_are_listed_separately():
    """自動化評估不能把未裁決的案例算成對或錯，必須另外報。"""
    resolved = _conflict(
        resolution="human_adjudicated",
        adjudicated_position_index=0,
        adjudicated_by="生醫合作者",
        adjudicated_at=NOW,
    )
    dossier = _dossier(conflicts=[_conflict(), resolved])
    assert len(dossier.unresolved_conflicts()) == 1


def test_run_metadata_rejects_a_run_that_finished_before_it_started():
    with pytest.raises(ValidationError, match="cannot precede"):
        RunMetadata(started_at=NOW, completed_at=NOW - timedelta(seconds=1), plan_hash="h")


def test_cutoff_date_must_be_timezone_aware():
    with pytest.raises(ValidationError, match="timezone-aware"):
        RunMetadata(
            started_at=NOW,
            completed_at=NOW,
            plan_hash="h",
            cutoff_date=datetime(2020, 1, 1),
        )


def test_dossier_rejects_a_free_text_interpretation_field():
    """事實與詮釋分離：dossier 不接受自由文字的詮釋欄位。"""
    with pytest.raises(ValidationError):
        _dossier(summary="這個標的看起來值得投入")


# --- plan_hash ----------------------------------------------------------


def test_plan_hash_ignores_dict_key_order():
    from schemas import compute_plan_hash

    assert compute_plan_hash({"a": 1, "b": {"x": 1, "y": 2}}) == compute_plan_hash(
        {"b": {"y": 2, "x": 1}, "a": 1}
    )


def test_plan_hash_respects_step_order():
    """步驟的先後是計畫的一部分，換順序就是另一個計畫。"""
    from schemas import compute_plan_hash

    assert compute_plan_hash({"steps": ["a", "b"]}) != compute_plan_hash(
        {"steps": ["b", "a"]}
    )


def test_plan_hash_changes_with_content():
    from schemas import compute_plan_hash

    assert compute_plan_hash({"op": "x"}) != compute_plan_hash({"op": "y"})


def test_plan_hash_is_stable_across_calls():
    from schemas import compute_plan_hash

    plan = {"steps": [{"op": "get_target_pathways", "target": "APP"}]}
    assert compute_plan_hash(plan) == compute_plan_hash(plan)
