import json
from pathlib import Path

import pytest

from execution.compiler import compile_plan
from operation_rules import _grounding_text, evaluate_operation_rules, mention_is_grounded
from planner_acceptance import DEFAULT_HOPS, OPERATION_TABLE, evaluate_plan, load_acceptance_cases
from slot_planner import (
    ACTIVE_TRIAL_STATUSES,
    QuerySlots,
    SlotError,
    SlotPlanner,
    _less_data,
    assemble_plan,
    build_slot_prompt,
    evaluate_slots,
    expected_slots,
    states_active_trials,
    validate_slots,
)

FIXTURE = "tests/fixtures/planner_acceptance_cases.json"
CATEGORY_1 = [
    "pdac_known_targets",
    "kras_associated_diseases",
    "kras_variant_drugs",
    "olaparib_targets_indications",
]


def _cases():
    return {case.case_id: case for case in load_acceptance_cases(FIXTURE)}


@pytest.mark.parametrize("case_id", CATEGORY_1)
def test_question_set_labels_assemble_into_a_plan_every_ruler_accepts(case_id):
    case = _cases()[case_id]
    plan, _ = assemble_plan(case.question, expected_slots(case))

    assert evaluate_plan(case, plan).passed
    assert evaluate_operation_rules(plan).passed
    assert compile_plan(plan)  # executor reads the same names


def test_single_hop_plan_is_two_steps_with_table_safeguards():
    case = _cases()["pdac_known_targets"]
    plan, notes = assemble_plan(case.question, expected_slots(case))

    assert [(s.step_id, s.depends_on) for s in plan.plan_steps] == [
        ("resolve_disease_1", []),
        ("discover_targets_2", ["resolve_disease_1"]),
    ]
    assert plan.plan_steps[1].safeguards == OPERATION_TABLE["discover_targets"].required_safeguards
    assert len(plan.plan_steps[1].safeguards) == 4
    assert plan.plan_steps[1].inputs["resolve_disease_1"].output == "resolved_disease_1"
    assert notes == []


def test_plan_size_follows_the_table_not_the_model():
    sizes = {
        case_id: len(assemble_plan(case.question, expected_slots(case))[0].plan_steps)
        for case_id, case in _cases().items()
        if case_id in CATEGORY_1 + ["pdac_drug_repurposing", "pdac_nsclc_shared_targets"]
    }
    # resolves + hops + stated conditions, nothing more
    assert sizes == {
        "pdac_known_targets": 2,
        "kras_associated_diseases": 5,
        "kras_variant_drugs": 3,
        "olaparib_targets_indications": 5,
        "pdac_drug_repurposing": 4,
        "pdac_nsclc_shared_targets": 4,
    }


# Clinical trials are never named, so no hop starts from one.
@pytest.mark.parametrize("hop", sorted(h for h in DEFAULT_HOPS if h[0] != "clinical_trial"))
def test_every_default_hop_from_a_named_entity_compiles(hop):
    start, end = hop
    question = f"Which {end}s are linked to EXAMPLE?"
    slots = QuerySlots.model_validate(
        {
            "entities": [{"mention": "EXAMPLE", "type": start}],
            "paths": [{"start": "EXAMPLE", "types": [start, end]}],
        }
    )
    plan, _ = assemble_plan(question, slots)

    assert [step.operation for step in plan.plan_steps][-1] == DEFAULT_HOPS[hop]
    assert evaluate_operation_rules(plan).passed
    assert compile_plan(plan)


def test_check_without_stated_ranking_adds_the_table_default_ranking():
    case = _cases()["kras_associated_diseases"]
    labels = dict(case.expected_slots)
    labels["ranking"] = []
    plan, notes = assemble_plan(case.question, QuerySlots.model_validate(labels))

    rank = next(step for step in plan.plan_steps if step.operation == "rank_diseases")
    assert rank.ranking.primary_metric == "overall_association_score"
    assert notes and "rank_position needs disease_ranking" in notes[0]


def _slots(**changes):
    base = {
        "entities": [{"mention": "胰臟癌", "type": "disease"}],
        "paths": [{"start": "胰臟癌", "types": ["disease", "target"]}],
    }
    base.update(changes)
    return QuerySlots.model_validate(base)


QUESTION = _cases()["pdac_known_targets"].question


@pytest.mark.parametrize(
    "changes, expected",
    [
        ({"entities": [{"mention": "肺癌", "type": "disease"}],
          "paths": [{"start": "肺癌", "types": ["disease", "target"]}]},
         "not written in the question"),
        ({"paths": [{"start": "胰臟癌", "types": ["disease", "disease"]}]},
         "no operation walks disease -> disease"),
        ({"paths": [{"start": "胰臟癌", "types": ["target", "drug"]}]},
         "must begin with 'disease'"),
        ({"entities": [{"mention": "胰臟癌", "type": "disease"},
                       {"mention": "PDAC", "type": "disease"}]},
         "'PDAC' is not used by any path or check"),
        ({"ranking": [{"on_type": "drug", "metric": "overall_association_score"}]},
         "no path reaches 'drug' rows"),
        ({"ranking": [{"on_type": "target", "metric": "made_up_score"}]},
         "not a reviewed metric"),
        ({"checks": [{"kind": "rank_position", "entity": "KRAS"}]},
         "'KRAS' is not one of the entities"),
        ({"evidence": [{"attribute": "tractability", "of_type": "disease"}]},
         "not available for disease"),
    ],
)
def test_table_problems_are_named_row_by_row(changes, expected):
    problems = validate_slots(QUESTION, _slots(**changes))
    assert any(expected in problem for problem in problems), problems
    with pytest.raises(SlotError):
        assemble_plan(QUESTION, _slots(**changes))


def test_empty_unknown_field_is_ignored_but_a_stated_one_is_an_error():
    assert _slots(thresholds=[]).paths
    with pytest.raises(ValueError, match="thresholds"):
        _slots(thresholds=[{"metric": "overall_association_score", "value": 0.7}])


def test_variant_written_as_shorthand_is_grounded():
    question = _grounding_text("有哪些藥物作用在 KRAS G12C／G12D 上？")
    assert mention_is_grounded("KRAS G12D", question)
    assert mention_is_grounded("KRAS G12C", question)
    assert not mention_is_grounded("KRAS G13D", question)
    assert not mention_is_grounded("NRAS G12D", question)


def test_slot_acceptance_names_wrong_and_extra_rows():
    case = _cases()["pdac_known_targets"]
    model_table = _slots(
        entities=[{"mention": "胰臟癌（pancreatic ductal adenocarcinoma, PDAC）", "type": "disease"}],
        paths=[{"start": "胰臟癌", "types": ["disease", "target", "drug"]}],
        ranking=[{"on_type": "target", "metric": "overall_association_score"}],
    )
    result = evaluate_slots(expected_slots(case), model_table)

    assert not result.passed
    assert result.missing == ["path '胰臟癌' disease->target"]
    assert result.unexpected == [
        "path '胰臟癌' disease->target->drug",
        "ranking target overall_association_score descending",
    ]
    # The bracketed alias still matches the labelled entity.
    assert not any(item.startswith("entity") for item in result.missing + result.unexpected)


def test_prompt_is_built_from_the_table_and_stays_blind():
    prompt = build_slot_prompt()
    for (start, end) in DEFAULT_HOPS:
        assert f"{start} -> {end}" in prompt
    for case in load_acceptance_cases(FIXTURE):
        assert case.question not in prompt
    assert "step_id" not in prompt.split("Do not write a plan")[0]


class _FakeAgent:
    def __init__(self, replies):
        self.replies = list(replies)
        self.requests = []

    def invoke(self, request, config=None):
        self.requests.append(request)
        return {"text": self.replies.pop(0), "messages": []}


def test_planner_fixes_the_table_once_then_assembles(tmp_path):
    case = _cases()["olaparib_targets_indications"]
    wrong = {
        "entities": [{"mention": "Olaparib", "type": "drug"}, {"mention": "胰臟癌", "type": "disease"}],
        "paths": [{"start": "Olaparib", "types": ["drug", "drug"]}],
        "checks": [{"kind": "approved_indication", "entity": "胰臟癌"}],
    }
    agent = _FakeAgent([
        "<think>drug to targets</think>\n" + json.dumps(wrong, ensure_ascii=False),
        "```json\n" + json.dumps(case.expected_slots, ensure_ascii=False) + "\n```",
    ])
    checkpoint = tmp_path / "olaparib.report.json"
    report = SlotPlanner(agent=agent, model_label="fake").run_with_report(
        case.question, acceptance_case=case, checkpoint_path=checkpoint
    )

    assert report.status == "passed", report.errors
    assert len(report.attempts) == 2
    assert "no operation walks drug -> drug" in report.attempts[0].errors[0]
    assert "drug -> drug" in agent.requests[1]["messages"][-1]["content"]
    assert report.slot_acceptance.passed and report.plan_acceptance.passed
    assert report.plan_step_count == 5
    assert report.executed_retrieval_tools == [] and not report.evidence_collection_started
    assert json.loads(checkpoint.read_text())["status"] == "passed"


def test_an_unasked_ranking_goes_back_to_the_model():
    # The question asks for the targets, not an order. Before the grounding
    # check this table assembled and ran; now the model is told to remove it.
    case = _cases()["pdac_known_targets"]
    misread = {
        "entities": [{"mention": "胰臟癌（pancreatic ductal adenocarcinoma, PDAC）", "type": "disease"}],
        "paths": [{"start": "胰臟癌（pancreatic ductal adenocarcinoma, PDAC）", "types": ["disease", "target"]}],
        "ranking": [{"on_type": "target", "metric": "overall_association_score"}],
    }
    fixed = {k: v for k, v in misread.items() if k != "ranking"}
    agent = _FakeAgent([json.dumps(misread, ensure_ascii=False), json.dumps(fixed, ensure_ascii=False)])
    report = SlotPlanner(agent=agent, model_label="fake").run_with_report(
        case.question, acceptance_case=case
    )

    assert any("does not ask to order" in e for e in report.attempts[0].errors)
    assert len(report.attempts) == 2
    assert report.final_plan is not None
    assert not report.slots.ranking


# ------------------------------------------------------------ two-hop: repurposing

REPURPOSING = "pdac_drug_repurposing"
def test_repurposing_labels_assemble_a_joined_two_hop_plan():
    case = _cases()[REPURPOSING]
    plan, _ = assemble_plan(case.question, expected_slots(case))

    assert [(s.operation, s.depends_on) for s in plan.plan_steps] == [
        ("resolve_disease", []),
        ("discover_targets", ["resolve_disease_1"]),
        ("retrieve_target_drugs", ["discover_targets_2"]),
        ("join_disease_target_drug", ["discover_targets_2", "retrieve_target_drugs_3"]),
    ]
    join = plan.plan_steps[-1]
    assert join.filters == {"existing_drug": True}
    assert "disease_target_drug_join" in join.aggregation
    assert join.sources == []  # local analysis
    assert evaluate_operation_rules(plan).passed
    assert compile_plan(plan)
    # The question asks for no ranking (set v1.1), so the plan meets the whole
    # answer sheet.
    assert evaluate_plan(case, plan).passed


def _repurposing(**changes):
    case = _cases()[REPURPOSING]
    labels = {**case.expected_slots, **changes}
    return case.question, QuerySlots.model_validate(labels)


def test_ranking_drugs_by_target_association_needs_the_join():
    question, slots = _repurposing(
        combine=[],
        ranking=[{"on_type": "drug", "metric": "overall_association_score"}],
    )
    problems = validate_slots(question, slots)
    assert any("drug rows do not carry overall_association_score" in p for p in problems)


def test_joined_path_can_be_ranked_by_target_association():
    question, slots = _repurposing(
        ranking=[{"on_type": "drug", "metric": "overall_association_score"}],
    )
    question += "請依關聯強度排序。"  # the ranking must be asked for
    plan, _ = assemble_plan(question, slots)

    rank = plan.plan_steps[-1]
    assert rank.operation == "rank_candidates"
    assert rank.depends_on == ["join_disease_target_drug_4"]
    assert evaluate_operation_rules(plan).passed
    assert compile_plan(plan)


@pytest.mark.parametrize(
    "combine, expected",
    [
        ([{"kind": "join_path", "paths": [1]}], "outside paths"),
        ([{"kind": "union", "paths": [0]}], "unknown kind 'union'"),
        ([{"kind": "intersect", "paths": [0]}], "intersect needs paths from at least two"),
    ],
)
def test_combine_rows_are_checked(combine, expected):
    question, slots = _repurposing(combine=combine)
    assert any(expected in p for p in validate_slots(question, slots))


def test_join_over_a_single_hop_path_is_rejected():
    slots = _slots(combine=[{"kind": "join_path", "paths": [0]}])
    assert any("no operation joins disease -> target" in p for p in validate_slots(QUESTION, slots))


def test_alias_is_one_entity_and_must_be_written_in_the_question():
    question, slots = _repurposing(
        paths=[{"start": "PDAC", "types": ["disease", "target", "drug"]}]
    )
    assert validate_slots(question, slots) == []
    _, bad = _repurposing(
        entities=[{"mention": "胰臟癌", "type": "disease", "aliases": ["pancreatic cancer"]}]
    )
    assert any("'pancreatic cancer' is not written" in p for p in validate_slots(question, bad))


def test_prompt_lists_the_join_from_the_table():
    assert "join_path (paths of disease -> target -> drug)" in build_slot_prompt()


# ------------------------------------------------------------ two-hop: shared targets

SHARED = "pdac_nsclc_shared_targets"


def test_shared_targets_merge_both_paths_into_one_per_disease_step():
    case = _cases()[SHARED]
    plan, _ = assemble_plan(case.question, expected_slots(case))

    assert [(s.step_id, s.depends_on) for s in plan.plan_steps] == [
        ("resolve_diseases_1", []),
        ("discover_targets_per_disease_2", ["resolve_diseases_1"]),
        ("intersect_targets_3", ["discover_targets_per_disease_2"]),
        ("compare_association_evidence_4", ["intersect_targets_3"]),
    ]
    assert plan.plan_steps[1].entity_refs == ["disease_1", "disease_2"]
    assert plan.plan_steps[3].aggregation["report_scores_per_disease"]["combined_score"] is False
    assert evaluate_plan(case, plan).passed
    assert evaluate_operation_rules(plan).passed
    assert compile_plan(plan)


def test_same_shape_paths_are_merged_even_without_intersect():
    # Two separate discover_targets steps would overwrite each other on the board.
    question = "胰臟癌和非小細胞肺癌各有哪些相關標的？"
    slots = QuerySlots.model_validate({
        "entities": [{"mention": "胰臟癌", "type": "disease"}, {"mention": "非小細胞肺癌", "type": "disease"}],
        "paths": [{"start": "胰臟癌", "types": ["disease", "target"]},
                  {"start": "非小細胞肺癌", "types": ["disease", "target"]}],
    })
    plan, _ = assemble_plan(question, slots)
    assert [s.operation for s in plan.plan_steps] == ["resolve_diseases", "discover_targets_per_disease"]
    assert compile_plan(plan)


def test_same_shape_multi_hop_paths_cannot_be_merged_yet():
    question = "胰臟癌和非小細胞肺癌的相關標的上有哪些藥物？"
    slots = QuerySlots.model_validate({
        "entities": [{"mention": "胰臟癌", "type": "disease"}, {"mention": "非小細胞肺癌", "type": "disease"}],
        "paths": [{"start": "胰臟癌", "types": ["disease", "target", "drug"]},
                  {"start": "非小細胞肺癌", "types": ["disease", "target", "drug"]}],
    })
    assert any("only a single hop" in p for p in validate_slots(question, slots))


def test_intersect_needs_paths_of_the_same_shape():
    case = _cases()[SHARED]
    labels = dict(case.expected_slots)
    labels["paths"] = [labels["paths"][0], {"start": "非小細胞肺癌", "types": ["disease", "drug"]}]
    problems = validate_slots(case.question, QuerySlots.model_validate(labels))
    assert any("intersect needs paths of the same shape" in p for p in problems)


def test_prompt_lists_intersect_but_not_its_table_follow_up():
    prompt = build_slot_prompt()
    assert "intersect (paths of disease -> target)" in prompt
    assert "compare_association_evidence" not in prompt


def test_single_object_where_a_list_belongs_is_wrapped_and_recorded():
    case = _cases()[SHARED]
    labels = dict(case.expected_slots)
    labels["combine"] = labels["combine"][0]  # model wrote an object, not a list
    agent = _FakeAgent([json.dumps(labels, ensure_ascii=False)])
    report = SlotPlanner(agent=agent, model_label="fake").run_with_report(
        case.question, acceptance_case=case
    )

    assert report.status == "passed", report.errors
    assert len(report.attempts) == 1
    assert report.attempts[0].normalizations == ["combine: wrapped a single object in a list"]


def test_metric_synonym_and_gene_with_mutations_are_normalized():
    case = _cases()["kras_variant_drugs"]
    labels = json.loads(json.dumps(case.expected_slots))
    labels["entities"][0]["mention"] = "KRAS G12C／G12D"
    labels["paths"][0]["start"] = "KRAS G12C／G12D"
    agent = _FakeAgent([json.dumps(labels, ensure_ascii=False)])
    report = SlotPlanner(agent=agent, model_label="fake").run_with_report(
        case.question, acceptance_case=case
    )
    assert report.status == "passed", report.errors
    assert [e.mention for e in report.final_plan.entities] == ["KRAS G12C", "KRAS G12D"]
    assert report.attempts[0].normalizations == [
        "entities: 'KRAS G12C／G12D' -> gene 'KRAS' with variants ['G12C', 'G12D']"
    ]

    case = _cases()["kras_associated_diseases"]
    labels = json.loads(json.dumps(case.expected_slots))
    labels["ranking"][0]["metric"] = "association_score"
    agent = _FakeAgent([json.dumps(labels, ensure_ascii=False)])
    report = SlotPlanner(agent=agent, model_label="fake").run_with_report(
        case.question, acceptance_case=case
    )
    assert report.status == "passed", report.errors
    assert report.attempts[0].normalizations == [
        "ranking: association_score -> overall_association_score"
    ]


def test_reasoning_effort_is_low_on_nim_only(monkeypatch):
    from slot_planner import slot_reasoning_effort

    monkeypatch.setenv("LLM_PROVIDER", "nim")
    monkeypatch.delenv("SLOT_PLANNER_REASONING_EFFORT", raising=False)
    assert slot_reasoning_effort() == "low"
    monkeypatch.setenv("SLOT_PLANNER_REASONING_EFFORT", "default")
    assert slot_reasoning_effort() is None
    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    monkeypatch.delenv("SLOT_PLANNER_REASONING_EFFORT", raising=False)
    assert slot_reasoning_effort() is None


def test_reasoning_budget_is_capped_on_nim_only(monkeypatch):
    from slot_planner import slot_reasoning_budget

    monkeypatch.setenv("LLM_PROVIDER", "nim")
    monkeypatch.delenv("SLOT_PLANNER_REASONING_BUDGET", raising=False)
    assert slot_reasoning_budget() == 1000
    monkeypatch.setenv("SLOT_PLANNER_REASONING_BUDGET", "2500")
    assert slot_reasoning_budget() == 2500
    monkeypatch.setenv("SLOT_PLANNER_REASONING_BUDGET", "default")
    assert slot_reasoning_budget() is None
    monkeypatch.setenv("SLOT_PLANNER_REASONING_BUDGET", "-5")
    with pytest.raises(ValueError):
        slot_reasoning_budget()
    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    monkeypatch.delenv("SLOT_PLANNER_REASONING_BUDGET", raising=False)
    assert slot_reasoning_budget() is None



# ------------------------------------------------------------ all labelled questions

# Answer-sheet keys that no table operation or adapter defines, per question.
# The assembled Plans pass the operation rules and compile; these are the
# remaining differences from the old answer sheet, kept here so a change to
# either side is visible.
ANSWER_SHEET_GAPS = {
    # Not scored (set v1.3): no slot can express a ranking of tissues yet.
    "shp2_fak_safety_expression": {"missing_ranking": ["expression_by_tissue"]},
}
# Labels that cannot assemble (none since v1.3: the first-in-class question now
# states its threshold).
BLOCKED: set[str] = set()
# No label yet: the slot table cannot express their chains. Both are unscored.
NOT_COVERED = {"pdac_clinical_mechanism_distribution", "pdac_withdrawn_terminated_drugs"}


def test_every_question_is_labelled_blocked_or_named_as_not_covered():
    cases = _cases()
    labelled = {case_id for case_id, case in cases.items() if case.expected_slots}
    assert labelled | NOT_COVERED == set(cases)
    assert not labelled & NOT_COVERED
    assert BLOCKED <= labelled
    # A question without a label is never scored (set v1.3).
    assert all(not cases[case_id].scored and cases[case_id].not_scored_reason for case_id in NOT_COVERED)


@pytest.mark.parametrize(
    "case_id",
    sorted(case_id for case_id, case in _cases().items() if case.expected_slots and case_id not in BLOCKED),
)
def test_labelled_question_assembles_an_executable_plan(case_id):
    case = _cases()[case_id]
    plan, _ = assemble_plan(case.question, expected_slots(case))

    assert evaluate_operation_rules(plan).passed
    assert compile_plan(plan)
    rubric = evaluate_plan(case, plan)
    gaps = {
        key: value for key, value in rubric.model_dump().items()
        if key.startswith("missing") and value and key != "missing_operations"
    }
    assert gaps == ANSWER_SHEET_GAPS.get(case_id, {})


def _without_threshold(question: str) -> str:
    """The first-in-class question with "strong" in place of its number."""
    assert "分數 ≥ 0.5" in question
    return question.replace("分數 ≥ 0.5", "很強")


def test_first_in_class_needs_the_threshold_its_question_states():
    case = _cases()["pdac_first_in_class_opportunity"]
    # Set v1.3: the question states the threshold, and the label carries it.
    assert "≥ 0.5" in case.question
    plan, _ = assemble_plan(case.question, expected_slots(case))
    by_operation = {s.operation: s for s in plan.plan_steps}
    assert by_operation["filter_first_in_class_candidates"].filters == {
        "max_genetic_somatic_score": {"gte": 0.5}
    }
    rank = plan.plan_steps[-1]
    assert rank.operation == "rank_opportunities"
    assert set(rank.depends_on) == {
        by_operation["filter_first_in_class_candidates"].step_id,
        by_operation["retrieve_tractability"].step_id,
    }
    assert evaluate_operation_rules(plan).passed
    assert compile_plan(plan)
    unstated = {k: v for k, v in case.expected_slots.items() if k != "filters"}
    # The question states the number, so a table without it is rejected.
    with pytest.raises(SlotError, match="states a threshold"):
        assemble_plan(case.question, QuerySlots.model_validate(unstated))


def test_first_in_class_without_a_number_orders_instead_of_cutting():
    # "Strong" with no number: no cutoff on the candidates; the named analysis
    # orders them by the same score, strongest first.
    case = _cases()["pdac_first_in_class_opportunity"]
    unstated = {k: v for k, v in case.expected_slots.items() if k != "filters"}
    question = _without_threshold(case.question)
    plan, notes = assemble_plan(question, QuerySlots.model_validate(unstated))
    by_operation = {s.operation: s for s in plan.plan_steps}
    assert by_operation["filter_first_in_class_candidates"].filters == {}
    rank = plan.plan_steps[-1]
    assert rank.operation == "rank_opportunities"
    assert rank.ranking.primary_metric == "max_genetic_somatic_score"
    assert rank.ranking.direction == "descending"
    assert any("no cutoff" in note for note in notes)
    assert evaluate_operation_rules(plan).passed
    assert compile_plan(plan)


def test_reading_is_scored_even_when_assembly_is_blocked(monkeypatch):
    import slot_planner

    case = _cases()["pdac_first_in_class_opportunity"]

    def blocked(*args, **kwargs):
        raise SlotError(["analyses: assembly blocked for this test"])

    monkeypatch.setattr(slot_planner, "assemble_plan", blocked)
    # The assembly failure goes back to the model; it repeats the same table.
    agent = _FakeAgent([json.dumps(case.expected_slots, ensure_ascii=False)] * 3)
    report = SlotPlanner(agent=agent, model_label="fake").run_with_report(
        case.question, acceptance_case=case
    )
    assert report.status == "failed"
    assert len(report.attempts) == 3
    assert report.slot_acceptance.passed
    assert any("assembly blocked" in error for error in report.errors)


def test_a_table_missing_the_stated_threshold_gets_a_fix_up():
    case = _cases()["pdac_first_in_class_opportunity"]
    unstated = {k: v for k, v in case.expected_slots.items() if k != "filters"}
    agent = _FakeAgent([
        json.dumps(unstated, ensure_ascii=False),
        json.dumps(case.expected_slots, ensure_ascii=False),
    ])
    report = SlotPlanner(agent=agent, model_label="fake").run_with_report(
        case.question, acceptance_case=case
    )
    assert len(report.attempts) == 2
    assert any("threshold" in error for error in report.attempts[0].errors)
    assert "threshold" in agent.requests[1]["messages"][-1]["content"]
    assert report.final_plan is not None
    assert report.status == "passed", report.errors


def test_context_entities_are_recorded_but_not_resolved():
    case = _cases()["shp2_fak_safety_expression"]
    plan, _ = assemble_plan(case.question, expected_slots(case))
    assert {e.mention for e in plan.entities} == {"SHP2", "FAK", "KRAS pathway", "正常組織"}
    resolved = {ref for s in plan.plan_steps if s.operation.startswith("resolve") for ref in s.entity_refs}
    assert resolved == {"target_1", "target_2"}
    with pytest.raises(ValueError, match="context"):
        QuerySlots.model_validate({"entities": [{"mention": "x", "type": "tissue"}], "paths": []})


def test_threshold_filter_needs_a_number_and_a_known_operator():
    case = _cases()["pdac_score_tractability_filter"]
    labels = json.loads(json.dumps(case.expected_slots))
    labels["filters"][0]["value"] = "high"
    problems = validate_slots(case.question, QuerySlots.model_validate(labels))
    assert any("needs a threshold" in p for p in problems)


def test_analysis_metric_evidence_is_added_when_another_producer_met_the_contract():
    # Live NIM reading of the CLDN18.2 question (slot_all18_v1): the model asked
    # for evidence_by_type and no evidence_type filter. compare_evidence_types
    # ranks by datasource_contribution, which needs datasource_evidence.
    case = _cases()["cldn182_pdac_evidence_types"]
    slots = QuerySlots.model_validate({
        "entities": [
            {"mention": "CLDN18.2", "type": "target"},
            {"mention": "胰臟癌", "type": "disease"},
        ],
        "paths": [{"start": "CLDN18.2", "types": ["target", "disease"], "end": "胰臟癌"}],
        "evidence": [{"attribute": "evidence_by_type", "of_type": "association"}],
        "analyses": [{"name": "compare_evidence_types"}],
        # Since 2026-11-25 the grounding check requires the three named types.
        "filters": [{"name": "evidence_type", "on_type": "association",
                     "value": ["somatic_mutation", "rna_expression", "literature"]}],
    })
    plan, notes = assemble_plan(case.question, slots)
    by_operation = {step.operation: step for step in plan.plan_steps}
    assert by_operation["retrieve_datasource_evidence"].step_id in (
        by_operation["compare_evidence_types"].depends_on
    )
    assert any("datasource_evidence" in note for note in notes)
    assert evaluate_operation_rules(plan).passed
    assert compile_plan(plan)


def test_analysis_metric_already_upstream_adds_no_edge():
    case = _cases()["kras_pdac_datasource_contribution"]
    plan, _ = assemble_plan(case.question, expected_slots(case))
    rank = next(s for s in plan.plan_steps if s.operation == "rank_datasource_contributions")
    assert [plan.plan_steps[i].operation for i, s in enumerate(plan.plan_steps) if s.step_id in rank.depends_on] == [
        "retrieve_datasource_scores"
    ]


# ------------------------------------------------------------ entity lookup

from query_opentargets import OpenTargetsError, search_entity_candidates
from slot_planner import default_entity_search, lookup_entities

KRAS_ID, PTPN11_ID, PDAC_ID = "ENSG00000133703", "ENSG00000179295", "MONDO_0005184"
# Hits as Open Targets returned them (2026-11-20); its search is fuzzy.
OT_HITS = {
    ("KRAS", "target"): [{"id": KRAS_ID, "name": "KRAS"}, {"id": "ENSG00000220635", "name": "KRASP1"}],
    ("KRAS", "drug"): [{"id": "CHEMBL4535757", "name": "SOTORASIB"}],
    ("SHP2", "target"): [{"id": PTPN11_ID, "name": "PTPN11"}, {"id": "ENSG00000137078", "name": "SIT1"}],
    ("PDAC", "disease"): [{"id": PDAC_ID, "name": "pancreatic ductal adenocarcinoma"}],
    ("gastric carcinoma", "disease"): [{"id": "MONDO_0004950", "name": "gastric carcinoma"}],
    ("CLDN18", "target"): [{"id": "ENSG00000066405", "name": "CLDN18"}],
    ("pancreatic ductal adenocarcinoma", "disease"): [
        {"id": PDAC_ID, "name": "pancreatic ductal adenocarcinoma"},
        {"id": "MONDO_0002666", "name": "pancreatic signet ring cell adenocarcinoma"},
    ],
}


class _FakeSearch:
    def __init__(self, hits=OT_HITS, error=None):
        self.hits, self.error, self.calls = hits, error, []

    def __call__(self, name, entity):
        self.calls.append((name, entity))
        if self.error:
            raise self.error
        return list(self.hits.get((name, entity), []))


def test_lookup_takes_only_exact_names_and_warns_about_near_hits():
    slots = QuerySlots.model_validate({
        "entities": [
            {"mention": "KRAS", "type": "target"},
            {"mention": "SHP2", "type": "target"},
            {"mention": "胃癌", "type": "disease", "english_name": "gastric carcinoma"},
            {"mention": "KRAS pathway", "type": "mechanism", "role": "context"},
        ],
    })
    lookups, warnings = lookup_entities(slots, _FakeSearch())

    by_mention = {lookup.mention: lookup for lookup in lookups}
    assert set(by_mention) == {"KRAS", "SHP2", "胃癌"}  # context is not looked up
    assert (by_mention["KRAS"].status, by_mention["KRAS"].entity_id) == ("verified", KRAS_ID)
    assert by_mention["胃癌"].entity_id == "MONDO_0004950"
    assert by_mention["胃癌"].tried == ["gastric carcinoma"]  # stops at the hit
    # SHP2's top hit is PTPN11, but a near hit is never taken.
    assert by_mention["SHP2"].status == "not_found" and by_mention["SHP2"].entity_id is None
    assert len(warnings) == 1
    assert "'SHP2' left unresolved" in warnings[0] and f"PTPN11 ({PTPN11_ID})" in warnings[0]


def test_lookup_warns_about_a_name_found_only_under_another_type():
    slots = QuerySlots.model_validate({"entities": [{"mention": "KRAS", "type": "drug"}]})
    lookups, warnings = lookup_entities(slots, _FakeSearch())

    assert lookups[0].status == "other_type" and lookups[0].other_type == "target"
    assert lookups[0].entity_id is None
    assert "typed drug" in warnings[0] and f"target KRAS ({KRAS_ID})" in warnings[0]


def test_lookup_warns_about_names_shared_by_several_hits():
    twins = {("FAK", "target"): [{"id": "A", "name": "FAK"}, {"id": "B", "name": "fak"}]}
    slots = QuerySlots.model_validate({"entities": [{"mention": "FAK", "type": "target"}]})
    lookups, warnings = lookup_entities(slots, _FakeSearch(twins))

    assert lookups[0].status == "ambiguous" and [c["id"] for c in lookups[0].candidates] == ["A", "B"]
    assert "several Open Targets targets" in warnings[0]


def test_lookup_never_searches_chinese_names():
    slots = QuerySlots.model_validate({"entities": [{"mention": "胃癌", "type": "disease"}]})
    search = _FakeSearch()
    lookups, warnings = lookup_entities(slots, search)

    assert search.calls == []  # Open Targets search is English
    assert lookups[0].status == "not_found" and "no English name" in warnings[0]


def _with_english_names(labels, names):
    table = json.loads(json.dumps(labels))
    for entity in table["entities"]:
        if entity["mention"] in names:
            entity["english_name"] = names[entity["mention"]]
    return json.dumps(table, ensure_ascii=False)


def test_verified_ids_go_into_the_plan():
    case = _cases()["kras_pdac_datasource_contribution"]
    agent = _FakeAgent([
        _with_english_names(case.expected_slots, {"PDAC": "pancreatic ductal adenocarcinoma"})
    ])
    report = SlotPlanner(agent=agent, model_label="fake", entity_search=_FakeSearch()).run_with_report(
        case.question, acceptance_case=case
    )

    assert report.status == "passed", report.errors  # english_name is not a label
    assert report.lookup_warnings == []
    ids = {e.mention: (e.entity_id, e.resolution_status) for e in report.final_plan.entities}
    assert ids == {"KRAS": (KRAS_ID, "verified"), "PDAC": (PDAC_ID, "verified")}
    assert compile_plan(report.final_plan)


def test_an_unverified_name_never_costs_a_model_call():
    case = _cases()["kras_pdac_datasource_contribution"]
    agent = _FakeAgent([json.dumps(case.expected_slots)])
    search = _FakeSearch({})  # KRAS finds nothing this time
    report = SlotPlanner(agent=agent, model_label="fake", entity_search=search).run_with_report(
        case.question, acceptance_case=case
    )

    assert report.status == "passed", report.errors
    assert len(report.attempts) == 1 and report.attempts[0].errors == []
    assert len(report.lookup_warnings) == 2  # KRAS and PDAC both find nothing
    assert "'KRAS' left unresolved" in report.lookup_warnings[0]
    status = {e.mention: e.resolution_status for e in report.final_plan.entities}
    assert status == {"KRAS": "unresolved", "PDAC": "unresolved"}


def test_lookup_runs_only_on_the_accepted_table():
    case = _cases()["olaparib_targets_indications"]
    wrong = {"entities": [{"mention": "Olaparib", "type": "drug"}],
             "paths": [{"start": "Olaparib", "types": ["drug", "drug"]}]}
    search = _FakeSearch()
    agent = _FakeAgent([json.dumps(wrong), json.dumps(case.expected_slots, ensure_ascii=False)])
    report = SlotPlanner(agent=agent, model_label="fake", entity_search=search).run_with_report(
        case.question, acceptance_case=case
    )

    assert len(report.attempts) == 2 and report.attempts[0].entity_lookups == []
    assert [lookup.mention for lookup in report.entity_lookups] == ["Olaparib", "胰臟癌"]


def test_a_failed_search_skips_the_lookup_without_failing_the_plan():
    case = _cases()["kras_pdac_datasource_contribution"]
    agent = _FakeAgent([json.dumps(case.expected_slots)])
    search = _FakeSearch(error=OpenTargetsError("Open Targets request failed: timeout"))
    report = SlotPlanner(agent=agent, model_label="fake", entity_search=search).run_with_report(
        case.question, acceptance_case=case
    )

    assert report.status == "passed" and len(report.attempts) == 1
    assert "timeout" in report.attempts[0].lookup_error
    assert report.lookup_warnings[0].startswith("entity lookup skipped")
    assert {e.resolution_status for e in report.final_plan.entities} == {"unresolved"}


def test_lookup_is_on_by_default_only_for_the_configured_model(monkeypatch):
    assert SlotPlanner(agent=_FakeAgent([]), model_label="fake").entity_search is None
    monkeypatch.delenv("SLOT_ENTITY_LOOKUP", raising=False)
    assert default_entity_search() is search_entity_candidates
    monkeypatch.setenv("SLOT_ENTITY_LOOKUP", "off")
    assert default_entity_search() is None


def test_prompt_asks_for_the_english_name():
    assert '"english_name"' in build_slot_prompt()


# ------------------------------------------------------------ review of 2026-11-22

from execution.analysis import stratify_targets


def test_pocket_filter_counts_buckets_that_show_a_known_binding_site():
    def assessed(*buckets):
        return {"assessments": [{"modality": m, "label": label, "value": True} for m, label in buckets]}

    rows = [{"target_id": t, "rank": 1, "overall_association_score": 0.9} for t in ("P", "D", "F", "N")]
    tractability = {"by_target": {
        "P": assessed(("SM", "Med-Quality Pocket")),
        # A small-molecule drug binds it (KRAS: approved drug, ligand structure).
        "D": assessed(("SM", "Approved Drug"), ("SM", "Structure with Ligand")),
        "F": assessed(("SM", "Druggable Family"), ("AB", "UniProt loc high conf")),  # family only
    }}
    view = {row["target_id"]: row for row in stratify_targets(rows, {}, tractability)}

    assert view["P"]["small_molecule_pocket"] is True
    assert view["D"]["small_molecule_pocket"] is True
    assert view["F"]["small_molecule_pocket"] is False
    assert view["N"]["small_molecule_pocket"] is None  # not assessed is not "no pocket"


def test_a_pocket_filter_shows_why_each_target_was_kept_or_left_out():
    # A target with only a druggable-family bucket is left out, and the reader
    # sees its buckets beside "excluded".
    from execution.adapters import ADAPTERS
    from execution.contracts import StepContext

    def assessed(*buckets):
        return {"assessments": [{"modality": m, "label": label, "value": True} for m, label in buckets]}

    rows = [
        {"target_id": t, "target_symbol": t, "rank": i, "overall_association_score": 0.9}
        for i, t in enumerate(("SMAD4", "KRAS", "N"), 1)
    ]
    board = {
        "target_candidates": {"targets": rows},
        "tractability_evidence": {"by_target": {
            "SMAD4": assessed(("SM", "High-Quality Pocket")),
            "KRAS": assessed(("SM", "Druggable Family"), ("AB", "GO CC high conf")),
        }},
    }
    ctx = StepContext(step_id="f", operation="filter_targets", entities={}, board=board,
                      filters={"small_molecule_pocket": {"eq": True}}, ranking=None)
    result = ADAPTERS["filter_targets"].run(ctx)
    judged = {row["target_id"]: row for row in result.payload["judged"]}
    assert judged["SMAD4"]["outcome"] == "kept"
    assert judged["KRAS"]["outcome"] == "excluded"
    assert judged["KRAS"]["values"] == {"small_molecule_pocket": False}
    assert judged["KRAS"]["tractable_buckets"] == ["SM: Druggable Family", "AB: GO CC high conf"]
    assert judged["N"]["outcome"] == "unevaluable" and judged["N"]["tractable_buckets"] is None


def test_score_and_pocket_question_assembles_the_pocket_filter():
    case = _cases()["pdac_score_tractability_filter"]
    plan, _ = assemble_plan(case.question, expected_slots(case))
    step = next(s for s in plan.plan_steps if s.operation == "filter_targets")
    assert step.filters == {"overall_association_score": {"gt": 0.7}, "small_molecule_pocket": {"eq": True}}
    assert not evaluate_plan(case, plan).missing_filters


from slot_planner import ISOFORM_SAFEGUARD, _isoform_gene


# Hits as search_entity_candidates returns them when no hit carries the name:
# with the hits' exact synonyms (Open Targets 26.09, checked 2026-11-27).
SYNONYM_HITS = {
    ("PDAC", "disease"): [
        {"id": PDAC_ID, "name": "pancreatic ductal adenocarcinoma",
         "synonyms": ["ductal adenocarcinoma of pancreas", "PDAC"]},
    ],
    ("pancreatic carcinoma", "disease"): [
        {"id": "MONDO_0005192", "name": "exocrine pancreatic carcinoma",
         "synonyms": ["carcinoma of pancreas", "pancreatic carcinoma"]},
        {"id": "MONDO_0015278", "name": "familial pancreatic carcinoma",
         "synonyms": ["familial pancreatic cancer"]},
    ],
    ("pancreatic cancer", "disease"): [
        {"id": "MONDO_0021040", "name": "pancreatic neoplasm", "synonyms": ["pancreatic cancer"]},
        {"id": "MONDO_0005192", "name": "exocrine pancreatic carcinoma",
         "synonyms": ["pancreatic carcinoma"]},
        {"id": "MONDO_0009831", "name": "malignant pancreatic neoplasm",
         "synonyms": ["pancreatic cancer"]},
    ],
    ("lung cancer", "disease"): [
        {"id": "MONDO_0008903", "name": "lung cancer"},
        {"id": "MONDO_0005138", "name": "lung carcinoma"},
    ],
    ("SHP2", "target"): [
        {"id": PTPN11_ID, "name": "PTPN11", "synonyms": ["SHP-2", "SHP2", "PTP2C"]},
        {"id": "ENSG00000137078", "name": "SIT1", "synonyms": ["SHP2-interacting"]},
    ],
}


def test_one_rule_for_every_name_name_or_exact_synonym():
    slots = QuerySlots.model_validate({"entities": [
        {"mention": "PDAC", "type": "disease"},
        {"mention": "胰臟癌", "type": "disease", "english_name": "pancreatic carcinoma"},
        {"mention": "肺癌", "type": "disease", "english_name": "lung cancer"},
        {"mention": "SHP2", "type": "target"},
    ]})
    lookups, warnings = lookup_entities(slots, _FakeSearch(SYNONYM_HITS))

    found = {l.mention: (l.status, l.entity_id, l.matched_on) for l in lookups}
    assert found == {
        "PDAC": ("verified", PDAC_ID, "synonym"),
        # No fixed answer for 胰臟癌: the rule takes the disease whose exact
        # synonym is the English name the model wrote.
        "胰臟癌": ("verified", "MONDO_0005192", "synonym"),
        "肺癌": ("verified", "MONDO_0008903", "name"),
        "SHP2": ("verified", PTPN11_ID, "synonym"),
    }
    assert warnings == []
    assert all(set(c) == {"id", "name"} for l in lookups for c in l.candidates)


def test_a_synonym_shared_by_several_hits_is_not_guessed():
    slots = QuerySlots.model_validate({"entities": [
        {"mention": "胰臟癌", "type": "disease", "english_name": "pancreatic cancer"},
    ]})
    lookups, warnings = lookup_entities(slots, _FakeSearch(SYNONYM_HITS))

    assert lookups[0].status == "ambiguous" and lookups[0].entity_id is None
    assert {c["id"] for c in lookups[0].candidates} == {"MONDO_0021040", "MONDO_0009831"}
    assert "several Open Targets diseases" in warnings[0]


def test_execution_resolves_names_by_the_same_rule(monkeypatch):
    import query_opentargets

    monkeypatch.setattr(
        query_opentargets, "search_entity_candidates",
        lambda name, entity, limit=5: [dict(hit) for hit in SYNONYM_HITS[(name, entity)]],
    )
    assert query_opentargets.resolve_entity("SHP2", "target") == {
        "id": PTPN11_ID, "name": "PTPN11", "symbol": "PTPN11",
    }
    assert query_opentargets.resolve_entity("PDAC", "disease")["id"] == PDAC_ID
    with pytest.raises(query_opentargets.EntityResolutionError):
        query_opentargets.resolve_entity("pancreatic cancer", "disease")


def test_an_isoform_mention_is_flagged_without_a_lookup():
    assert _isoform_gene("CLDN18.2") == "CLDN18"
    assert _isoform_gene("KRAS") is None and _isoform_gene("胰臟癌") is None
    for case_id in ("cldn182_pdac_evidence_types", "compare_kras_cldn182_pdac"):
        case = _cases()[case_id]
        plan, notes = assemble_plan(case.question, expected_slots(case))  # no lookup
        resolve = next(
            s for s in plan.plan_steps
            if s.operation.startswith("resolve") and "CLDN18.2" in s.description
        )
        assert ISOFORM_SAFEGUARD in resolve.safeguards and "CLDN18 的異構體" in resolve.description
        assert not evaluate_plan(case, plan).missing_safeguards  # the set requires it
        assert evaluate_operation_rules(plan).passed and compile_plan(plan)


def test_the_set_file_carries_its_version_and_data_snapshot(tmp_path):
    from planner_acceptance import load_acceptance_set_info

    info = load_acceptance_set_info(FIXTURE)
    assert info["version"] == "1.7"
    assert info["data_snapshot"]["open_targets_data_release"] == "26.09"
    cases = load_acceptance_cases(FIXTURE)
    assert len(cases) == 18
    # v1.3: three questions kept out of scores until their labels can be written.
    assert sorted(c.case_id for c in cases if not c.scored) == [
        "pdac_clinical_mechanism_distribution",
        "pdac_withdrawn_terminated_drugs",
        "shp2_fak_safety_expression",
    ]
    mechanism = next(c for c in cases if c.case_id == "pdac_clinical_mechanism_distribution")
    assert mechanism.definitions["mechanism_category_rule"]["priority"][0] == "cell_therapy"
    bare = tmp_path / "bare.json"  # an unversioned list still loads
    bare.write_text(json.dumps([json.loads(Path(FIXTURE).read_text())["cases"][0]]), encoding="utf-8")
    assert load_acceptance_set_info(bare) == {} and len(load_acceptance_cases(bare)) == 1


def test_every_required_filter_is_one_a_plan_can_carry():
    # Set v1.3 review: answer sheets named filters no step supports
    # (target_family_kinase, minimum_phase, ...), so no plan could ever pass.
    from planner_acceptance import FILTER_RULES, OPERATION_TABLE

    carriable = set(FILTER_RULES) | {
        name for entry in OPERATION_TABLE.values() for name in entry.supported_filters
    }
    bad = {
        case_id: sorted(set(case.required_filters) - carriable)
        for case_id, case in _cases().items()
        if set(case.required_filters) - carriable
    }
    assert bad == {}


# --- set v1.6: side branches may start where a correct plan needs them ------


def _rewire(plan, step, depends_on, inputs, **update):
    """A copy of one plan step that reads other upstream outputs."""
    ref = type(next(iter(step.inputs.values())))
    refs = {source: ref(step_id=source, output=output) for source, output in inputs.items()}
    return step.model_copy(update={"depends_on": depends_on, "inputs": refs, **update})


def _checks(plan, case):
    return (
        evaluate_plan(case, plan),
        evaluate_operation_rules(plan).passed,
        compile_plan(plan),
    )


def test_a_score_filter_before_tractability_passes_the_sheet():
    # Filter by score, fetch tractability for the survivors, then filter by
    # pocket. The scorer used to match only the first filter_targets step, and
    # the sheet pinned discover_targets -> retrieve_tractability: two edges failed.
    case = _cases()["pdac_score_tractability_filter"]
    plan, _ = assemble_plan(case.question, expected_slots(case))
    by_operation = {s.operation: s for s in plan.plan_steps}
    found, tract, last = (by_operation[name] for name in
                          ("discover_targets", "retrieve_tractability", "filter_targets"))
    score = _rewire(plan, last, [found.step_id], {found.step_id: found.outputs[0]},
                    step_id="filter_score", outputs=["score_kept"],
                    filters={"overall_association_score": {"gt": 0.7}})
    tract = _rewire(plan, tract, ["filter_score"], {"filter_score": "score_kept"})
    pocket = _rewire(plan, last, ["filter_score", tract.step_id],
                     {"filter_score": "score_kept", tract.step_id: tract.outputs[0]},
                     step_id="filter_pocket", filters={"small_molecule_pocket": {"eq": True}})
    head = [s for s in plan.plan_steps if s.operation in {"resolve_disease", "discover_targets"}]
    alternative = plan.model_copy(update={"plan_steps": head + [score, tract, pocket]})
    rubric, rules_pass, compiled = _checks(alternative, case)
    assert rubric.passed and rubric.missing_dependencies == []
    assert rules_pass and compiled

    # Without a tractability step the plan still fails.
    no_tractability = plan.model_copy(update={"plan_steps": head + [
        score.model_copy(update={"filters": last.filters})]})
    result = evaluate_plan(case, no_tractability)
    assert not result.passed
    assert result.missing_capabilities == ["retrieve_tractability"]


def test_first_in_class_may_fetch_tractability_for_candidates_only():
    case = _cases()["pdac_first_in_class_opportunity"]
    plan, _ = assemble_plan(case.question, expected_slots(case))
    by_operation = {s.operation: s for s in plan.plan_steps}
    candidates = by_operation["filter_first_in_class_candidates"]
    tract = by_operation["retrieve_tractability"]
    moved = _rewire(plan, tract, [candidates.step_id],
                    {candidates.step_id: candidates.outputs[0]})
    alternative = plan.model_copy(update={"plan_steps": [
        moved if s.step_id == tract.step_id else s for s in plan.plan_steps]})
    rubric, rules_pass, compiled = _checks(alternative, case)
    assert rubric.passed and rules_pass and compiled


# ------------------------------------------------- question <-> table grounding


@pytest.mark.parametrize("case_id", sorted(
    case_id for case_id, case in _cases().items() if case.expected_slots
))
def test_labels_raise_no_grounding_problems(case_id):
    from slot_planner import question_grounding_problems

    case = _cases()[case_id]
    assert question_grounding_problems(case.question, expected_slots(case)) == []


def _grounding(case_id, **changes):
    from slot_planner import question_grounding_problems

    case = _cases()[case_id]
    labels = json.loads(json.dumps(case.expected_slots))
    labels.update(changes)
    return question_grounding_problems(case.question, QuerySlots.model_validate(labels))


def test_a_threshold_the_question_does_not_write_is_flagged():
    problems = _grounding("pdac_score_tractability_filter", filters=[
        {"name": "overall_association_score", "on_type": "target", "value": {"gt": 0.5}},
        {"name": "small_molecule_pocket", "on_type": "target", "value": True},
    ])
    assert any("gt 0.5 is not a threshold the question writes" in p for p in problems)
    assert any("states a threshold (gt 0.7)" in p for p in problems)


@pytest.mark.parametrize(
    "question, expected",
    [
        ("找出跟大腸直腸癌關聯分數高於 0.6，而且有小分子結合口袋的標的。", {("gt", 0.6)}),
        ("遺傳證據分數至少 0.5 的標的", {("gte", 0.5)}),
        ("關聯分數不低於0.4", {("gte", 0.4)}),
        ("關聯分數 0.3 以上", {("gte", 0.3)}),
        ("targets with an overall score above 0.6", {("gt", 0.6)}),
        ("a score of 0.3 or more", {("gte", 0.3)}),
        ("關聯分數 > 0.7 以上", {("gt", 0.7)}),  # the symbol decides
        # Counts, phases and names are not score thresholds.
        ("哪些胰臟癌相關標的已有 Phase 2 以上的臨床藥物？", set()),
        ("至少 3 個藥物", set()),
        ("CLDN18.2 與 PDAC", set()),
        ("Moreover 0.5", set()),
    ],
)
def test_thresholds_written_in_words_are_read(question, expected):
    from slot_planner import stated_thresholds

    assert stated_thresholds(question) == expected


def test_a_threshold_written_in_words_is_accepted():
    from slot_planner import question_grounding_problems

    question = "找出跟大腸直腸癌關聯分數高於 0.6，而且有小分子結合口袋的標的。"
    slots = QuerySlots.model_validate({
        "entities": [{"mention": "大腸直腸癌", "type": "disease"}],
        "paths": [{"start": "大腸直腸癌", "types": ["disease", "target"]}],
        "filters": [
            {"name": "overall_association_score", "on_type": "target", "value": {"gt": 0.6}},
            {"name": "small_molecule_pocket", "on_type": "target", "value": True},
        ],
    })
    assert question_grounding_problems(question, slots) == []
    slots.filters.pop(0)
    assert any("states a threshold (gt 0.6)" in p
               for p in question_grounding_problems(question, slots))


OSIMERTINIB_QUESTION = "FDA 已核可治療非小細胞肺癌的 osimertinib，它的標的還和哪些其他腫瘤類型有關？"


def _osimertinib(entities, combine=()):
    return QuerySlots.model_validate({
        "entities": entities,
        "paths": [{"start": "osimertinib", "types": ["drug", "target", "disease"]}],
        "combine": list(combine),
        "filters": [
            {"name": "exclude_index_disease", "on_type": "disease", "value": True},
            {"name": "cancer_only", "on_type": "disease", "value": True},
        ],
    })


NSCLC = {"mention": "非小細胞肺癌", "type": "disease"}
OSIMERTINIB = {"mention": "osimertinib", "type": "drug"}


def test_a_path_no_join_can_keep_is_reshaped_from_a_named_entity():
    # drug -> target -> disease has no join_path; asking for one and then
    # rejecting it sent the table back and forth until the attempts ran out.
    advice = ("make one path that starts at '非小細胞肺癌' and walks disease -> drug -> "
              "target -> disease, list 'osimertinib' in its via, and add combine "
              "join_path for it")
    unjoined = validate_slots(OSIMERTINIB_QUESTION, _osimertinib([NSCLC, OSIMERTINIB]))
    assert any(advice in p for p in unjoined)
    assert not any("add combine join_path for it so each row" in p for p in unjoined)
    joined = validate_slots(OSIMERTINIB_QUESTION, _osimertinib(
        [NSCLC, OSIMERTINIB], combine=[{"kind": "join_path", "paths": [0]}]))
    assert any("no operation joins drug -> target -> disease" in p and advice in p for p in joined)


def test_several_drugs_are_told_to_share_one_path():
    # Advice per path split the drugs into one path each, and the plan then
    # followed only one of them.
    question = "已核准用於治療非小細胞肺癌的 osimertinib 和 gefitinib，它們的標的還牽涉哪些其他癌別？"
    slots = QuerySlots.model_validate({
        "entities": [NSCLC, OSIMERTINIB, {"mention": "gefitinib", "type": "drug"}],
        "paths": [{"start": "osimertinib", "types": ["drug", "target", "disease"]},
                  {"start": "gefitinib", "types": ["drug", "target", "disease"]}],
        "combine": [{"kind": "join_path", "paths": [0]}, {"kind": "join_path", "paths": [1]}],
    })
    advice = "list all of ['osimertinib', 'gefitinib'] in its via"
    joined = [p for p in validate_slots(question, slots) if "no operation joins" in p]
    assert len(joined) == 1 and advice in joined[0]
    slots.combine = []
    unjoined = [p for p in validate_slots(question, slots) if "join_path cannot join" in p]
    assert len(unjoined) == 1 and unjoined[0].startswith("combine: paths [0, 1] walk")
    assert advice in unjoined[0]


def test_a_path_no_join_can_keep_stands_when_nothing_can_start_it():
    slots = _osimertinib([OSIMERTINIB])
    assert not any(p.startswith("combine:") for p in validate_slots(OSIMERTINIB_QUESTION, slots))
    joined = _osimertinib([OSIMERTINIB], combine=[{"kind": "join_path", "paths": [0]}])
    assert any("remove this join_path" in p for p in validate_slots(OSIMERTINIB_QUESTION, joined))


def test_approved_for_index_disease_must_follow_the_question():
    # Stated (「已核准用於」) but left out: the erlotinib/olaparib misreading.
    problems = _grounding("pdac_drugs_other_cancers", filters=[
        {"name": "cancer_only", "on_type": "disease", "value": True},
        {"name": "exclude_index_disease", "on_type": "disease", "value": True},
    ])
    assert any("says 已核准用於" in p for p in problems)
    # Not stated, but added: the repurposing question.
    problems = _grounding("pdac_drug_repurposing", filters=[
        {"name": "approved_for_index_disease", "on_type": "drug", "value": True},
    ])
    assert any("does not state approved_for_index_disease" in p for p in problems)


def test_named_evidence_types_must_be_the_filter():
    # The CLDN18.2 misreading: compare all types instead of the three named.
    problems = _grounding("cldn182_pdac_evidence_types", filters=[])
    assert any("names the evidence types" in p for p in problems)
    problems = _grounding("cldn182_pdac_evidence_types", filters=[
        {"name": "evidence_type", "on_type": "association",
         "value": ["somatic_mutation", "rna_expression", "literature", "clinical"]},
    ])
    assert any("['clinical'] are not named" in p for p in problems)


def test_unasked_rankings_and_facts_are_flagged():
    problems = _grounding(
        "pdac_drug_repurposing",
        ranking=[{"on_type": "drug", "metric": "overall_association_score"}],
        evidence=[{"attribute": "mechanism_of_action", "of_type": "drug"}],
    )
    assert any("does not ask to order" in p for p in problems)
    assert any("does not ask for mechanism_of_action" in p for p in problems)
    # Asked for: KRAS variant drugs and their mechanisms.
    assert _grounding("kras_variant_drugs") == []


def test_a_compare_question_needs_a_side_by_side_analysis():
    # Live reading (slot_v16_grounded_r3): compare_evidence_types breaks one
    # association down by type; it does not set KRAS and CLDN18.2 side by side.
    problems = _grounding("compare_kras_cldn182_pdac", analyses=[{"name": "compare_evidence_types"}])
    assert any("asks to compare" in p for p in problems)


def test_a_multi_hop_answer_keeps_its_links():
    # Live reading (slot_v16_grounded_r1): the erlotinib/olaparib path without
    # join_path loses which target each other cancer came through.
    problems = _grounding("pdac_drugs_other_cancers", combine=[])
    assert any("add combine join_path" in p for p in problems)
    # An analysis on the rows needs no join (phase 2 question).
    assert _grounding("pdac_phase2_not_approved") == []


def test_a_plan_the_operation_rules_refuse_gets_a_fix_up():
    # Live reading (slot_v16_grounded2_r3): the fix-up wrote CLDN18.2 as
    # mention "CLDN18" with variant "18.2". The table checks accept both
    # pieces, but the plan's combined mention is not in the question, and the
    # operation rules refused the plan after the last attempt.
    case = _cases()["cldn182_pdac_evidence_types"]
    labels = json.loads(json.dumps(case.expected_slots))
    split = json.loads(json.dumps(labels))
    split["entities"][0] = {"mention": "CLDN18", "type": "target", "variants": ["CLDN18.2"]}
    split["paths"][0]["start"] = "CLDN18"
    agent = _FakeAgent([json.dumps(split, ensure_ascii=False), json.dumps(labels, ensure_ascii=False)])
    report = SlotPlanner(agent=agent, model_label="fake").run_with_report(
        case.question, acceptance_case=case
    )
    assert any(e.startswith("plan:") and "CLDN18" in e for e in report.attempts[0].errors)
    assert len(report.attempts) == 2
    assert report.operation_rules.passed
    assert report.status == "passed", report.errors


# ------------------------------------- every operation has a place in the table

from slot_planner import validate_slots

TRIAL_OPERATIONS = {
    "retrieve_clinical_trials", "retrieve_interventions",
    "retrieve_trial_status_and_stop_reasons", "classify_termination_reasons",
    "aggregate_failed_programs",
}


def test_every_operation_has_a_label():
    unlabeled = sorted(op for op, entry in OPERATION_TABLE.items() if entry.path_role is None)
    assert unlabeled == []


def test_a_clinical_trial_path_needs_the_question_to_ask_about_trials():
    slots = QuerySlots.model_validate({
        "entities": [{"mention": "胃癌", "type": "disease"}],
        "paths": [{"start": "胃癌", "types": ["disease", "clinical_trial"]}],
    })
    problems = validate_slots("胃癌有哪些相關標的？", slots)
    assert any("clinical trials (臨床)" in p for p in problems)
    assert not any("clinical trials" in p for p in validate_slots("胃癌有哪些臨床試驗？", slots))


def test_stopped_trials_are_built_from_general_tools():
    case = _cases()["pdac_withdrawn_terminated_drugs"]
    slots = QuerySlots.model_validate({
        "entities": [{"mention": "胰臟癌", "type": "disease"}],
        "paths": [{"start": "胰臟癌", "types": ["disease", "clinical_trial"]}],
        "evidence": [{"attribute": "status_and_stop_reason", "of_type": "clinical_trial"}],
        "classify": [{"on_type": "clinical_trial", "rule": "termination_reason"}],
        "count": [{"on_type": "clinical_trial", "by": "drug_program"}],
    })
    plan, _ = assemble_plan(case.question, slots)

    operations = [step.operation for step in plan.plan_steps]
    assert operations == [
        "resolve_disease", "retrieve_clinical_trials",
        "retrieve_trial_status_and_stop_reasons", "classify_termination_reasons",
        "aggregate_failed_programs",
    ]
    assert evaluate_operation_rules(plan).passed and compile_plan(plan)


from slot_planner import missing_classify_problems

STOPPED_QUESTION = "作用在胰臟癌相關標的的藥物，有沒有因安全性或療效問題被撤回或終止開發的紀錄？"


def _stopped_table(**extra):
    return QuerySlots.model_validate({
        "entities": [{"mention": "胰臟癌", "type": "disease"}],
        "paths": [{"start": "胰臟癌", "types": ["disease", "target", "drug"]}],
        "combine": [{"kind": "join_path", "paths": [0]}],
        "evidence": [
            {"attribute": "trial_terminations", "of_type": "target"},
            {"attribute": "safety_risk", "of_type": "target"},
        ],
        **extra,
    })


def test_a_classification_the_question_asks_for_must_be_in_the_plan():
    slots = _stopped_table()
    plan, _ = assemble_plan(STOPPED_QUESTION, slots)
    problems = missing_classify_problems(STOPPED_QUESTION, slots, plan)
    assert len(problems) == 1 and '"rule": "termination_reason"' in problems[0]


def test_records_an_evidence_attribute_fetched_can_be_classified():
    slots = _stopped_table(classify=[{"on_type": "clinical_trial", "rule": "termination_reason"}])
    assert validate_slots(STOPPED_QUESTION, slots) == []
    plan, _ = assemble_plan(STOPPED_QUESTION, slots)
    by_id = {step.step_id: step for step in plan.plan_steps}
    classify = next(s for s in plan.plan_steps if s.operation == "classify_termination_reasons")
    assert [by_id[d].operation for d in classify.depends_on] == ["retrieve_trial_terminations"]
    assert missing_classify_problems(STOPPED_QUESTION, slots, plan) == []
    assert evaluate_operation_rules(plan).passed and compile_plan(plan)


def test_classified_records_can_be_counted():
    slots = _stopped_table(
        classify=[{"on_type": "clinical_trial", "rule": "termination_reason"}],
        count=[{"on_type": "clinical_trial", "by": "drug_program"}],
    )
    assert validate_slots(STOPPED_QUESTION, slots) == []
    plan, _ = assemble_plan(STOPPED_QUESTION, slots)
    assert plan.plan_steps[-1].operation == "aggregate_failed_programs"
    assert compile_plan(plan)


def test_records_nothing_fetched_cannot_be_classified():
    slots = QuerySlots.model_validate({
        "entities": [{"mention": "胰臟癌", "type": "disease"}],
        "paths": [{"start": "胰臟癌", "types": ["disease", "target"]}],
        "classify": [{"on_type": "clinical_trial", "rule": "termination_reason"}],
    })
    problem = next(
        p for p in validate_slots(STOPPED_QUESTION, slots) if "no path reaches 'clinical_trial'" in p
    )
    # The message names the evidence that would fetch the records, among
    # those the question asks for.
    assert '{"attribute": "trial_terminations", "of_type": "target"}' in problem
    assert "status_and_stop_reason" not in problem  # no clinical_trial rows to put it on


def test_the_same_step_is_fetched_once():
    # safety_risk brings the stopped trials along; the table also asks for them.
    plan, _ = assemble_plan(STOPPED_QUESTION, _stopped_table())
    operations = [step.operation for step in plan.plan_steps]
    assert operations.count("retrieve_trial_terminations") == 1


def test_an_analysis_that_classifies_already_answers_the_classification():
    question = "統計 kinase 家族在胰臟癌相關標的中被藥物覆蓋的比例，並與其在肺癌中的覆蓋率比較。"
    slots = QuerySlots.model_validate({
        "entities": [{"mention": "胰臟癌", "type": "disease"}, {"mention": "肺癌", "type": "disease"}],
        "paths": [
            {"start": "胰臟癌", "types": ["disease", "target"]},
            {"start": "肺癌", "types": ["disease", "target"]},
        ],
        "analyses": [{"name": "compare_kinase_drug_coverage"}],
    })
    plan, _ = assemble_plan(question, slots)
    assert "classify_kinase_targets" in [step.operation for step in plan.plan_steps]
    assert missing_classify_problems(question, slots, plan) == []


def test_asking_what_a_mechanism_is_does_not_ask_for_categories():
    question = "有哪些藥物作用在 KRAS 上？各自的作用機制是什麼？"
    slots = QuerySlots.model_validate({
        "entities": [{"mention": "KRAS", "type": "target"}],
        "paths": [{"start": "KRAS", "types": ["target", "drug"]}],
        "evidence": [{"attribute": "mechanism_of_action", "of_type": "drug"}],
    })
    plan, _ = assemble_plan(question, slots)
    assert missing_classify_problems(question, slots, plan) == []


from slot_planner import stated_trial_statuses


def test_the_trial_statuses_follow_the_words_the_question_writes():
    assert stated_trial_statuses(STOPPED_QUESTION) == ["TERMINATED", "WITHDRAWN"]
    assert stated_trial_statuses("哪些試驗被暫停？") == ["SUSPENDED"]
    assert stated_trial_statuses("Which trials were withdrawn?") == ["WITHDRAWN"]
    # A general stop word names every stop status; no stop word names none.
    assert stated_trial_statuses("有哪些試驗停止了？") == ["SUSPENDED", "TERMINATED", "WITHDRAWN"]
    assert stated_trial_statuses("抑制 SHP2 有什麼已知的安全風險？") == []


def test_stop_records_are_fetched_for_the_statuses_the_question_names():
    slots = _stopped_table(classify=[{"on_type": "clinical_trial", "rule": "termination_reason"}])
    plan, _ = assemble_plan(STOPPED_QUESTION, slots)
    stops = [s for s in plan.plan_steps if s.operation == "retrieve_trial_terminations"]
    assert [s.filters for s in stops] == [{"trial_status": {"in": ["TERMINATED", "WITHDRAWN"]}}]
    assert evaluate_operation_rules(plan).passed and compile_plan(plan)


def test_the_same_rule_sets_the_statuses_of_every_stop_record_step():
    question = "胰臟癌有哪些臨床試驗被撤回？原因是什麼？"
    slots = QuerySlots.model_validate({
        "entities": [{"mention": "胰臟癌", "type": "disease"}],
        "paths": [{"start": "胰臟癌", "types": ["disease", "clinical_trial"]}],
        "evidence": [{"attribute": "status_and_stop_reason", "of_type": "clinical_trial"}],
    })
    plan, _ = assemble_plan(question, slots)
    filters = {s.operation: s.filters for s in plan.plan_steps}
    assert filters["retrieve_trial_status_and_stop_reasons"] == {"trial_status": {"in": ["WITHDRAWN"]}}
    # The trials themselves are not stop records and keep every status.
    assert "trial_status" not in filters["retrieve_clinical_trials"]
    assert evaluate_operation_rules(plan).passed and compile_plan(plan)


def test_a_question_that_names_no_stop_keeps_the_default_statuses():
    question = "抑制 SHP2 或 FAK 這類標的，有什麼已知的安全風險？"
    slots = QuerySlots.model_validate({
        "entities": [{"mention": "SHP2", "type": "target"}, {"mention": "FAK", "type": "target"}],
        "evidence": [{"attribute": "safety_risk", "of_type": "target"}],
    })
    plan, _ = assemble_plan(question, slots)
    assert all("trial_status" not in s.filters for s in plan.plan_steps)


def test_the_clinical_stage_of_a_diseases_own_drugs_builds_and_compiles():
    question = "胰臟癌臨床開發中的藥物,哪一種機制類別佔多數?"
    slots = QuerySlots.model_validate({
        "entities": [{"mention": "胰臟癌", "type": "disease"}],
        "paths": [{"start": "胰臟癌", "types": ["disease", "drug"]}],
        "evidence": [
            {"attribute": "clinical_stage", "of_type": "drug"},
            {"attribute": "mechanism_and_modality", "of_type": "drug"},
        ],
        "classify": [{"on_type": "drug", "rule": "mechanism_category"}],
        "count": [{"on_type": "drug", "by": "mechanism_categories"}],
    })
    plan, _ = assemble_plan(question, slots)
    by_id = {step.step_id: step for step in plan.plan_steps}
    stage = next(s for s in plan.plan_steps if s.operation == "retrieve_clinical_stage")
    assert [by_id[d].operation for d in stage.depends_on] == ["retrieve_disease_drugs"]
    assert evaluate_operation_rules(plan).passed and compile_plan(plan)


def test_a_ranking_is_never_told_to_join_a_path_no_join_exists_for():
    question = "胰臟癌臨床開發中的藥物,哪一種機制類別佔多數?"
    slots = QuerySlots.model_validate({
        "entities": [{"mention": "胰臟癌", "type": "disease"}],
        "paths": [{"start": "胰臟癌", "types": ["disease", "clinical_trial", "drug"]}],
        "classify": [{"on_type": "drug", "rule": "mechanism_category"}],
        "count": [{"on_type": "drug", "by": "mechanism_categories"}],
        "ranking": [{"on_type": "drug", "metric": "drug_count", "direction": "descending"}],
    })
    problems = [p for p in validate_slots(question, slots) if p.startswith("ranking:")]
    assert problems == [
        "ranking: drug rows do not carry drug_count, and no join_path brings it to them; "
        "remove this ranking"
    ]


def test_mechanisms_of_a_diseases_own_drugs_build_and_compile():
    # The disease -> drug hop lists the disease's drugs; per-drug steps take them
    # like any other drug list (four of six runs had no plan before).
    question = "胰臟癌臨床開發中的藥物,哪一種機制類別佔多數?標靶小分子、免疫療法(CAR-T / ADC)還是化療組合?"
    slots = QuerySlots.model_validate({
        "entities": [{"mention": "胰臟癌", "type": "disease"}],
        "paths": [{"start": "胰臟癌", "types": ["disease", "drug"]}],
        "evidence": [{"attribute": "mechanism_and_modality", "of_type": "drug"}],
        "classify": [{"on_type": "drug", "rule": "mechanism_category"}],
        "count": [{"on_type": "drug", "by": "mechanism_categories"}],
    })
    assert validate_slots(question, slots) == []
    plan, _ = assemble_plan(question, slots)
    by_id = {step.step_id: step for step in plan.plan_steps}
    mechanisms = next(s for s in plan.plan_steps if s.operation == "retrieve_mechanisms_and_modalities")
    assert [by_id[d].operation for d in mechanisms.depends_on] == ["retrieve_disease_drugs"]
    assert evaluate_operation_rules(plan).passed and compile_plan(plan)
    # 臨床開發中: the disease's drugs are those in trials still under way.
    drugs = next(s for s in plan.plan_steps if s.operation == "retrieve_disease_drugs")
    assert drugs.filters["trial_status"] == {"in": ACTIVE_TRIAL_STATUSES}


@pytest.mark.parametrize(
    "question, active",
    [
        ("胰臟癌臨床開發中的藥物有哪些?", True),
        ("哪些試驗仍在進行中?", True),
        ("Which drugs are in development for pancreatic cancer?", True),
        ("Which ongoing trials test KRAS inhibitors?", True),
        ("哪些胰臟癌相關標的已有 Phase 2 以上的臨床藥物?", False),
        ("胰臟癌有沒有 genetic evidence 支持、但還沒有藥物進入臨床的標的?", False),
    ],
)
def test_drugs_in_development_means_trials_still_under_way(question, active):
    assert states_active_trials(question) is active


def test_trials_under_way_go_on_the_trial_step_and_not_elsewhere():
    slots = QuerySlots.model_validate({
        "entities": [{"mention": "胰臟癌", "type": "disease"}],
        "paths": [{"start": "胰臟癌", "types": ["disease", "clinical_trial", "drug"]}],
        "evidence": [{"attribute": "mechanism_and_modality", "of_type": "drug"}],
    })
    ongoing, _ = assemble_plan("胰臟癌臨床開發中的藥物有哪些機制?", slots)
    any_time, _ = assemble_plan("胰臟癌臨床試驗中的藥物有哪些機制?", slots)
    trials = lambda plan: next(s for s in plan.plan_steps if s.operation == "retrieve_clinical_trials")
    assert trials(ongoing).filters["trial_status"] == {"in": ACTIVE_TRIAL_STATUSES}
    assert "trial_status" not in (trials(any_time).filters or {})
    for plan in (ongoing, any_time):
        assert all(
            "trial_status" not in (s.filters or {})
            for s in plan.plan_steps
            if s.operation not in ("retrieve_clinical_trials", "retrieve_disease_drugs")
        )
        assert compile_plan(plan)


def test_a_mechanism_distribution_builds_and_compiles():
    case = _cases()["pdac_clinical_mechanism_distribution"]
    slots = QuerySlots.model_validate({
        "entities": [{"mention": "胰臟癌", "type": "disease"}],
        "paths": [{"start": "胰臟癌", "types": ["disease", "clinical_trial", "drug"]}],
        "evidence": [{"attribute": "mechanism_and_modality", "of_type": "drug"}],
        "classify": [{"on_type": "drug", "rule": "mechanism_category"}],
        "count": [{"on_type": "drug", "by": "mechanism_categories"}],
        "ranking": [{"on_type": "mechanism", "metric": "category_count", "direction": "descending"}],
    })
    plan, _ = assemble_plan(case.question, slots)

    operations = [step.operation for step in plan.plan_steps]
    assert operations == [
        "resolve_disease", "retrieve_clinical_trials", "retrieve_interventions",
        "retrieve_mechanisms_and_modalities", "classify_mechanism_categories",
        "aggregate_category_distribution", "rank_mechanism_categories",
    ]
    count = next(s for s in plan.plan_steps if s.operation == "aggregate_category_distribution")
    assert count.aggregation["category_distribution"]["metrics"] == ["mechanism_categories"]
    # Refused on 2026-11-27: trial interventions carried drug names only. Since
    # 2026-12-02 retrieve_interventions resolves them to drug IDs
    # (intervention_evidence), which the mechanism step accepts.
    mechanisms = next(
        s for s in plan.plan_steps if s.operation == "retrieve_mechanisms_and_modalities"
    )
    interventions = next(s for s in plan.plan_steps if s.operation == "retrieve_interventions")
    assert interventions.step_id in mechanisms.depends_on
    assert compile_plan(plan)


def test_labelled_questions_never_walk_through_clinical_trials():
    for case_id, case in _cases().items():
        if case.expected_slots is None:
            continue
        plan, _ = assemble_plan(case.question, expected_slots(case))
        used = {step.operation for step in plan.plan_steps} & TRIAL_OPERATIONS
        assert used == set(), case_id



# ------------------------------------------------------------ names first

def test_names_first_looks_up_before_the_table_and_uses_what_it_found():
    case = _cases()["kras_pdac_datasource_contribution"]
    names = {"names": [
        {"mention": "KRAS", "type": "target", "english_names": ["KRAS"]},
        {"mention": "PDAC", "type": "disease",
         "english_names": ["pancreatic cancer", "pancreatic ductal adenocarcinoma"]},
        {"mention": "BRCA1", "type": "target", "english_names": ["BRCA1"]},  # not in the question
    ]}
    name_agent = _FakeAgent([json.dumps(names)])
    agent = _FakeAgent([json.dumps(case.expected_slots, ensure_ascii=False)])
    search = _FakeSearch()
    report = SlotPlanner(
        agent=agent, model_label="fake", entity_search=search,
        names_first=True, name_agent=name_agent,
    ).run_with_report(case.question, acceptance_case=case)

    assert report.status == "passed", report.errors
    step = report.names_first
    assert step.dropped == ["BRCA1: not in the question"]
    by_mention = {lookup.mention: lookup for lookup in step.lookups}
    # The model's other names are tried until one verifies.
    assert by_mention["PDAC"].tried == ["pancreatic cancer", "PDAC", "pancreatic ductal adenocarcinoma"]
    assert by_mention["PDAC"].entity_id == PDAC_ID
    sent = agent.requests[0]["messages"][0]["content"]
    assert sent.startswith(case.question)
    assert f"verified as pancreatic ductal adenocarcinoma ({PDAC_ID})" in sent
    assert "BRCA1" not in sent
    # The table's entities take the verified lookups; nothing is searched twice.
    assert len(search.calls) == len(set(search.calls))
    ids = {e.mention: e.entity_id for e in report.final_plan.entities}
    assert ids == {"KRAS": KRAS_ID, "PDAC": PDAC_ID}


def test_names_first_is_on_by_default_and_a_bad_reply_skips_it(monkeypatch):
    monkeypatch.delenv("SLOT_NAMES_FIRST", raising=False)
    case = _cases()["kras_pdac_datasource_contribution"]
    assert SlotPlanner(agent=_FakeAgent([]), model_label="fake").names_first is True
    monkeypatch.setenv("SLOT_NAMES_FIRST", "off")
    assert SlotPlanner(agent=_FakeAgent([]), model_label="fake").names_first is False

    # An injected agent with no name agent skips the step: no extra calls.
    monkeypatch.delenv("SLOT_NAMES_FIRST", raising=False)
    plain = _FakeAgent([json.dumps(case.expected_slots, ensure_ascii=False)])
    plain_report = SlotPlanner(
        agent=plain, model_label="fake", entity_search=_FakeSearch(),
    ).run_with_report(case.question, acceptance_case=case)
    assert plain_report.names_first is None
    assert plain.requests[0]["messages"][0]["content"] == case.question

    name_agent = _FakeAgent(["no table here"])
    agent = _FakeAgent([json.dumps(case.expected_slots, ensure_ascii=False)])
    report = SlotPlanner(
        agent=agent, model_label="fake", entity_search=_FakeSearch(),
        names_first=True, name_agent=name_agent,
    ).run_with_report(case.question, acceptance_case=case)

    assert report.status == "passed", report.errors
    assert report.names_first.errors and report.names_first.note == ""
    assert agent.requests[0]["messages"][0]["content"] == case.question


def test_names_first_merges_two_names_of_one_entity():
    question = "有哪些現有藥物可能對胰臟癌有效？依據是它們的標的與 PDAC 的關聯。"
    names = {"names": [{
        "mention": "胰臟癌", "type": "disease", "aliases": ["PDAC", "PC"],  # PC is not written
        "english_names": ["pancreatic cancer", "pancreatic ductal adenocarcinoma"],
    }]}
    table = {"entities": [{"mention": "胰臟癌", "type": "disease", "aliases": ["PDAC"]}],
             "paths": [{"start": "胰臟癌", "types": ["disease", "target", "drug"]}],
             "combine": [{"kind": "join_path", "paths": [0]}]}
    agent = _FakeAgent([json.dumps(table, ensure_ascii=False)])
    report = SlotPlanner(
        agent=agent, model_label="fake", entity_search=_FakeSearch(),
        names_first=True, name_agent=_FakeAgent([json.dumps(names, ensure_ascii=False)]),
    ).run_with_report(question)

    step = report.names_first
    assert step.names[0].aliases == ["PDAC"]
    # One lookup for the entity, which covers both of its names.
    assert len(step.lookups) == 1 and step.lookups[0].entity_id == PDAC_ID
    assert step.lookups[0].tried == ["pancreatic cancer", "pancreatic ductal adenocarcinoma"]
    assert "胰臟癌 (disease; also written PDAC)" in step.note
    assert {e.entity_id for e in report.final_plan.entities} == {PDAC_ID}


def test_a_name_written_only_inside_a_group_name_is_not_looked_up():
    from slot_planner import only_in_group_name

    question = "抑制 SHP2 或 FAK 這類 KRAS pathway 上游／旁路標的，有什麼已知的安全風險？"
    assert only_in_group_name(question, "KRAS")
    assert not only_in_group_name(question, "SHP2")
    assert only_in_group_name("統計 kinase 家族的覆蓋率", "kinase")
    assert not only_in_group_name("KRAS 與 KRAS pathway 的關聯", "KRAS")
    assert not only_in_group_name("抑制 JAK1 或 TYK2 這類發炎訊號路徑上的標的", "TYK2")


def test_names_first_asks_once_more_when_a_name_is_shared_and_never_shows_the_hits():
    question = "列出與胰臟癌關聯分數 > 0.7 的標的。"
    shared = [{"id": "MONDO_0009831", "name": "pancreatic cancer"},
              {"id": "EFO_0002618", "name": "pancreatic cancer"}]
    hits = {**OT_HITS, ("pancreatic cancer", "disease"): shared}
    first = {"names": [{"mention": "胰臟癌", "type": "disease", "english_names": ["pancreatic cancer"]}]}
    second = {"names": [{"mention": "胰臟癌", "type": "disease",
                         "english_names": ["pancreatic cancer", "pancreatic ductal adenocarcinoma"]}]}
    name_agent = _FakeAgent([json.dumps(first, ensure_ascii=False), json.dumps(second, ensure_ascii=False)])
    planner = SlotPlanner(
        agent=_FakeAgent([]), model_label="fake", entity_search=_FakeSearch(hits),
        names_first=True, name_agent=name_agent,
    )
    step = planner._names_first(question, timeout=5)

    assert step.retried == ["胰臟癌"]
    retry = name_agent.requests[1]["messages"][-1]["content"]
    assert "several diseases share the name" in retry
    assert "MONDO_0009831" not in retry and "EFO_0002618" not in retry
    lookup = step.lookups[0]
    assert (lookup.status, lookup.entity_id) == ("verified", PDAC_ID)
    # The repeated name is not searched again; the new one is.
    assert lookup.tried == ["pancreatic cancer", "pancreatic ductal adenocarcinoma"]


def test_names_first_keeps_the_first_lookup_when_the_retry_finds_nothing():
    question = "列出與胰臟癌關聯分數 > 0.7 的標的。"
    first = {"names": [{"mention": "胰臟癌", "type": "disease", "english_names": ["pancreas thing"]}]}
    second = {"names": [{"mention": "胰臟癌", "type": "disease", "english_names": ["pancreas other"]}]}
    name_agent = _FakeAgent([json.dumps(first, ensure_ascii=False), json.dumps(second, ensure_ascii=False)])
    planner = SlotPlanner(
        agent=_FakeAgent([]), model_label="fake", entity_search=_FakeSearch(),
        names_first=True, name_agent=name_agent,
    )
    step = planner._names_first(question, timeout=5)

    assert step.lookups[0].status == "not_found"
    assert step.lookups[0].tried == ["pancreas thing", "pancreas other"]
    assert "not verified" in step.note


# ------------------------------------------------------- disease term choice

MALIGNANT_ID, NEOPLASM_ID = "MONDO_0009831", "MONDO_0021040"
SHARED_HITS = {
    **OT_HITS,
    ("pancreatic cancer", "disease"): [
        {"id": NEOPLASM_ID, "name": "pancreatic cancer"},
        {"id": MALIGNANT_ID, "name": "pancreatic cancer"},
    ],
}
CHOICE_RECORDS = {
    NEOPLASM_ID: {"id": NEOPLASM_ID, "name": "pancreatic neoplasm",
                  "description": "A benign or malignant neoplasm involving the pancreas.",
                  "parents": [{"name": "pancreas disorder"}],
                  "associatedTargets": {"count": 11527, "rows": [
                      {"target": {"approvedSymbol": "KRAS"}, "score": 0.83}]},
                  "direct": {"count": 7893}, "drugAndClinicalCandidates": {"count": 465}},
    MALIGNANT_ID: {"id": MALIGNANT_ID, "name": "malignant pancreatic neoplasm",
                   "description": "A malignant neoplasm involving the pancreas.",
                   "parents": [{"name": "pancreatic neoplasm"}],
                   "associatedTargets": {"count": 11252}, "direct": {"count": 484},
                   "drugAndClinicalCandidates": {"count": 461}},
    PDAC_ID: {"id": PDAC_ID, "name": "pancreatic ductal adenocarcinoma",
              "description": "An adenocarcinoma of the pancreatic ducts.",
              "parents": [], "associatedTargets": {"count": 7656}, "direct": {"count": 7651},
              "drugAndClinicalCandidates": {"count": 240}},
}


def _choice_fetch(disease_id, target_ids=None):
    return CHOICE_RECORDS.get(disease_id)


def _choice_planner(choice_reply, fetch=None, agent=None):
    # Two names, three diseases: "pancreatic cancer" is shared by two, the
    # second name verifies a narrower one.
    first = {"names": [{"mention": "胰臟癌", "type": "disease",
                        "english_names": ["pancreatic cancer", "pancreatic ductal adenocarcinoma"]}]}
    name_agent = _FakeAgent([json.dumps(first, ensure_ascii=False), choice_reply])
    hits = {**SHARED_HITS, ("pancreatic ductal adenocarcinoma", "disease"): [
        {"id": PDAC_ID, "name": "pancreatic ductal adenocarcinoma"}]}
    planner = SlotPlanner(
        agent=agent or _FakeAgent([]), model_label="fake", entity_search=_FakeSearch(hits),
        names_first=True, name_agent=name_agent, entity_profiles=False,
        shared_name_choice=True, choice_fetch=fetch or _choice_fetch,
    )
    return planner, name_agent


def test_the_diseases_a_name_can_mean_are_chosen_with_their_data():
    question = "列出與胰臟癌有關聯的標的。"
    reply = json.dumps({"choice": [{"mention": "胰臟癌", "id": MALIGNANT_ID}]}, ensure_ascii=False)
    table = {"entities": [{"mention": "胰臟癌", "type": "disease"}],
             "paths": [{"start": "胰臟癌", "types": ["disease", "target"]}]}
    agent = _FakeAgent([json.dumps(table, ensure_ascii=False)])
    planner, name_agent = _choice_planner(reply, agent=agent)
    report = planner.run_with_report(question)

    shown = name_agent.requests[1]["messages"][-1]["content"]
    assert "'pancreatic cancer', 'pancreatic ductal adenocarcinoma' name these diseases:" in shown
    assert f"pancreatic neoplasm ({NEOPLASM_ID}): A benign or malignant neoplasm" in shown
    assert "11527 associated targets (7893 with direct evidence), strongest: KRAS 0.83" in shown
    assert "461 drug records" in shown
    assert f"pancreatic ductal adenocarcinoma ({PDAC_ID})" in shown
    step = report.names_first
    lookup = step.lookups[0]
    assert (lookup.status, lookup.entity_id, lookup.tried) == ("verified", MALIGNANT_ID, ["pancreatic cancer"])
    assert step.shared_names == [
        f"胰臟癌: its names fit pancreatic cancer ({NEOPLASM_ID}), pancreatic cancer "
        f"({MALIGNANT_ID}), pancreatic ductal adenocarcinoma ({PDAC_ID}); "
        f"chose pancreatic cancer ({MALIGNANT_ID})"
    ]
    assert f"({MALIGNANT_ID})" in step.note
    assert {e.entity_id for e in report.final_plan.entities} == {MALIGNANT_ID}


def test_a_name_that_reaches_one_disease_asks_no_choice():
    names = {"names": [{"mention": "胰臟癌", "type": "disease",
                        "english_names": ["pancreatic ductal adenocarcinoma", "PDAC"]}]}
    name_agent = _FakeAgent([json.dumps(names, ensure_ascii=False)])
    hits = {**OT_HITS, ("pancreatic ductal adenocarcinoma", "disease"): [
        {"id": PDAC_ID, "name": "pancreatic ductal adenocarcinoma"}]}
    step = SlotPlanner(
        agent=_FakeAgent([]), model_label="fake", entity_search=_FakeSearch(hits),
        names_first=True, name_agent=name_agent, entity_profiles=False,
        shared_name_choice=True, choice_fetch=_choice_fetch,
    )._names_first("列出與胰臟癌有關聯的標的。", timeout=5)
    assert step.lookups[0].entity_id == PDAC_ID and step.shared_names == []
    assert len(name_agent.requests) == 1


def test_the_choice_shows_named_targets_and_drugs_on_each_disease():
    question = "olaparib 與 CLDN18 在胰臟癌的資料？"
    names = {"names": [
        {"mention": "olaparib", "type": "drug", "english_names": ["olaparib"]},
        {"mention": "CLDN18", "type": "target", "english_names": ["CLDN18"]},
        {"mention": "胰臟癌", "type": "disease", "english_names": ["pancreatic cancer"]},
    ]}
    reply = json.dumps({"choice": [{"mention": "胰臟癌", "id": NEOPLASM_ID}]})
    name_agent = _FakeAgent([json.dumps(names, ensure_ascii=False), reply])
    hits = {**SHARED_HITS, ("olaparib", "drug"): [{"id": "CHEMBL521686", "name": "OLAPARIB"}]}
    seen = []

    def fetch(disease_id, target_ids=None):
        seen.append((disease_id, target_ids))
        record = dict(CHOICE_RECORDS[disease_id])
        if disease_id == NEOPLASM_ID:
            record["named"] = {"rows": [{"target": {"id": "ENSG00000066405", "approvedSymbol": "CLDN18"},
                                         "score": 0.1, "datatypeScores": [
                                             {"id": "literature", "score": 0.1},
                                             {"id": "rna_expression", "score": 0.05},
                                             {"id": "animal_model", "score": 0}]}]}
        else:
            # Data the other term lacks, so neither holds all the other's data.
            record["named"] = {"rows": [{"target": {"id": "ENSG00000066405", "approvedSymbol": "CLDN18"},
                                         "score": 0.2, "datatypeScores": [
                                             {"id": "somatic_mutation", "score": 0.2}]}]}
        return record

    step = SlotPlanner(
        agent=_FakeAgent([]), model_label="fake", entity_search=_FakeSearch(hits),
        names_first=True, name_agent=name_agent, entity_profiles=False,
        shared_name_choice=True, choice_fetch=fetch,
        stage_fetch=lambda chembl_id: {NEOPLASM_ID: "APPROVAL"},
    )._names_first(question, timeout=5)

    shown = name_agent.requests[1]["messages"][-1]["content"]
    assert "named targets: CLDN18 0.10 (literature, rna_expression); named drugs: OLAPARIB APPROVAL" in shown
    assert "named targets: CLDN18 0.20 (somatic_mutation); named drugs: OLAPARIB no record" in shown
    assert sorted(seen) == sorted([(NEOPLASM_ID, ["ENSG00000066405"]), (MALIGNANT_ID, ["ENSG00000066405"])])
    assert step.lookups[2].entity_id == NEOPLASM_ID


def test_a_bad_choice_keeps_the_lookup_as_it_was():
    question = "列出與胰臟癌有關聯的標的。"
    for reply in (
        json.dumps({"choice": [{"mention": "胰臟癌", "id": "MONDO_0009999"}]}),  # not a candidate
        "no json",
    ):
        planner, _ = _choice_planner(reply)
        step = planner._names_first(question, timeout=5)
        # The lookup moved on to the second name, as without the choice.
        assert step.lookups[0].entity_id == PDAC_ID, reply
    assert any("none chosen" in s for s in _choice_planner(
        json.dumps({"choice": [{"mention": "胰臟癌", "id": "MONDO_0009999"}]})
    )[0]._names_first(question, timeout=5).shared_names)


def test_a_failed_choice_fetch_keeps_the_lookup_and_makes_no_call():
    def fetch(disease_id, target_ids=None):
        raise OpenTargetsError("timeout")

    planner, name_agent = _choice_planner("unused", fetch=fetch)
    step = planner._names_first("列出與胰臟癌有關聯的標的。", timeout=5)

    assert step.lookups[0].entity_id == PDAC_ID
    assert any(e.startswith("disease terms 胰臟癌: OpenTargetsError") for e in step.errors)
    assert len(name_agent.requests) == 1


def test_a_unique_name_the_question_writes_is_taken_without_a_choice():
    question = "有哪些現有藥物可能對胰臟癌有效？依據是它們的標的與 PDAC 的關聯。"
    names = {"names": [{"mention": "胰臟癌", "type": "disease", "aliases": ["PDAC"],
                        "english_names": ["pancreatic cancer", "pancreatic carcinoma"]}]}
    name_agent = _FakeAgent([json.dumps(names, ensure_ascii=False)])
    hits = {**SHARED_HITS, ("PDAC", "disease"): [
        {"id": PDAC_ID, "name": "pancreatic ductal adenocarcinoma", "synonyms": ["PDAC"]},
    ]}
    planner = SlotPlanner(
        agent=_FakeAgent([]), model_label="fake", entity_search=_FakeSearch(hits),
        names_first=True, name_agent=name_agent, entity_profiles=False,
        shared_name_choice=True, choice_fetch=_choice_fetch,
    )
    step = planner._names_first(question, timeout=5)

    lookup = step.lookups[0]
    assert (lookup.status, lookup.entity_id, lookup.tried) == ("verified", PDAC_ID, ["PDAC"])
    assert lookup.matched_on == "synonym"
    assert step.shared_names == [
        f"胰臟癌: its names fit pancreatic cancer ({NEOPLASM_ID}), pancreatic cancer "
        f"({MALIGNANT_ID}), pancreatic ductal adenocarcinoma ({PDAC_ID}); the question "
        f"writes 'PDAC', which names only pancreatic ductal adenocarcinoma ({PDAC_ID})"
    ]
    assert len(name_agent.requests) == 1  # no choice call
    # Every disease the names fit stays with the lookup and goes into the plan.
    assert lookup.same_name_ids == [NEOPLASM_ID, MALIGNANT_ID, PDAC_ID]
    slots = QuerySlots.model_validate({
        "entities": [{"mention": "胰臟癌", "type": "disease"}],
        "paths": [{"start": "胰臟癌", "types": ["disease", "target"]}],
    })
    plan, _ = assemble_plan(question, slots, [lookup])
    assert plan.entities[0].entity_id == PDAC_ID
    assert plan.entities[0].same_name_ids == [NEOPLASM_ID, MALIGNANT_ID, PDAC_ID]


def test_a_written_name_shared_by_several_diseases_still_leads_to_the_choice():
    # "pancreatic cancer" written in the question is itself shared, so it
    # pins nothing down and the model still chooses.
    question = "列出與胰臟癌（pancreatic cancer）有關聯的標的。"
    names = {"names": [{"mention": "胰臟癌", "type": "disease", "aliases": ["pancreatic cancer"],
                        "english_names": ["pancreatic cancer"]}]}
    reply = json.dumps({"choice": [{"mention": "胰臟癌", "id": MALIGNANT_ID}]}, ensure_ascii=False)
    name_agent = _FakeAgent([json.dumps(names, ensure_ascii=False), reply])
    planner = SlotPlanner(
        agent=_FakeAgent([]), model_label="fake", entity_search=_FakeSearch(SHARED_HITS),
        names_first=True, name_agent=name_agent, entity_profiles=False,
        shared_name_choice=True, choice_fetch=_choice_fetch,
    )
    step = planner._names_first(question, timeout=5)

    assert step.lookups[0].entity_id == MALIGNANT_ID
    assert len(name_agent.requests) == 2


CANCER_ID = "MONDO_0004992"


def _with_ancestors(fetch_ids_under_cancer):
    """A choice fetch whose records carry ancestor ids; the ids given are under cancer."""
    def fetch(disease_id, target_ids=None):
        record = dict(CHOICE_RECORDS[disease_id])
        record["ancestors"] = ["MONDO_0005070"] + ([CANCER_ID] if disease_id in fetch_ids_under_cancer else [])
        return record
    return fetch


EXOCRINE_ID = "MONDO_0005192"


def _broad_planner(question_names, fetch, broad_fetch, replies=()):
    name_agent = _FakeAgent([json.dumps(question_names, ensure_ascii=False), *replies])
    hits = {**SHARED_HITS, ("pancreatic cancer", "disease"): [
        *SHARED_HITS[("pancreatic cancer", "disease")],
        {"id": EXOCRINE_ID, "name": "exocrine pancreatic carcinoma"},
    ]}
    planner = SlotPlanner(
        agent=_FakeAgent([]), model_label="fake", entity_search=_FakeSearch(hits),
        names_first=True, name_agent=name_agent, entity_profiles=False,
        shared_name_choice=True, choice_fetch=fetch, broad_fetch=broad_fetch,
    )
    return planner, name_agent


def _exocrine_broad(hits, name):
    return [h for h in hits if h["id"] == EXOCRINE_ID] if name == "pancreatic cancer" else []


def test_a_narrower_disease_the_name_is_a_broad_synonym_of_becomes_a_candidate():
    # The model gave only "pancreatic cancer"; exocrine pancreatic carcinoma
    # lists it as a broad synonym, so it is a candidate too, and as the only
    # cancer term with CLDN18's expression data it is taken.
    names = {"names": [
        {"mention": "CLDN18", "type": "target", "english_names": ["CLDN18"]},
        {"mention": "胰臟癌", "type": "disease", "english_names": ["pancreatic cancer"]},
    ]}
    records = {
        **CHOICE_RECORDS,
        EXOCRINE_ID: {"id": EXOCRINE_ID, "name": "exocrine pancreatic carcinoma",
                      "description": "A carcinoma of the exocrine pancreas.", "parents": [],
                      "associatedTargets": {"count": 9000}, "direct": {"count": 900},
                      "drugAndClinicalCandidates": {"count": 253}},
    }

    def fetch(disease_id, target_ids=None, types=None):
        record = dict(records[disease_id])
        record["ancestors"] = [CANCER_ID] if disease_id != NEOPLASM_ID else ["MONDO_0005070"]
        record["named"] = _named_rows(
            ["literature", "rna_expression"] if disease_id == EXOCRINE_ID else ["literature"]
        )
        return record

    planner, name_agent = _broad_planner(names, fetch, _exocrine_broad)
    step = planner._names_first("CLDN18 與胰臟癌的關聯，主要來自表現量資料還是文獻？", timeout=5)

    assert step.lookups[1].entity_id == EXOCRINE_ID
    assert len(name_agent.requests) == 1  # no choice call
    assert step.shared_names[0].startswith(
        f"胰臟癌: its names fit pancreatic cancer ({NEOPLASM_ID}), pancreatic cancer ({MALIGNANT_ID}), "
        f"exocrine pancreatic carcinoma ({EXOCRINE_ID})"
    )


def test_a_failed_broad_synonym_fetch_keeps_the_exact_candidates():
    def broken(hits, name):
        raise OpenTargetsError("timeout")

    reply = json.dumps({"choice": [{"mention": "胰臟癌", "id": MALIGNANT_ID}]}, ensure_ascii=False)
    names = {"names": [{"mention": "胰臟癌", "type": "disease", "english_names": ["pancreatic cancer"]}]}
    planner, name_agent = _broad_planner(names, _choice_fetch, broken, replies=[reply])
    step = planner._names_first("列出與胰臟癌有關聯的標的。", timeout=5)

    assert step.lookups[0].entity_id == MALIGNANT_ID
    assert f"({EXOCRINE_ID})" not in name_agent.requests[1]["messages"][-1]["content"]
    assert any(e.startswith("broad synonyms 胰臟癌: OpenTargetsError") for e in step.errors)


def test_broad_synonym_carriers_reads_only_broad_synonyms(monkeypatch):
    import query_opentargets

    def fake_graphql(query, variables):
        assert variables == {"ids": [NEOPLASM_ID, EXOCRINE_ID, MALIGNANT_ID]}
        return {"diseases": [
            {"id": EXOCRINE_ID, "synonyms": [
                {"relation": "hasExactSynonym", "terms": ["pancreatic carcinoma"]},
                {"relation": "hasBroadSynonym", "terms": ["Pancreatic Cancer"]}]},
            {"id": MALIGNANT_ID, "synonyms": [
                {"relation": "hasExactSynonym", "terms": ["pancreatic cancer"]}]},
            {"id": NEOPLASM_ID, "synonyms": [
                {"relation": "hasRelatedSynonym", "terms": ["pancreatic cancer"]}]},
        ]}

    monkeypatch.setattr(query_opentargets, "_graphql", fake_graphql)
    hits = [{"id": NEOPLASM_ID, "name": "pancreatic neoplasm"},
            {"id": EXOCRINE_ID, "name": "exocrine pancreatic carcinoma"},
            {"id": MALIGNANT_ID, "name": "malignant pancreatic neoplasm"}]
    assert query_opentargets.broad_synonym_carriers(hits, "pancreatic cancer") == [
        {"id": EXOCRINE_ID, "name": "exocrine pancreatic carcinoma"}]
    assert query_opentargets.broad_synonym_carriers([], "pancreatic cancer") == []


def test_a_cancer_name_leaves_out_terms_outside_cancer_before_the_choice():
    # 胰臟癌 is a cancer: "pancreatic neoplasm" (benign tumours too) is not
    # offered; the model chooses between the two cancers.
    reply = json.dumps({"choice": [{"mention": "胰臟癌", "id": MALIGNANT_ID}]}, ensure_ascii=False)
    planner, name_agent = _choice_planner(reply, fetch=_with_ancestors({MALIGNANT_ID, PDAC_ID}))
    step = planner._names_first("列出與胰臟癌有關聯的標的。", timeout=5)

    shown = name_agent.requests[1]["messages"][-1]["content"]
    assert f"({NEOPLASM_ID})" not in shown
    assert f"({MALIGNANT_ID})" in shown and f"({PDAC_ID})" in shown
    assert step.lookups[0].entity_id == MALIGNANT_ID
    assert step.shared_names == [
        f"胰臟癌: its names fit pancreatic cancer ({NEOPLASM_ID}), pancreatic cancer "
        f"({MALIGNANT_ID}), pancreatic ductal adenocarcinoma ({PDAC_ID}); the question "
        f"names a cancer, so pancreatic cancer ({NEOPLASM_ID}) (not under cancer in the "
        f"ontology) was left out; chose pancreatic cancer ({MALIGNANT_ID})"
    ]


def test_the_one_cancer_term_left_is_taken_without_a_choice():
    names = {"names": [{"mention": "胰臟癌", "type": "disease", "english_names": ["pancreatic cancer"]}]}
    name_agent = _FakeAgent([json.dumps(names, ensure_ascii=False)])
    step = SlotPlanner(
        agent=_FakeAgent([]), model_label="fake", entity_search=_FakeSearch(SHARED_HITS),
        names_first=True, name_agent=name_agent, entity_profiles=False,
        shared_name_choice=True, choice_fetch=_with_ancestors({MALIGNANT_ID}),
    )._names_first("列出與胰臟癌有關聯的標的。", timeout=5)

    lookup = step.lookups[0]
    assert (lookup.status, lookup.entity_id) == ("verified", MALIGNANT_ID)
    assert step.shared_names[0].endswith(f"was left out; took pancreatic cancer ({MALIGNANT_ID})")
    assert len(name_agent.requests) == 1  # no choice call


def test_a_name_that_is_not_a_cancer_keeps_every_term():
    # 胰臟腫瘤 (pancreatic tumour) may be benign, so the wide term stays offered.
    names = {"names": [{"mention": "胰臟腫瘤", "type": "disease", "english_names": ["pancreatic cancer"]}]}
    reply = json.dumps({"choice": [{"mention": "胰臟腫瘤", "id": NEOPLASM_ID}]}, ensure_ascii=False)
    name_agent = _FakeAgent([json.dumps(names, ensure_ascii=False), reply])
    step = SlotPlanner(
        agent=_FakeAgent([]), model_label="fake", entity_search=_FakeSearch(SHARED_HITS),
        names_first=True, name_agent=name_agent, entity_profiles=False,
        shared_name_choice=True, choice_fetch=_with_ancestors({MALIGNANT_ID}),
    )._names_first("列出與胰臟腫瘤有關聯的標的。", timeout=5)

    assert f"({NEOPLASM_ID})" in name_agent.requests[1]["messages"][-1]["content"]
    assert step.lookups[0].entity_id == NEOPLASM_ID


def test_terms_are_kept_when_none_is_under_cancer():
    # The rule only narrows: with no candidate under cancer, all stay offered.
    reply = json.dumps({"choice": [{"mention": "胰臟癌", "id": NEOPLASM_ID}]}, ensure_ascii=False)
    planner, name_agent = _choice_planner(reply, fetch=_with_ancestors(set()))
    step = planner._names_first("列出與胰臟癌有關聯的標的。", timeout=5)

    shown = name_agent.requests[1]["messages"][-1]["content"]
    assert all(f"({i})" in shown for i in (NEOPLASM_ID, MALIGNANT_ID, PDAC_ID))
    assert step.lookups[0].entity_id == NEOPLASM_ID


def _named_rows(types):
    return {"rows": [{"target": {"id": "ENSG00000066405", "approvedSymbol": "CLDN18"}, "score": 0.4,
                      "datatypeScores": [{"id": t, "score": 0.1} for t in types]}]}


def test_a_term_without_the_asked_evidence_is_left_out_without_a_choice():
    # The question asks where CLDN18's association comes from; only the
    # ductal term has its expression data, so it is taken and no choice asked.
    question = "CLDN18 與胰臟癌的關聯，主要來自表現量資料還是文獻？"
    names = {"names": [
        {"mention": "CLDN18", "type": "target", "english_names": ["CLDN18"]},
        {"mention": "胰臟癌", "type": "disease",
         "english_names": ["pancreatic cancer", "pancreatic ductal adenocarcinoma"]},
    ]}
    name_agent = _FakeAgent([json.dumps(names, ensure_ascii=False)])
    hits = {**SHARED_HITS, ("pancreatic ductal adenocarcinoma", "disease"): [
        {"id": PDAC_ID, "name": "pancreatic ductal adenocarcinoma"}]}
    asked = []

    def fetch(disease_id, target_ids=None, types=None):
        asked.append(types)
        record = dict(CHOICE_RECORDS[disease_id])
        record["named"] = _named_rows(
            ["literature", "rna_expression", "clinical"] if disease_id == PDAC_ID else ["literature", "clinical"]
        )
        return record

    step = SlotPlanner(
        agent=_FakeAgent([]), model_label="fake", entity_search=_FakeSearch(hits),
        names_first=True, name_agent=name_agent, entity_profiles=False,
        shared_name_choice=True, choice_fetch=fetch,
    )._names_first(question, timeout=5)

    assert step.lookups[1].entity_id == PDAC_ID
    assert len(name_agent.requests) == 1  # no choice call
    assert asked and all(types == ["rna_expression", "literature"] for types in asked)
    assert "held less of the data the question asks about than another term" in step.shared_names[0]
    assert step.shared_names[0].endswith(f"took pancreatic ductal adenocarcinoma ({PDAC_ID})")


def test_a_term_with_few_targets_on_the_asked_type_is_left_out_before_the_choice():
    # The question asks for genetic evidence and names no target: a term whose
    # strongest targets have no genetic score is left out; the two with it are
    # both offered, and the model chooses.
    question = "胰臟癌有沒有 genetic evidence 支持、但還沒有藥物進入臨床的標的？"
    counts = {NEOPLASM_ID: 50, MALIGNANT_ID: 50, PDAC_ID: 0}

    def fetch(disease_id, target_ids=None, types=None):
        assert types == ["genetic_association"]
        return {**CHOICE_RECORDS[disease_id], "type_counts": {"genetic_association": counts[disease_id]}}

    reply = json.dumps({"choice": [{"mention": "胰臟癌", "id": MALIGNANT_ID}]}, ensure_ascii=False)
    planner, name_agent = _choice_planner(reply, fetch=fetch)
    step = planner._names_first(question, timeout=5)

    shown = name_agent.requests[1]["messages"][-1]["content"]
    assert f"({PDAC_ID})" not in shown
    assert f"({NEOPLASM_ID})" in shown and f"({MALIGNANT_ID})" in shown
    assert step.lookups[0].entity_id == MALIGNANT_ID


def test_terms_with_different_data_are_all_offered():
    # Neither term holds all the other's data, so the program rules none out.
    profiles = [[frozenset({"literature"}), 0], [frozenset({"rna_expression"}), 1]]
    assert not any(_less_data(p, [q for q in profiles if q is not p]) for p in profiles)


def test_less_data_compares_only_what_is_known():
    from slot_planner import _data_profile

    assert _data_profile(None, [], [], []) is None
    assert _less_data(None, [[1]]) is False
    assert _less_data([0], [None, [0]]) is False  # equal data is not less
    assert _less_data([0], [[3]]) is True
    assert _less_data([frozenset({"literature"})], [[frozenset({"literature", "rna_expression"})]]) is True
    # A question that asks for no particular data gives empty profiles: nothing is left out.
    assert _data_profile({"id": "X"}, [], [], []) == []
    assert _less_data([], [[]]) is False


def test_which_evidence_types_a_question_asks_about():
    from slot_planner import asked_evidence_types

    assert asked_evidence_types("與 PDAC 有強遺傳/體細胞突變證據的標的") == [
        "genetic_association", "somatic_mutation"]
    assert asked_evidence_types("主要來自體細胞突變、表現量資料還是文獻？") == [
        "somatic_mutation", "rna_expression", "literature"]
    assert asked_evidence_types("胰臟癌和非小細胞肺癌共享哪些標的？") == []


@pytest.mark.parametrize("mention, aliases, says", [
    ("胰臟癌", [], True),
    ("pancreatic cancer", [], True),
    ("肺腺癌", [], True),
    ("惡性黑色素瘤", [], True),
    ("胰臟腫瘤", [], False),
    ("胰臟腫瘤", ["pancreatic carcinoma"], True),
    ("癌前病變", [], False),
    ("precancerous lesion", [], False),
    ("第二型糖尿病", [], False),
])
def test_which_names_say_cancer(mention, aliases, says):
    from slot_planner import NameCandidate, _says_cancer

    assert _says_cancer(NameCandidate(mention=mention, type="disease", aliases=aliases)) is says


def test_shared_name_choice_is_on_by_default(monkeypatch):
    monkeypatch.delenv("SLOT_SHARED_NAME_CHOICE", raising=False)
    assert SlotPlanner(agent=_FakeAgent([]), model_label="fake").shared_name_choice is True
    monkeypatch.setenv("SLOT_SHARED_NAME_CHOICE", "off")
    assert SlotPlanner(agent=_FakeAgent([]), model_label="fake").shared_name_choice is False


# ------------------------------------------------------------ entity profiles

def test_profiles_describe_verified_entities_before_the_table():
    from entity_profiles import describe

    case = _cases()["kras_pdac_datasource_contribution"]
    names = {"names": [
        {"mention": "KRAS", "type": "target", "english_names": ["KRAS"]},
        {"mention": "PDAC", "type": "disease", "english_names": ["pancreatic ductal adenocarcinoma"]},
    ]}
    records = {
        ("target", KRAS_ID): {
            "approvedSymbol": "KRAS", "approvedName": "KRas proto-oncogene, GTPase",
            "functionDescriptions": ["Signal transducer in the Ras-MAPK pathway (PubMed:1). More text."],
            "tractability": [{"label": "Approved Drug", "modality": "SM", "value": True},
                             {"label": "GO CC high conf", "modality": "AB", "value": True}],
            "safetyLiabilities": [], "drugAndClinicalCandidates": {"count": 3},
        },
        ("disease", PDAC_ID): {
            "name": "pancreatic ductal adenocarcinoma", "description": "An adenocarcinoma.",
            "therapeuticAreas": [{"name": "cancer or benign tumor"}], "parents": [],
        },
    }
    calls = []

    def fetch(entity_type, entity_id):
        calls.append((entity_type, entity_id))
        return records[(entity_type, entity_id)]

    agent = _FakeAgent([json.dumps(case.expected_slots, ensure_ascii=False)])
    report = SlotPlanner(
        agent=agent, model_label="fake", entity_search=_FakeSearch(),
        names_first=True, name_agent=_FakeAgent([json.dumps(names)]),
        entity_profiles=True, profile_fetch=fetch,
    ).run_with_report(case.question, acceptance_case=case)

    assert report.status == "passed", report.errors
    assert sorted(calls) == [("disease", PDAC_ID), ("target", KRAS_ID)]
    kras = report.names_first.profiles["KRAS"]
    assert "Ras-MAPK pathway" in kras and "PubMed" not in kras
    assert "small molecule: Approved Drug" in kras and "GO CC" not in kras
    sent = agent.requests[0]["messages"][0]["content"]
    assert "It adds no condition" in sent and "- KRAS: KRAS (KRas" in sent
    assert describe("drug", None) == "no Open Targets record"


def test_a_failed_profile_never_stops_planning():
    case = _cases()["kras_pdac_datasource_contribution"]
    names = {"names": [{"mention": "KRAS", "type": "target", "english_names": ["KRAS"]}]}

    def fetch(entity_type, entity_id):
        raise OpenTargetsError("timeout")

    agent = _FakeAgent([json.dumps(case.expected_slots, ensure_ascii=False)])
    report = SlotPlanner(
        agent=agent, model_label="fake", entity_search=_FakeSearch(),
        names_first=True, name_agent=_FakeAgent([json.dumps(names)]),
        entity_profiles=True, profile_fetch=fetch,
    ).run_with_report(case.question, acceptance_case=case)

    assert report.status == "passed", report.errors
    assert report.names_first.profiles == {}
    assert any("profile KRAS" in error for error in report.names_first.errors)
    assert "Background on these entities" not in agent.requests[0]["messages"][0]["content"]


def test_profiles_are_on_by_default(monkeypatch):
    monkeypatch.delenv("SLOT_ENTITY_PROFILES", raising=False)
    assert SlotPlanner(agent=_FakeAgent([]), model_label="fake").entity_profiles is True
    monkeypatch.setenv("SLOT_ENTITY_PROFILES", "off")
    assert SlotPlanner(agent=_FakeAgent([]), model_label="fake").entity_profiles is False



ADVISOR_KNOWN_TARGETS = "胰臟癌(pancreatic ductal adenocarcinoma, PDAC)目前有哪些已知的治療標的?"


def test_therapeutic_targets_list_drug_targets_and_associated_targets():
    from slot_planner import question_grounding_problems

    def problems(*types):
        paths = [{"start": "胰臟癌", "types": list(t)} for t in types]
        return [p for p in question_grounding_problems(ADVISOR_KNOWN_TARGETS, _slots(paths=paths))
                if "therapeutic targets" in p]

    assert len(problems(("disease", "target"))) == 1
    assert len(problems(("disease", "drug", "target"))) == 1
    assert problems(("disease", "drug", "target"), ("disease", "target")) == []
    # "associated targets" keeps the association path alone
    assert not any("therapeutic targets" in p for p in question_grounding_problems(QUESTION, _slots()))


def test_therapeutic_target_paths_compile():
    slots = _slots(paths=[{"start": "胰臟癌", "types": ["disease", "drug", "target"]},
                          {"start": "胰臟癌", "types": ["disease", "target"]}])
    plan, _ = assemble_plan(ADVISOR_KNOWN_TARGETS, slots)
    ops = [s.operation for s in plan.plan_steps]
    assert {"retrieve_disease_drugs", "retrieve_drug_targets", "discover_targets"} <= set(ops)
    assert evaluate_operation_rules(plan).passed
    assert compile_plan(plan)
