# Project Framework and Coordination Status

Last framework confirmation: 2026-09-15

## Canonical source directory

The shared canonical source is:

```text
https://github.com/bao-kai/ncku-drug-discovery-agent1
```

The current local checkout is `D:\NCKU_Drug_Discovery`. Source code, tests,
and documentation must be updated through this repository. `outputs/` contains
generated artifacts, not a second source tree. Older copies are historical only.
## Confirmed scope

Only Agent 1 and Agent 2 are in the current project scope. Later mechanism and
decision agents are deferred.

### Agent 1: Evidence Acquisition Agent

Agent 1 is the only agent allowed to use external data-retrieval tools. It:

- supports a specified disease and target;
- supports disease-only target exploration;
- ranks automatic target discovery by the Open Targets overall association
  score and selects the top 10 targets;
- uses Open Targets, Europe PMC, ClinicalTrials.gov, and ChEMBL;
- retrieves a controlled ChEMBL summary during the initial collection;
- performs deeper ChEMBL or other evidence retrieval when Agent 2 submits a
  structured evidence request;
- validates identifiers, provenance, pagination, truncation, and schemas;
- preserves raw evidence separately from derived summaries; and
- produces the Stage 1 evidence package consumed by Agent 2.

The previous Evidence Interpreter is part of Agent 1 and is renamed the
`Evidence Synthesizer`. It is not Agent 1B and must not occupy the Agent 2 role.
The Evidence Synthesizer may be implemented as an internal sub-agent. It has no
external retrieval tools and may only interpret evidence already retrieved and
validated by Agent 1. Its model-generated interpretation must remain separate
from database facts and raw evidence.

Agent 1 internal responsibilities are:

```text
Research Planner
-> Tool Runner
-> Evidence Validator
-> Evidence Synthesizer
```

### Agent 2: Target-Drug Evidence Analysis Agent

Agent 2 has no external retrieval tools. It:

- accepts only schema-valid Agent 1 evidence packages;
- analyzes disease-target-drug evidence;
- organizes mechanisms of action, activity, potency, selectivity evidence,
  molecular properties, clinical maturity, and available ADMET evidence;
- distinguishes database facts, derived comparisons, unknowns, and model
  interpretations;
- submits a structured `EvidenceRequest` to Agent 1 when required evidence is
  missing; and
- produces a `TargetDrugLinkCard` without inventing evidence or scores.

## Confirmed top-10 definition

"Top 10" means the top 10 candidate targets in disease-only exploration,
ranked initially by the Open Targets overall association score. It does not
mean limiting every target to only 10 underlying evidence records.

## ChEMBL responsibility

ChEMBL is a data source used through Agent 1. Agent 2 never queries ChEMBL
directly.

The collection strategy is:

```text
Initial Agent 1 run: controlled ChEMBL summary
Agent 2 review: identify missing evidence
Agent 2 -> Agent 1: structured EvidenceRequest
Agent 1: focused deep retrieval
Agent 2: final TargetDrugLinkCard
```

## Shared development rules

1. Check this file and the current schemas before changing Agent 1 or Agent 2.
2. Do not modify the older `work` project copy.
3. Keep database facts and LLM interpretation in separate fields.
4. Preserve raw identifiers, source references, retrieval time, and limitations.
5. Do not reinterpret Open Targets scores as probabilities or clinical success
   rates.
6. Do not add a project-defined confidence score until the research team defines
   its calculation.
7. Prefer backward-compatible schema additions; use a new schema version for
   semantic or structural breaking changes.
8. Update this status file when an agreed framework decision changes.
9. Agent 1 outputs must preserve complete raw records and also provide a
   deterministic expert-review view so domain experts can decide the future
   database classification without reading an unstructured raw JSON dump.

## Next design work

- Define tool input/output contracts for the four Agent 1 data sources.
- Define `Stage1EvidencePackage` for specified-target and top-10 discovery modes.
- Define Agent 2 `EvidenceRequest`.
- Define `TargetDrugLinkCard`.
- Define bounded collection and Agent 1/Agent 2 handoff stopping conditions.

## Implemented disease-only discovery

Agent 1 now provides a deterministic `discover-targets` CLI mode. It resolves
the disease, requests the selected number of associated targets, sorts by Open
Targets overall association score, and emits schema-valid candidate target
records with datasource scores and provenance. The v1 default is the confirmed
top 10. This discovery step intentionally does not download underlying evidence
records and does not use Ollama.

## Implemented Agent 1 Research Planner framework

Agent 1 now has a Qwen/Ollama `Research Planner` with no retrieval tools. The
`plan` command deterministically resolves disease/target identities first,
then produces a schema-validated plan. Disease-only planning uses the current
top-10 discovery result and creates one subplan per target. Open Targets,
Europe PMC, ClinicalTrials.gov, and ChEMBL are all available; the Planner
selects the sources needed for the question using only registered tool names.
LLM changes to verified IDs, mismatches between selected and planned sources,
invalid tool mappings, and terms incorrectly labeled as
verified are rejected; the model receives at most two repair attempts.

The existing `discover-targets` and `agent1` commands remain deterministic and
do not require an LLM. `agent1-planned` is a separate entry point. Until
per-source collection policies are established through data-volume testing,
it validates and saves the plan, then stops with
`collection_policy_not_configured` without evidence retrieval.

Free-text entity resolution no longer permits the Research Planner to silently
select a non-exact first search hit. Ambiguous disease or target text stops
before Qwen and returns candidate IDs; the user can explicitly select with
`--disease-id` or `--target-id`. Verified entity records are reattached by
Python after planning, so the LLM cannot clear or alter query text, IDs,
canonical names, symbols, synonyms, or provenance.

## Implemented Query Manifest contract

`Agent1ResearchPlan` schema version 1.1 now contains a mandatory pre-retrieval
`QueryManifest`. It records the original question, one of the six required final
query categories, verified entities, query path, target expansion strategy,
evidence requirements, selected sources, filters, ranking instructions, and the
Planner's selection reason. The current implemented inputs use `single_hop` for
disease-only discovery and `evidence_directed` for a specified disease-target
pair. Disease-only plans retain both `select_then_expand` and
`expand_all_top10`; Qwen chooses and explains the strategy. Python rejects
changes to verified disease/target identities, invalid paths, or incompatible
strategies before any retrieval can begin.

## Planner acceptance phase 1

All 18 natural-language research questions supplied by the research team are
now formal Planner acceptance cases. Phase 1 evaluates the generated plan only
and must not execute retrieval. Each case declares the expected entities,
research intent, required operations and dependencies, candidate data sources,
filters, ranking, aggregation, and safeguards. The six query characteristics
are descriptive metadata for indexing and coverage; they do not substitute for
the plan graph and are not the Planner's training target.

`QueryManifestV2` is the plan-first acceptance contract for these complex
questions. It represents unresolved or verified entities, ordered plan steps,
dependencies, source assignments, outputs, filters, ranking, aggregation,
completion criteria, and safeguards. The deterministic acceptance evaluator
checks plan semantics without calling Open Targets, Europe PMC,
ClinicalTrials.gov, ChEMBL, Ollama, or any other retrieval service.

The `plan-query` CLI is now the phase-1 natural-language entry point. It sends
the complete question to a tool-free Planner and validates the response as
`QueryManifestV2`; it does not resolve entity IDs or call research databases.
Unverified entities remain explicitly unresolved for a later execution phase.
Offline Planner and acceptance tests pass. The first live qwen3:14b structured
output completed in about five minutes and produced a schema-valid file, but it
failed the semantic acceptance case: the model invented a disease ID and
verification status, used incompatible operation names, and omitted required
ranking and safeguards. Plan-only validation removes any model-supplied
identity authority by clearing IDs/canonical names and forcing
`resolution_status=unresolved`.

Acceptance is now blind on the first attempt: the selected case is compiled
into a hidden rubric containing required capabilities, forbidden conditions,
optional paths, and reviewed operation equivalences, but that rubric is never
serialized into the Planner prompt. Only the user's question and generic
planning rules are visible. After hidden scoring, a repair attempt receives
only the concrete missing items and incorrect claims from its own prior Plan;
the complete expected Plan and research intent remain hidden. At most two
repairs are allowed.

Every attempt records wall time, schema validity, semantic gaps, corrected
unverified identity claims, repair feedback, available backend token/duration
metadata, and proof that evidence collection remained disabled. The CLI saves
this as a sibling `.report.json` file and saves a Plan only when hidden
acceptance passes. The earlier 25-minute guided run remains historical evidence
of model latency, not a blind capability result. No live model batch has been
run under the new blind protocol yet.

The first blind live run (`pdac_known_targets`, 2026-08-25) completed three
schema-valid attempts in 1455.53 seconds and failed hidden semantic acceptance.
Attempt 1 lacked recognized target discovery/ranking capabilities, both required
safeguards, and the association-score ranking key. Attempt 2 improved source and
safeguard coverage but lost the recognized disease-resolution capability and
still lacked the ranking key. Attempt 3 regressed toward the first attempt.
No retrieval tool ran and no Plan file was accepted. The diagnostic report did
not retain each rejected candidate Plan, so this result cannot yet distinguish
a genuinely missing research step from an unregistered but semantically
equivalent operation name. Rejected candidate retention is required before the
next blind run.

The pre-rerun repair work is now complete. Every rejected attempt retains its
normalized candidate Plan and raw structured payload, plus actual and
unrecognized operation names. All blind prompts include the same general Agent
1 operation catalog; the catalog does not identify which operations a specific
question should use. Ranking keys use a controlled equivalence map.

Repair attempts now receive the prior candidate Plan, concrete missing and
incorrect items, and an explicit preserve list for capabilities that already
passed. The evaluator records regressions when a later attempt loses a
previously accepted capability. Unknown operation names remain visible for
review instead of silently disappearing or automatically being treated as
equivalent. These changes passed the full offline suite; no new live model run
or retrieval was performed during the repair.

The approved `blind_v2` rerun completed on 2026-08-27 in 753.37 seconds (three
schema-valid attempts, zero retrieval). Candidate retention showed that attempts
2 and 3 did contain disease resolution, disease-target discovery, target
ranking, correct dependencies, and both required safeguards. Hidden acceptance
still failed for two evaluator representation gaps: `discover_targets_per_disease`
was present in the general catalog but not registered as equivalent to
`discover_targets`, and the model encoded `overall_association_score` as the
value of `ranking.sort_by` while the evaluator checked only ranking dictionary
keys. This is a confirmed false negative, not evidence that the Planner lacked
the research strategy. Total time improved by about 48% from blind_v1, and no
accepted capability regressed during repair.

The confirmed false-negative gaps are fixed: `discover_targets_per_disease` is
now a reviewed equivalent of `discover_targets`; ranking validation recognizes
canonical fields supplied through `sort_by`, `rank_by`, or `order_by`; and
Python overwrites model-generated `generated_at` values with the current UTC
runtime time. Offline replay of blind_v2 attempt 2 now passes every hidden
rubric field with zero missing items and zero retrieval. The original report is
preserved unchanged as historical evidence; no additional Qwen run was needed.

The subsequent `blind_v3` end-to-end run on 2026-08-27 was manually stopped
after more than 40 minutes. Ollama remained in `Stopping...` for over ten
minutes while the waiting Python process accumulated no additional CPU time,
indicating a stalled response-finalization/unload path rather than productive
thinking. No Plan or report file was written, no retrieval ran, and blind_v1/v2
artifacts were unchanged. Before retrying, the runner needs a per-attempt
timeout and incremental diagnostic checkpoint so a stalled later repair cannot
discard completed earlier attempts.

The timeout/checkpoint safeguard is now implemented. Defaults are 720 seconds
per model attempt and 1800 seconds per question, chosen from observed healthy
attempts (up to about 697 seconds) and healthy three-attempt runs (about 24
minutes). A hard wall-clock timeout stops further repair attempts, returns a
diagnostic failure, and never starts retrieval. The sibling report is written
after every completed attempt and again at final status, retaining candidate
Plans even if a later model call stalls. Environment overrides are documented
in `.env.example`.

The guarded `blind_v4` rerun completed successfully on 2026-08-27 in 945.30
seconds. Attempt 1 took 664.26 seconds and independently selected disease
resolution plus per-disease target discovery; it lacked target ranking, the
discovery-to-ranking dependency, both required safeguards, and the association
score ranking field. Attempt 2 received only its prior Plan and diagnostics,
preserved both accepted capabilities, added `rank_targets`, and passed every
hidden rubric field in 281.04 seconds with no regression. Python wrote the
current UTC `generated_at`. The final Plan and report were saved, and retrieval
remained zero. This is the first successful end-to-end blind acceptance result
for `pdac_known_targets` under the corrected protocol.

On 2026-08-29, three unchanged-program stability runs all completed normally
but failed final acceptance after two repairs. Every repair added the required
ranking operation, dependency, safeguards, and `overall_association_score`, but
used `ranking.criteria` or `ranking.sort`, which the evaluator did not
consistently recognize. This isolated a Plan-contract mismatch rather than a
missing research concept. `QueryManifestV2` now defines ranking with
`primary_metric`, `direction`, and `secondary_metrics`. Legacy `sort_by`,
`rank_by`, `order_by`, and ordered `sort` forms are normalized; `criteria` is
rejected as ambiguous and must be repaired. The Planner prompt and deterministic
evaluator use the same contract.

On 2026-08-30, the 18 acceptance cases were reviewed as a capability matrix
rather than six training classes. Twelve cases are marked `development` and six
capability-balanced cases are marked `internal_holdout`. The reviewed rules now
separate disease association from drug/tractability evidence, bound no-drug
claims by source and date, treat shared-disease scores as comparison rather
than synthetic ranking, require classify/count before mechanism ranking, and
flag regulatory and specialized expression confirmation gaps. The authoritative
human-readable map is `PLANNER_CAPABILITY_MATRIX_V1.md`. This changed acceptance
specifications only; it did not change the Planner prompt or run the model.

The first blind development run under the reviewed two-layer target rubric
failed after 1144.53 seconds. Attempt 1 produced only disease resolution and
associated-target discovery; it omitted drug evidence, tractability, evidence
stratification, ranking, ChEMBL, and the required safeguards. Attempt 2 hit the
720-second limit before returning a candidate. This was a genuine planning gap,
not an evaluator alias problem. The general Planner policy now defines
"therapeutic target" as distinct disease-association and translational-support
evidence layers and prohibits prose sentences in identifier fields. It does not
include PDAC-specific steps or the hidden case rubric.

On 2026-09-02, the operation registry was redesigned after project review. One
authoritative `OPERATION_TABLE` now owns canonical operation IDs, reviewed
equivalents, Chinese capability boundaries, and approval state. Python
normalizes reviewed aliases to canonical operations. A capability absent from
the table must be emitted as `proposed_new_operation` with a proposed name and
reason; it blocks acceptance and execution until human review adds it to the
table. The former catalog, equivalence, and semantics views are derived from
this table rather than maintained independently.

Planner limits were widened to 1200 seconds per model attempt and 3600 seconds
per question. Ollama `keep_alive` defaults to 30 minutes. The previous daemon
thread deadline only stopped Python from waiting and could leave Ollama stuck
in `Stopping`; timeout cleanup now requests `ollama stop`, polls for model
removal for up to 90 seconds, and records generation timeout, stop request,
Stopping detection, cleanup success, cleanup error, or stopping timeout in the
attempt report. The server is not automatically killed or restarted.

The operation-table prompt now supports a reversible experiment controlled by
`PLANNER_OPERATION_CATALOG_MODE`. `grouped_compact` retains every canonical ID
and reviewed equivalent, groups them by capability, and expands only eight
confusion-prone boundaries; `full` restores all 64 expanded descriptions. The
compact view is 5374 characters versus 7057 for full (23.8% shorter). In the
first real compact run, attempt 1 finished in 475.95 seconds versus 645.08
seconds for the preceding full-table run, but still produced only disease
resolution and target discovery. Attempt 2 hit 1200 seconds. Ollama remained in
`Stopping` throughout the 90-second cleanup grace period, so the report
correctly recorded `ollama_stopping_timeout=true`; the model disappeared later.
The compact experiment improved latency for one first attempt but did not yet
improve Plan completeness.

On 2026-09-03, the default operation-catalog mode was restored to `full` to
prioritize planning quality. A separate, reversible `plan-query-staged` route
was added instead of replacing `plan-query`. Its first model stage creates
atomic research needs without operation names. Python then searches the entire
authoritative `OPERATION_TABLE` and gives the second model at most five
candidate operations per need. The second model may select only a supplied
canonical candidate; otherwise it must propose a new operation and execution
is held for human review. Python owns `original_question`, compiles
`QueryManifestV2`, and performs the existing hidden semantic acceptance. Both
stages remain Plan-only and report zero retrieval tools. Intermediate strategy
and mapping checkpoints are saved before the next expensive stage.

Automated coverage now includes candidate retrieval, rejection of candidates
outside the shortlist, the human-review path for new operations, exact question
preservation, JSON mapping input, checkpoint output, and hidden acceptance.
The full suite passes 67 tests; the only warning is the pre-existing inability
to write pytest's optional cache directory.

The first real staged run used the `pdac_known_targets` development case. Both
model stages completed without timeout: strategy took 387.06 seconds, operation
mapping took 231.72 seconds, and total runtime was 618.81 seconds. No retrieval
tool ran. The hidden acceptance failed because the strategy omitted explicit
disease resolution, target-drug evidence, and final target ranking; it also
declared required inputs without graph dependencies and omitted the required
score/safeguard/aggregation semantics. The mapper correctly selected only
shortlisted canonical operations, but cannot repair research needs that Stage 1
never created. This result supports keeping staged planning as an experiment
and adding a generic strategy-quality gate before operation mapping, rather
than replacing the existing planner now.

## 2026-09-04 few-shot experiment

Superseding the proposed additional strategy gate: keep the full-table single
Planner and test two synthetic demonstrations first. `planner_examples.py`
contains exact-pair/source-ranking and shared-target/filter-ranking plans with
brief rationales. They are experimental drafts, not expert-approved standards.
No acceptance case is embedded or reassigned; no weights are trained.
`PLANNER_FEW_SHOT_MODE=off|synthetic_v1` controls a reversible prompt addition;
the default remains off. Reports record the selected mode. `compare_few_shot.py`
uses development cases only, two repetitions in alternating mode order and
first attempts only (no repair), with timeout-triggered batch termination.

The initial real baseline at context 4096 was explicitly aborted and excluded:
Ollama logged a 3737-token prompt and a context shift after approximately 355
generated tokens (2045 discarded). Cleanup succeeded without Stopping timeout.
This is an observed context-retention confound, not proof that every earlier
planning failure had the same cause. Both arms of the new comparison use
16384 context tokens without changing the saved profile or model thinking.
Real comparison artifacts: `outputs/plans/few_shot_comparison_ctx16k_v1`.
Do not infer a few-shot improvement until matched runs and semantic review
are complete. No retrieval is enabled.
Automated regression: 73 tests passed (optional pytest cache disabled).
The batch has ended under its timeout guard: 3/8 runs attempted, two completed
Plans and one timeout; five not started. PDAC baseline failed at 698.02 seconds;
few-shot failed at 674.35 seconds. Few-shot added stratification and safeguards
but omitted upstream drug/tractability retrieval and ranking, and invented an
unrequested >0.3 score threshold. KRAS baseline exceeded 1200 seconds; stopping
remained incomplete through the 90-second grace period (total 1290.58 seconds).
The stop guard correctly prevented further requests. No server kill/restart
was performed. The first-attempt label excludes hidden-rubric repairs, but not
the underlying structured-output agent's possible format retries. The server
log showed multiple underlying requests during the KRAS attempt. Only one
matched pair exists, so stability/generalization and speed benefits are not
established. Detailed semantic review is in the comparison folder's REVIEW.md.
Subsequent API verification showed the model had unloaded; this does not change
the recorded cleanup timeout. The terminated batch was not auto-restarted.

### 2026-09-05 model-call diagnostics

Planner reports are upgraded additively to schema 1.1. Every real Planner
attempt now attaches a thread-safe callback recorder and stores each underlying
chat-model call separately: actual input messages, raw response, timing, status,
parent/run IDs and error details. This exposes structured-output retries that
were previously visible only as multiple Ollama server requests. When the outer
deadline elapses, an unfinished call is marked `timed_out`; completed calls are
retained before the checkpoint is written. Injected test agents do not capture
by default, but the behavior can be enabled explicitly. The diagnostic path
does not alter prompts, operation selection, acceptance rules, thinking,
timeouts or retrieval policy. Raw traces remain local and may contain the full
user question. Automated regression: 75 tests passed.

The real no-example KRAS diagnostic reproduced the timeout and identified the
retry chain. Five underlying calls occurred inside one outer attempt: four
completed in 269.66, 190.81, 291.81 and 228.98 seconds; the fifth was timed out
at 309.54 seconds. Calls 1-4 failed because `characteristics`/`generated_at`
were missing, `characteristics.primary` was missing, `primary` was an object
rather than an allowed string, and resolution output names were used as entity
references. No candidate reached semantic acceptance. The confirmed immediate
cause is structured-output correction retries, not hidden-acceptance repair.
The last candidate also omitted explicit mechanism retrieval and invented an
inhibitor-only filter and minimum-three-drugs criterion. Detailed findings are
in `outputs/plans/kras_model_call_diagnostic_v1/DIAGNOSIS.md`. No contract fix
has been applied yet.

The approved minimal contract edit was subsequently implemented: runtime
defaults `generated_at`, and the Planner prompt explicitly defines the
`characteristics` shape and the entity_refs/depends_on/outputs boundary. All 77
automated tests pass. The real KRAS rerun still timed out. It produced three
underlying calls (307.41 s, 371.22 s, then timed out at 612.00 s), versus five
in the preceding diagnostic. `generated_at` and `characteristics` errors were
eliminated, but the model repeatedly used prior output names as `entity_refs`.
Its later candidate added explicit mechanism retrieval yet also used drug-list
outputs as entity refs, misclassified KRAS variants as mechanism entities, and
introduced unsupported completion/extra-scope claims. No Plan reached
hidden acceptance and no retrieval ran. See
`outputs/plans/kras_contract_fix_v1/RESULT.md`. The prompt-only reference fix is
not sufficient; no further schema/normalization change has been made.

Safe reference normalization was then approved and implemented. During
`QueryManifestV2` validation, an unknown `entity_refs` value is removed only
when it is uniquely produced by a directly depended-on prior step; `depends_on`
preserves the data-flow edge and the correction is written to the attempt
report. Arbitrary, indirect or ambiguous unknown refs remain errors. Python
does not insert operations or infer replacement entities. Automated regression:
81 tests passed.

The real no-example KRAS rerun completed in one underlying call (289.63 s),
passed schema validation, and reached hidden semantic acceptance without a
timeout. Four direct output refs were safely removed and recorded. Semantic
acceptance still failed: KRAS variants were typed as mechanisms rather than
targets, three safeguards were absent, and the target-variant filter and
group-by-variant aggregation were missing. All required operations,
dependencies and sources were present. No retrieval ran. See
`outputs/plans/kras_reference_normalization_v1/RESULT.md`. This separates the
resolved serialization blocker from the remaining Plan-quality work.

The controlled few-shot comparison then resumed. Six valid first Plans were
evaluated: two KRAS pairs and one PDAC pair. All used one underlying call and
passed schema validation; none passed semantic acceptance. KRAS few-shot
consistently corrected entity types and two general safeguards, reducing rubric
gaps from 6-7 to 3, but always missed variant-specific safeguard/filter/
grouping. One run added unrequested ranking; the other did not. PDAC few-shot
added stratification/ranking labels but omitted upstream drug and tractability
retrieval, split one bilingual disease mention into two entities, and used
unsupported filters/ranking. Mean KRAS times were 298.29 s off versus 334.37 s
few-shot; the single PDAC pair was 392.43 s off versus 311.87 s few-shot, so no
speed conclusion is supported. The default remains off. Full analysis:
`outputs/plans/FEW_SHOT_EVALUATION_AFTER_CONTRACT_FIX_V1.md`.

## Implemented exact disease-target pair retrieval

Specified disease-target evidence collection now resolves the disease and
target identifiers first and filters Open Targets `associatedTargets` directly
with the verified Ensembl target ID. It no longer searches only the first 100
disease-associated targets, so a valid lower-ranked pair such as pancreatic
cancer and SERPINE1 (PAI-1) is not incorrectly reported as missing merely
because it falls outside that rank window. Exact-pair results do not claim a
rank within the disease target list.

### 2026-09-06 general operation-quality rules

The approved first version of the general operation rule table is implemented
in `operation_rules.py` and runs after `QueryManifestV2` schema validation but
before a Plan can be accepted. It contains five blocking/repair rules and three
warning-only rules. Blocking rules cover missing upstream inputs, incompatible
operation/entity types, analysis steps substituting source declarations for
retrieval, incomplete therapeutic-target evidence stratification, and missing
capability-specific safeguards. Warning rules conservatively flag explicit
aliases split into multiple entities, lost explicit variant comparison groups,
and numeric thresholds not present in the original question. Each finding is
stored in the attempt report and blocking findings become precise repair
feedback. No rule contains an answer to a specific acceptance case, no Plan is
silently research-rewritten, and warnings alone do not block acceptance.

This change did not modify the Planner prompt, enable few-shot examples, call a
real model, or retrieve evidence. Automated regression: 91 tests passed.

The first real-model check after this change used `pdac_known_targets`, the
full operation catalog, no few-shot examples, and Plan-only mode. The model
returned no structured candidate within the 1200-second attempt limit, so
neither schema validation, the new general rules, nor hidden semantic
acceptance could run. One underlying model call was recorded as timed out. The
runner requested `ollama stop`, detected `Stopping`, and recorded that unloading
did not complete within the configured 90-second grace period; total elapsed
time was 1290.90 seconds. A subsequent `ollama ps` check showed no loaded model.
No repair attempt or evidence retrieval ran. Diagnostics:
`outputs/plans/pdac_operation_rules_v1.report.json`.

At the user's request, the same real-model check was repeated with the per-attempt
limit widened from 1200 to 2100 seconds (35 minutes); the `.env` setting now
retains that reversible value. All other conditions remained unchanged. The
single underlying model call again returned no structured candidate and used
the full 2100-second limit. Stop was requested, `Stopping` was detected, and
the 90-second cleanup grace period also elapsed, for 2190.88 seconds total.
A subsequent `ollama ps` check showed no loaded model. Schema validation,
general operation rules, hidden acceptance, repair, and evidence retrieval did
not run because there was no candidate Plan. Diagnostics:
`outputs/plans/pdac_operation_rules_35m_v1.report.json`.

Ollama server-log diagnosis identified the cause. The actual request occupied
3883 of the configured 4096 context tokens before generation. After roughly 203
generated tokens, Ollama began repeated context shifts that discarded 2045
tokens at a time. With no `num_predict` bound, the second run generated about
14,256 tokens at roughly 6.58 tokens/second until the outer deadline. Thus the
model was actively generating rather than computationally frozen, but it was
progressively losing the original instructions and schema. This makes longer
wall-clock limits alone ineffective.

The immediate local fix keeps the full operation table and thinking, overrides
the development context to 8192, and adds a 4096-token `num_predict` limit to
`ChatOllama`. The 2100-second outer timeout remains. Runtime inspection confirms
`qwen3:14b`, `num_ctx=8192`, and `num_predict=4096`. No real-model rerun has yet
been performed after this fix. Automated regression: 94 tests passed.

The first real-model rerun with `num_ctx=8192` and `num_predict=4096` completed
and produced an accepted Plan instead of context-shifting indefinitely. Total
elapsed time was 1547.19 seconds across three outer attempts. Attempt 1 was
schema-valid but failed semantic and general-rule checks. Attempt 2 passed the
hidden semantic rubric but was blocked by general operation rules. Attempt 3
passed both. Underlying model-call counts were 1, 2, and 1 respectively; all
completed without an outer timeout. No evidence retrieval ran. Plan and report:
`outputs/plans/pdac_ctx8192_predict4096_v1.json` and its `.report.json`.

The accepted Plan is not yet judged fully research-safe. It retains an
unrequested `min_evidence_score=0.5`, correctly surfaced by the warning-only
`constraints_require_authority` rule. It also places `tractability_score` as a
secondary ranking metric in the discovery step before tractability evidence is
retrieved; this dependency defect is not currently detected by the rule table.
These are quality gaps in the acceptance/rule specification, not schema or
generation failures.

The reviewed general rule `analysis_metric_requires_available_evidence` is now
implemented as a hard error. It inspects known metrics in filters, ranking and
aggregation, maps each reviewed metric to its required evidence capability, and
requires that capability from the current operation or any transitive upstream
dependency. It does not guess the meaning of unknown custom metrics, avoiding
false blocking until those metrics are reviewed. Re-evaluating the accepted
PDAC Plan now correctly blocks `discover_targets_per_disease` because it uses
`tractability_score` before `retrieve_tractability`; the independent 0.5
authority finding remains warning-only. The rule table now contains six
blocking/repair rules and three warnings. Automated regression: 97 tests passed.

The next real-model PDAC rerun completed in 2242.70 seconds across three outer
attempts and seven underlying model calls. The final candidate passed the hidden
rubric and all current general rules. It removed the unsupported 0.5 threshold
and uses `tractability_score` only in the final ranking after the upstream
tractability retrieval, so the newly protected dependency is correct. No
context-shift loop, outer timeout, or evidence retrieval occurred. Artifacts:
`outputs/plans/pdac_metric_dependency_rule_v1.json` and its `.report.json`.

Manual review found a separate general integrity gap. The model declared
`pdac_associated_targets` as a top-level target entity even though it is a
generated collection/output name, not an entity explicitly mentioned by the
user. Downstream steps then used it in `entity_refs` rather than relying solely
on `depends_on`. Because the fabricated reference was predeclared, the existing
unknown-reference validator did not reject it. The Plan is mechanically
accepted but is not yet judged fully correct; a grounded-entity rule is still
needed.

The hard rule `declared_entities_must_be_question_grounded` is now implemented.
It accepts literal mentions, abbreviations and parenthetical aliases present in
the question after conservative text normalization, while rejecting entities
whose mention is absent or whose reference/mention duplicates a step output.
The prior `pdac_associated_targets` Plan is correctly blocked. The rule table
now has seven blocking/repair rules and three warnings. Automated regression:
100 tests passed.

The subsequent real PDAC rerun ended after 1722.36 seconds and three outer
attempts without an accepted Plan. All candidates were schema-valid, and none
recreated the fabricated collection entity; the third candidate contained only
the explicitly mentioned PDAC disease and passed all current general rules.
Hidden semantic acceptance still failed because the model inserted
`aggregate_category_distribution` between stratification and ranking without
creating the required target-translation-layer aggregation, and ranking was not
directly dependent on stratification. Manual review found this was not merely a
strict direct-edge false negative: the category-distribution operation did not
substitute for evidence-layer stratification, and the Plan also ranked by an
unretrieved `drug_approval_status`. The unsupported 0.5 threshold remained as a
warning. No evidence retrieval or timeout occurred. Diagnostics:
`outputs/plans/pdac_grounded_entities_rule_v1.report.json`.

The operation rules were extended after reviewing that failed candidate. The
existing metric-evidence rule now maps `drug_approval_status`, `approval_status`
and `approved_indication_count` to `approval_evidence`, provided by
`retrieve_approved_indications`. A new hard rule,
`operation_must_honor_capability_contract`, requires reviewed transformation
operations to provide a non-empty aggregation definition and prevents one
operation from claiming a reserved output belonging to another. It deliberately
does not require a case-specific aggregation key: for example,
`stratify_target_evidence_layers` may use any semantically clear key, while
`aggregate_category_distribution` may not claim the reviewed
`target_translation_layer` output as its own.

Offline replay of the real failed Plan now produces three separate blocking
findings: missing aggregation structure on stratification,
category aggregation impersonating that output, and ranking by
`drug_approval_status` without approval evidence. The independent unsupported
0.5 threshold remains a warning. The rule table now has eight blocking/repair
rules and three warnings. Automated regression: 105 tests passed.

The real-model PDAC rerun after generalizing the capability contract finished
without an accepted Plan after 3542.51 seconds. Attempt 1 was schema-valid but
failed both hidden acceptance and general rules. Attempt 2 was schema-valid and
passed the complete hidden acceptance rubric, but the general rules correctly
blocked fabricated collection entities, sources attached to analysis steps, and
a stratification step without an aggregation definition. Attempt 3 received
the repair feedback but exceeded the 2100-second per-attempt limit before
returning structured output. The timeout path requested `ollama stop`, detected
`Stopping`, and stopped waiting after the 90-second cleanup grace period. A
subsequent `ollama ps` showed no loaded model, so there is no persistent stuck
process. No evidence retrieval ran. Diagnostics:
`outputs/plans/pdac_generalized_capability_rules_v1.report.json`.

The repair flow now defaults to bounded local patches after the first
schema-valid candidate. The repair model returns only entity removals/upserts,
step removals/upserts, an optional complete final step order, or explicit
top-level field replacements. Python merges the patch atomically into the prior
Plan and reruns the full schema, operation rules, and hidden acceptance; a patch
cannot bypass any validator. If no schema-valid candidate exists, full Plan
generation remains necessary. `PLANNER_REPAIR_MODE=full_rewrite` restores the
former behavior for reversible comparison. Diagnostics now record the run's
repair mode and whether each attempt generated a full Plan or local patch.
The patch flow was subsequently hardened before real-model testing. Python now
derives a per-attempt repair scope from hidden-acceptance and operation-rule
findings, and rejects changes to unflagged entities, steps, and top-level fields.
Only a candidate that preserves all previously accepted capabilities and
strictly reduces the blocking-issue count is promoted as the next repair base;
non-improving candidates remain visible in diagnostics but repair rolls back to
the better Plan. Patch/schema failures are accumulated with the base Plan's
unresolved feedback instead of replacing it. Patch prompts use a relevant
operation-table subset consisting of operations already in the Plan plus those
explicitly named by diagnostics; first-pass planning still uses the configured
full catalog. Diagnostics record the authorized scope and whether a candidate
was promoted. Automated regression: 113 tests passed, including adding all
missing operations through a scoped patch and completing the hidden acceptance
case. No real-model run has yet been performed with the hardened patch path.

The first real-model run of the hardened patch flow used the PDAC known-targets
acceptance case and ended after 2392.62 seconds without a final Plan. Attempt 1
returned a schema-valid full Plan in 239.05 seconds. Attempt 2 correctly entered
`local_patch`, but the structured-output middleware made 24 underlying calls
and hit the 2100-second limit. Cleanup requested an Ollama stop, detected
`Stopping`, completed within the grace period, and left no model loaded. No
evidence retrieval ran.

These were not 24 independent research repairs. The model produced a substantial
patch on its first call, but copied the parent Plan's `schema_version=2.0` while
`QueryManifestPatch` required `1.0`, and omitted the patch's redundant required
`original_question`. The middleware repeatedly tried to repair those same two
validation errors instead of returning control to the outer loop. Offline
normalization of only those metadata fields showed that the first patch passed
the complete hidden semantic rubric. It still had two genuine blocking issues:
the original discovery step retained premature `tractability_score`, and
`missing_not_negative` remained absent. The patch content therefore improved
substantially; the immediate blocker is the patch response contract and
unbounded internal structured-output retries, not the repair-scope guard.
Diagnostics: `outputs/plans/pdac_local_patch_repair_v1.report.json`.

The confirmed patch-contract failure is now fixed. `QueryManifestPatch` no
longer asks the model to reproduce `schema_version` or `original_question` (and
never exposes parent `manifest_id` or `generated_at`); Python already preserves
all parent-Plan metadata. The patch agent now uses a LangChain `ToolStrategy`
with `handle_errors=False`, so a malformed structured response returns to the
bounded outer repair loop after one model call instead of triggering unbounded
internal retries. Offline replay proves the first raw patch from the failed real
run now parses unchanged, remains within its authorized scope, and passes the
complete hidden acceptance rubric. Its two remaining blocking rule findings are
preserved for the next outer patch: premature `tractability_score` on discovery
and the missing `missing_not_negative` safeguard. Automated regression: 115
tests passed. A new real-model run has not yet been performed after this fix.

The next PDAC real-model run tested the metadata-free patch contract and
`handle_errors=False`. It still ended without a final Plan, but completed all
three outer attempts in 1919.43 seconds rather than waiting for the total
deadline. Attempt 1 produced a schema-valid full Plan in 286.95 seconds.
Attempts 2 and 3 were local patches lasting 728.85 and 903.62 seconds. No
attempt timed out, stopping cleanup was unnecessary, and no retrieval ran.

The metadata failure is resolved, but the one-call expectation is not: the two
patch attempts made five and six underlying calls. Inspection shows these were
not Pydantic validation-error retries controlled by `ToolStrategy.handle_errors`.
Qwen repeatedly returned ordinary JSON/thinking text without completing the
artificial structured-output tool call, so the general agent execution loop
continued. Both outer patches then failed whole-Plan validation because
generated upstream collections such as `pdac_targets` were placed in downstream
`entity_refs`. This is semantically a data-flow reference, not a top-level
entity. Offline removal of non-declared output references from attempt 3 made it
pass the complete hidden acceptance rubric; the only remaining blocking rule
was the original discovery step's premature `tractability_score`, with the
unsupported 0.5 threshold remaining warning-only. The next architectural fixes
should therefore use a direct one-shot structured model invocation for patch
generation (not an agent loop) and generalize safe output-reference cleanup from
direct dependencies to transitive upstream dependencies. Diagnostics:
`outputs/plans/pdac_patch_no_internal_retry_v1.report.json`.

The direct patch architecture and transitive output-reference normalization are
now implemented and validated by a successful real-model PDAC run. Patch
generation bypasses the agent executor: one direct chat-model call returns text,
Python extracts one JSON object after any thinking content, and validates it
locally. Each of the three outer attempts made exactly one underlying model
call. Attempt 1 produced a schema-valid full Plan in 290.30 seconds but failed
hidden acceptance and safeguards. Attempt 2 produced a local patch in 621.61
seconds, passed hidden acceptance, and was promoted; general rules still blocked
sources on the stratification analysis step and missing `missing_not_negative`.
Attempt 3 produced one local patch in 163.26 seconds and passed schema, hidden
acceptance, and all blocking general rules. Total duration was 1075.18 seconds
(about 17.9 minutes), with no timeout, cleanup, or evidence retrieval.

Safe reference normalization removed only undeclared names proven to be unique
outputs of direct or transitive upstream steps; arbitrary, downstream,
unrelated, and ambiguous references remain errors. Manual review found two
items not currently blocked: discovery uses `association_type=therapeutic`,
whose datasource support and research meaning need review, and final ranking
uses the unregistered custom metric `drug_evidence_count`. These should be
assessed for generality before adding rules. Automated regression: 117 tests
passed. Artifacts: `outputs/plans/pdac_direct_patch_transitive_refs_v1.json` and
its `.report.json`.

Operation semantics have now been consolidated into the authoritative operation
table. Each reviewed operation can declare its kind, allowed entity types,
required and provided upstream capabilities, required safeguards, supported
filters, aggregation requirement, and reserved outputs. General validation reads
these contracts rather than maintaining separate operation-name registries. The
previous case-specific stratification rule was therefore removed, while exact
pair retrieval now explicitly requires both resolved disease and resolved target.
Unsupported filter keys and unregistered ranking metrics are blocked for review,
covering the previously observed `association_type=therapeutic` and
`drug_evidence_count` issues without adding one rule per symptom. The Planner's
full catalog prompt exposes the same compact contracts. Automated regression:
119 tests passed (one harmless pytest cache permission warning).

The subsequent real-model PDAC run did not produce a final Plan. Its single
outer attempt reached the 2100-second limit after 2174.52 seconds; stopping was
detected and cleanup succeeded, and no evidence retrieval ran. The operation
contracts were not the direct validation failure. Within that one outer attempt,
the structured-output middleware completed three model calls (269.81, 821.15,
and 625.50 seconds). Each candidate used the prior step's output name
`resolved_disease_1` in `depends_on`; the schema requires the prior step ID
`resolve_disease_1`. Pydantic rejected the same non-prior dependency three times,
so the attempt exhausted its deadline. This demonstrates that the widened time
limit and stopping cleanup work, but the full-Plan path still permits costly
internal structured-output retries and the prompt does not make the distinction
between step IDs and output names explicit enough. Diagnostic artifact:
`outputs/plans/pdac_operation_contract_table_v1.report.json`.

The repeated dependency failure is now fixed at both the prompt and execution
layers. The prompt explicitly distinguishes `step_id`, `depends_on`, and
`outputs`, with a concrete correct/incorrect example. Full-Plan generation no
longer uses the agent structured-output retry loop; like patch generation, it
makes one direct model call, extracts one JSON object, and lets Python validate
it. Python also performs one narrowly safe normalization: an output name used
in `depends_on` is replaced by its producer `step_id` only when that producer is
unique and appears earlier. Unknown, ambiguous, and future references are still
rejected. Automated regression: 121 tests passed (one harmless pytest cache
permission warning). The next real-model run has not yet been started.

A formal offline Planner regression catalog has been added to accelerate rule
development without additional model calls. Its first version contains eight
minimal historical failures: missing resolution dependency, datasource attached
to analysis, missing-is-unknown safeguard omission, premature tractability
ranking, unsupported `association_type` filter, unregistered
`drug_evidence_count`, generated collection declared as an entity, and entity
type/resolution mismatch. Four accepted alternatives guard against overfitting:
the complete reference Plan, evidence stratification without optional ranking,
an equivalent aggregation shape, and ranking with genuinely available upstream
metrics. Every case records the responsible layer so case-specific scientific
expectations are not promoted into global rules. The catalog's 13 checks passed;
the complete suite now passes 134 tests in 1.60 seconds, with only the existing
harmless pytest cache permission warning. No LLM or evidence retrieval was used.

The first representative real-model test of the phased rollout used
`pdac_known_targets`. It failed after three outer attempts and 1673.51 seconds,
but confirmed the new bounded full-Plan architecture: attempts 1-3 each made
exactly one model call, with no hidden structured-output retries. Attempt 1
produced a schema-valid and repairable Plan in 608.42 seconds; all required
operation semantics were present, while stratification lacked target-drug input
and aggregation, analysis steps carried sources, and ranking used an unregistered
metric. Attempt 2 returned an invalid patch because its `step_order` named final
steps it had not actually added. Attempt 3 added target-drug retrieval and fixed
stratification, leaving only the rank step's datasource and unregistered
`disease_association_strength` metric. No evidence retrieval ran. The existing
offline suite already covers incomplete patch `step_order`, so no new global
rule was added. Tests 2 and 3 of the representative batch were intentionally not
started to avoid repeating the unresolved repair-allocation problem. Artifacts:
`outputs/plans/phase2_pdac_known_targets_v1.report.json`; no final Plan was
written.

Repair allocation has now been revised based on that representative failure.
Python sends one coherent feedback batch at a time, prioritizing upstream
structure/dependencies, then filtering, then ranking, and narrows patch authority
to the selected batch. A stale incomplete `step_order` no longer discards a
patch that only updates existing steps: the base order is preserved. It remains
a hard error when topology actually changes, or when no step edit accompanies
the incomplete order. Because three repair groups can follow the initial Plan,
the `plan-query` CLI now defaults to four total attempts, accepts one through
five via `--max-attempts`, and retains the existing total wall-clock deadline.
The core planner API keeps its three-attempt default for compatibility unless a
caller explicitly requests more. Automated regression: 137 tests passed in
1.51 seconds with only the existing harmless cache warning. No new scientific
rule was added and no further real-model test has yet run.

## Flow review after resumed v7 (implementation only; not tested)

The later v7 report failed after 1272.38 seconds. Its final patch declared the
requested stratification-to-ranking dependency, but the retained list order put
ranking before stratification. This was an ordering compilation problem rather
than evidence of an incorrect dependency direction. Earlier v4 passed the then
current evaluator but contained a placeholder aggregation; do not treat that
artifact as research-quality approval. v5 and v6 also failed; their reports
preserve the history. The most recent previous test count was 146, before the
following changes, and is not validation of these changes.

At the user's explicit request, the current changes were inspected as source
only. No tests, model invocations, or retrieval were executed in this review.
Patch merge now performs stable topological ordering of declared dependencies,
rejecting unknown references and cycles without inventing edges. Partial-step
wire schema now matches omitted-field preservation; changed objects/lists replace
their field in full. Metric names and evidence prerequisites are exposed from
the same registry used by validation. Operation matching uses exact tokens;
dependency repair targets the downstream operation and does not authorize new
copies of already-present operations. Normalization records are retained.

Resumed reports now store the source and seed Plan, count actual Patch calls,
and do not claim blind first-attempt success. CLI resumption refuses to overwrite
its source report and can retain a seed when no resumed candidate was promoted.
The empty-method check no longer rejects an otherwise specified method merely
because an optional nested list is empty. This check still does not prove the
scientific adequacy of a nonempty aggregation. Research-quality review, full
integration verification, and broader acceptance cases remain outstanding.

## Dependency-only repair prompt revision (automated tests complete)

The previously untested flow changes now pass the full automated suite: 146
pre-existing tests passed. A resumed real-model v8 run then failed safely after
two local Patch attempts and 953.12 seconds. Both attempts edited
`stratify_target_evidence_layers_1` even though the authorized downstream edit
target was `rank_targets_1`, and both tried the reverse dependency direction.
The scope guard rejected both patches; no final Plan or evidence retrieval was
produced. The run did not time out or become stuck in stopping. Diagnostic:
`outputs/plans/phase2_pdac_known_targets_resumed_v8.report.json`.

Dependency-only repair prompting has now been narrowed without adding a
scientific rule. Python resolves one missing operation edge to exact upstream
and downstream step IDs, supplies the current and required final dependency
lists, names forbidden reverse edits, and sends only the dependency graph plus
the editable step. Operation and metric catalogs are omitted when they cannot
help that repair. A retry explicitly names any step ID rejected in the prior
attempt. Two identical invalid local-Patch failures now stop early and are
recorded as `repeated_repair_failure` instead of consuming all remaining calls.
Four regression tests cover direction resolution, reduced context, adaptive
retry feedback, and repeated-failure termination. The complete suite now passes
150 tests in 1.73 seconds, with only the existing harmless pytest cache warning.
The revised dependency prompt has not yet been tested with the real model.




## Execution compiler: representative plans compile and run (2026-10-29)

`compile_plan` turns an approved Query Manifest into an ordered list of tool
calls without running anything, and `python -m execution PLAN.json --dry-run`
prints that list. Plans are refused before retrieval when an operation has no
adapter, a filter or ranking field is not produced upstream, or a step needs data
that no earlier step provides. Three representative plans compile in tests
(known targets, target filtering, drug targets with approved-indication check).
A live run of `phase2_pdac_known_targets_batched_v4.json` completed all six
steps in 19.2 seconds and produced a ten-target ranking.

**Coverage is complete.** Every operation in `OPERATION_TABLE` has an adapter and an output model, so any approved plan can be compiled and executed (`set(OPERATION_TABLE) == set(ADAPTERS) == set(OUTPUT_MODELS)`).

- Verified end to end through `run_plan` on `outputs/plans/test_trials_literature_v1.json` (KRAS in pancreatic cancer): trials, stop reasons, termination classification, failed programs, category distribution, ranking, interventions and negative publications. The mechanism chain (`retrieve_mechanisms`, `classify_mechanism_categories`, distribution, ranking) and the Phase 2 chain (`retrieve_target_drugs`, `retrieve_clinical_stage`, `retrieve_approved_indications`, `filter_phase2_not_approved_for_disease`) also ran end to end on `outputs/plans/test_mechanism_phase2_v1.json` (KRAS).
- All 18 acceptance cases in `tests/fixtures/planner_acceptance_cases.json` have an adapter for every required operation. This is a static check that adapters exist; it does not show that the Planner produces a runnable plan for each case.
- New source modules: `source_http.py` (timeout, retry, `SourceError`), `query_clinicaltrials.py` and `query_europepmc.py`, with LangChain wrappers in `tools/`.
- ClinicalTrials.gov and Europe PMC are searched with the canonical disease name OR the user's own wording (plain English only), because the ontology name alone can miss most records (1 trial for "exocrine pancreatic carcinoma" versus 191 for "pancreatic cancer"). The exact search string is kept in each query's provenance.
- Steps with `source: local_analysis` that run on truncated upstream data are reported as `partial_truncated` with a limitation naming the upstream step. An empty upstream table gives `no_records`; a table whose rows lack the requested field is still an `error`.
- `mechanism_category_rules_v1` and `termination_reason_rules_v1` are keyword heuristics. They are versioned and return `matched_terms`, but the lab has not reviewed them, so they should not back a published number yet.
- `category_fraction` uses records as the denominator, so fractions add up to more than 1 when a record has several categories. The distribution and ranking results both say so.
- `classify_termination_reasons`, `aggregate_category_distribution` and `classify_mechanism_categories` post a capability to the board although `OPERATION_TABLE` declares `provides: []`. Harmless today; the table and the adapters should be reconciled.
- `filter_phase2_not_approved_for_disease` was renamed from `filter_phase2_not_pdac_approved`. The old name stays a reviewed alias for acceptance matching only; a plan that uses it does not execute.
- `retrieve_approved_indications` queries at most 50 drugs per step (extra drugs mark the step `partial_truncated`), and the Phase 2 filter detects approval only by exact disease ID, so approvals under a broader or narrower disease term are not seen.

Added earlier: `retrieve_associated_diseases`, `rank_diseases`,
`compare_disease_rank` (generic replacement for the PDAC-specific
`compare_pdac_rank`), `retrieve_genetic_evidence`,
`retrieve_genetic_and_somatic_evidence`, `filter_supported_without_clinical_drug`,
`filter_first_in_class_candidates` and `rank_opportunities`. Genetic and somatic
evidence use the Open Targets `genetic_association` and `somatic_mutation`
datatype scores. "Strong" evidence has no project-wide threshold, so the filter
requires one in the plan. "No drug" means no drug record in Open Targets known
drugs on the evaluation date, and a failed drug lookup is reported as
unevaluable, not as no drug.

Evidence-type comparison: `retrieve_datasource_evidence`,
`retrieve_evidence_by_type`, `compare_evidence_types`,
`normalize_comparison_dimensions` and `compare_targets`. "Evidence type" is the
Open Targets datatype; datasources are grouped under it using the
`associationDatasources` metadata. Raw evidence records are not downloaded in
these steps, and `compare_targets` names a leader only when every target has a
score for that type (missing is never zero, ties have no leader).

Cross-indication paths: `retrieve_disease_drugs`, `retrieve_target_cancers` and
`join_cross_indication_paths`. Cancer areas come from the Open Targets
therapeutic-area metadata; a disease with no area is counted as unclassified, not
as non-cancer, and truncated lists are flagged.

Kinase coverage: `classify_kinase_targets`, `define_coverage_denominators`,
`calculate_coverage_rates` and `compare_disease_rates`. Kinase membership comes
from the Open Targets target classes, denominators are stated explicitly, and a
target whose lookup failed is unevaluable rather than counted as uncovered.

Variants, safety and expression: `resolve_target_variants`,
`retrieve_safety_evidence`, `retrieve_trial_terminations`,
`retrieve_normal_tissue_expression` and `integrate_safety_and_expression`.
Open Targets holds drug and mechanism records per target, not per variant, so
variant steps resolve the gene, keep the variant beside it and mark downstream
drug and mechanism results `variant_context.evidence_scope = gene_level_only`;
they are never presented as variant-specific. Safety liabilities keep their
datasource, literature and URL, and no record is not evidence of safety.
Termination reasons come from Open Targets clinical reports (ClinicalTrials.gov
is not queried directly), are quoted exactly, and `reason_recorded` is false when
none exists. Baseline expression is grouped by datasource, datatype and unit and
never merged across groups; expression is not toxicity. The integration step
lists safety events, terminations and expression side by side and matches tissues
by tissue id only, without drawing a risk conclusion.

The target-translation layer rule is still provisional and awaits research-team approval.

`compile_manifest` now fills `inputs` from `depends_on`: one reference per upstream step, pointing at its first declared output. The staged Planner output for `pdac_known_targets` compiles and runs end to end through `run_plan` (six steps, all `success`). Replaying older saved plans with derived `inputs` compiled 7 and refused 7; every refusal came from existing plan checks (unknown legacy operation names, ranking metrics no upstream step produces), none from `inputs`. Only one acceptance case has been run end to end so far.

The full suite passes 367 tests with no failures.
## P1: slot planner (2026-11-19)

P1 (slow, unstable Plans with wrong dependencies) is addressed by splitting
planning in two. The model fills only a small table: entities and their types,
the path of entity types (disease → target), and conditions the question states
(ranking, checks, evidence). `slot_planner.py` assembles the `QueryManifestV2`
from `OPERATION_TABLE`: one resolve step per entity, one table lookup per hop,
and step IDs, `depends_on`, inputs, outputs, sources and safeguards filled from
the table. Plan size equals resolves + hops + stated conditions.

Table changes: each operation can carry a `path_role` (resolve, hop, attribute,
rank, check) and `default_sources`; derived views `RESOLVE_INDEX`, `HOP_INDEX`,
`DEFAULT_HOPS`, `ATTRIBUTE_INDEX`, `RANK_INDEX`, `CHECK_INDEX` are the hop
index. `retrieve_associated_diseases` now requires the same association
safeguards as `discover_targets`. `retrieve_target_drugs` declares
`target_variant` and `retrieve_approved_indications` declares `approval_status`
as supported filters; the adapters do not yet apply either filter (variant
results stay gene-level with `variant_context`, and `check_indication`
classifies approval stages). The grounding rule accepts "KRAS G12D" when the
question writes "KRAS G12C／G12D".

Acceptance compares the table with `expected_slots`, the question set's own
labels, added for the four category-1 cases. The answer-sheet change to
`pdac_known_targets` (single hop) is in the fixture; the former layered case
lives in `tests/fixtures/layered_targets_test_case.json` and the seven tests that
exercise it now read that file. Automated regression: 394 tests passed.

First live comparison, NIM `nvidia/nemotron-3.5-super-vl-120b-a12b`, one run per
question, Plan-only, no retrieval
(`outputs/plans/slot_vs_plan_query_cat1_v1/summary.json`):

| Question | plan-query-slots | plan-query |
| --- | --- | --- |
| pdac_known_targets | 5.7 s, 1 call, 2 steps, correct | 101.0 s, 3 calls, 6 steps; passes rubric and rules but the executor refuses it |
| kras_associated_diseases | 12.6 s, 2 calls, 5 steps, correct | 54.6 s, 2 calls, 4 steps, correct |
| kras_variant_drugs | 6.1 s, 1 call, 3 steps, correct | 226.4 s, 3 calls, failed (no `group_by_variant`; repairs rejected) |
| olaparib_targets_indications | 6.3 s, 1 call, 5 steps, correct | 54.3 s, 1 call, 5 steps, correct |

Total 30.8 s versus 436.4 s. The one slot retry (KRAS diseases) was the model
omitting 胰臟癌 from entities; Python named the row and the second call fixed it.
Limits: one run per question, so stability is not shown; `kras_associated_diseases`
is an internal holdout but was visible while the table and labels were designed,
so it is not a blind holdout result. Two-hop, comparison, aggregation and safety
questions are not covered yet; threshold filters are rejected by the table until
they are added.

### Two-hop: drug repurposing (2026-11-19)

The table now has a `combine` role. `join_disease_target_drug` is the
`join_path` over disease → target → drug (fixed filter `existing_drug`,
aggregation `disease_target_drug_join`, safeguard
`association_does_not_imply_efficacy`); `rank_candidates` ranks drug rows. The
small table gains `combine` and entity `aliases` (胰臟癌 … PDAC is one entity).
A ranking is refused when the ranked rows do not carry the metric, e.g. drugs
ranked by target association without the join.

Live run (`outputs/plans/slot_vs_plan_query_repurposing_v1`): the slot planner
filled the table exactly as labelled in one call (6.9 s) and assembled a 4-step
Plan that passes operation rules and compiles. Category 1 still passed 4/4, each
in one call, after the prompt change. `plan-query` failed after 4 calls and
116.0 s.

Pending decision, not a planner defect: the answer sheet requires ranking by
`target_association_and_drug_maturity`, which is not a registered metric and
cannot be computed (drug stage is text). Neither planner can pass both the
rubric and the operation rules: `plan-query` attempt 3 passed the rubric by
using that name and was blocked by the rules; attempt 4 passed the rules and
failed the rubric. The question does not ask for ordering, so the repurposing
labels contain no ranking.

### Two-hop: shared targets (2026-11-19)

`intersect_targets` is the `intersect` combine over disease → target paths
(aggregation `target_set_intersection`), and the table always appends
`compare_association_evidence` after it (aggregation
`report_scores_per_disease`, safeguard `score_not_comparable_without_context`,
no combined score). Same-shape paths from different named entities are merged
into one `resolve_diseases` + `discover_targets_per_disease` step, from the
table's `many` resolver and per-entity hop. This is an executor requirement,
not only an answer-sheet preference: `intersect_targets` reads `by_disease`
from one step, and two separate `discover_targets` steps would overwrite each
other's `target_candidates` on the board. Same-shape multi-hop paths are refused
until a per-entity chain exists.

Live checks (`outputs/plans/slot_vs_plan_query_shared_targets_v1`,
`slot_prompt_fix_check_v1`, `slot_prompt_fix_check_v2`): the slot planner's
shared-target Plan passes the full answer sheet, operation rules and the
executor compile; `plan-query` also passed, in 112.7 s and 2 calls. The first
slot run needed a fix-up because the prompt displayed the combine kind as
"intersect over disease -> target" and the model copied it; the display now
separates the kind name. A single object written where a list belongs is now
wrapped and recorded in `normalizations`. After both fixes, three runs each of
shared targets and repurposing all filled the table as labelled in one call
(shared targets 4.2–5.0 s; repurposing 27.9–47.4 s). Repurposing time varies with
the hosted model's hidden reasoning (952 to 7,043 output tokens for the same
254-character answer). Category 1 still passed 4/4 in one call each. Automated
regression: 409 tests passed.

### All 18 questions (2026-11-20)

The slot table now covers every question category. New table roles:
attribute rows (`retrieve_mechanisms`, `retrieve_tractability`,
`retrieve_evidence_by_type`, `retrieve_safety_evidence` with its table
follow-up `retrieve_trial_terminations`, `retrieve_normal_tissue_expression`),
the `filter_targets` filter step with `FILTER_RULES` for stated thresholds, and
named analyses (`compare_evidence_types`, `rank_datasource_contributions`,
`compare_targets`, `filter_supported_without_clinical_drug`,
`filter_phase2_not_approved_for_disease`, `rank_opportunities`,
`compare_disease_rates`, `integrate_safety_and_expression`). The program adds
each analysis's prerequisites from the contracts, and also the evidence its
default metric is registered against when that evidence is not upstream yet.
Context entities (a family, pathway or tissue group that only scopes the
question) are recorded in the Plan and never resolved. Metric registry
additions: `datasource_contribution` → `datasource_evidence`,
`max_genetic_somatic_score` → `genetic_somatic_evidence`.

Coverage of the 18 questions:
- 15 labelled questions assemble from their labels into Plans that pass the
  operation rules and compile. Seven also pass the full answer sheet. The other
  eight differ from the answer sheet only in ways recorded in
  `ANSWER_SHEET_GAPS` (`tests/test_slot_planner.py`): undefined filter or
  ranking names such as `genetic_evidence_strength` and `clinical_maturity`,
  and sources the executor does not query (`europe_pmc`, `clinicaltrials_gov`).
- `pdac_first_in_class_opportunity` is labelled but blocked: the question says
  "strong" with no number, and `filter_first_in_class_candidates` needs a
  stated `max_genetic_somatic_score` threshold. With a number the same table
  assembles and compiles.
- `pdac_clinical_mechanism_distribution` and `pdac_withdrawn_terminated_drugs`
  are not labelled: the executor cannot run their chains yet (interventions →
  mechanisms; negative publications need resolved targets or drugs).

Model call: on NIM the slot planner binds `reasoning_effort="low"`
(`SLOT_PLANNER_REASONING_EFFORT=default` turns it off). Disabling thinking
entirely was about 1 s per call but misread the questions, so it is not used.

Live run, NIM `nvidia/nemotron-3.5-super-vl-120b-a12b`
(`outputs/plans/slot_all18_v1`, `outputs/plans/plan_query_new12_v1`):
- Slot planner, all 18: 361 s in total, median 15.4 s, range 4.4–45.0 s; 16
  questions in one call, 2 after one fix-up (validation caught a missing path
  and an unreachable filter). Time follows hidden reasoning length (552–6,288
  output tokens).
- Reading: 12 of 16 labelled tables matched the labels exactly. Three
  mismatches assemble the same Plan as the labels (an omitted context entity,
  a redundant `evidence_by_type` row, a two-hop path written as one hop that
  the contracts complete). One changed the Plan: for CLDN18.2 the model wrote
  `evidence_by_type` and no `evidence_type` filter for the three named types.
  That table exposed the assembler gap above (the analysis metric's evidence
  was missing, so the Plan failed the operation rules); after the fix it
  assembles an executable Plan that compares all seven types instead of the
  three named.
- `plan-query` on the 12 questions not compared before: 3,340 s in total,
  median 234.7 s, up to 658 s; 1 of 12 passed (`pdac_drugs_other_cancers`), 7
  of 12 final Plans pass the operation rules and compile.

Automated regression: 433 tests passed.

### Entity lookup before assembly (2026-11-20)

The table now carries an `english_name` per entity, and the slot planner
searches Open Targets for every named disease, target and drug before
assembling. The label comparison ignores `english_name`.

- Rule: an entity is verified only when exactly one search hit has the searched
  name, which is the rule `resolve_entity` applies at execution. A verified ID
  goes into the Plan entity (`entity_id`, `canonical_name`,
  `resolution_status: verified`), so execution resolves by ID. A gene with
  variants keeps the gene's ID; the variant resolver splits the variant as
  before.
- Names searched: `english_name`, then the mention and aliases when written in
  Latin letters. Chinese names are not sent, because the search is English.
- Verify only. Nothing goes back to the model. An entity without an exact
  name stays unresolved, as before, and `lookup_warnings` says why. The
  reasons are: no exact name (closest hits listed), a name found only under
  another type, several hits sharing one name, or a failed search (the lookup
  is then skipped). The lookup runs once, on the accepted table.
- The first version sent near hits back to the model in the fix-up call. The
  live run below showed this moved 胰臟癌 onto three different diseases, so it
  was removed.
- `SLOT_ENTITY_LOOKUP=off` turns the lookup off. It is off by default when an
  agent is injected, so the tests make no network calls.

Why: execution resolves names by exact match. A live search of the 11 named
entities in the labelled tables found that only KRAS, Olaparib and erlotinib
resolve from the question's own words:
- 胰臟癌, 非小細胞肺癌, 肺癌 and CLDN18.2 return nothing;
- PDAC, SHP2 and FAK return other names first (pancreatic ductal
  adenocarcinoma, PTPN11, PTK2).

Live lookup timings, run against Open Targets with hand-written English names
and no model:
- right names: 1–3 s per table (CLDN18.2 → CLDN18, SHP2 → PTPN11, FAK → PTK2
  all verified);
- "non-small cell lung cancer" (Open Targets: "non-small cell lung carcinoma"):
  about 5 s and a fix-up call.

Live run of the first version, which sent near hits back
(`outputs/plans/slot_lookup_all18_v1`, same NIM model, all 18 questions),
compared with `slot_all18_v1`:
- Names: the model wrote exact Open Targets names for every target and drug,
  including the aliases (SHP2 → PTPN11, FAK → PTK2, CLDN18.2 → CLDN18), and for
  NSCLC and lung cancer after a fix-up. 16 of 18 tables ended with every named
  entity verified.
- Disease scope drifted for 胰臟癌. The model wrote "pancreatic carcinoma" or
  "pancreatic cancer", neither an Open Targets name. On the fix-up it took a
  near hit from the returned list, and the closest hits did not include PDAC:
  - exocrine pancreatic carcinoma in 10 questions;
  - pancreatic neoplasm, which includes benign tumours, in 2;
  - pancreatic ductal adenocarcinoma only in the 3 questions that write PDAC.

  The question set means PDAC, so near hits are no longer returned. A
  reviewed table of disease names (e.g. 胰臟癌 → PDAC) would resolve these,
  but what 胰臟癌 covers needs a person's decision.
- Speed: 361 s → 937 s in total, median 15.4 s → 39.7 s.
  - First calls took 329 s → 639 s, with output tokens 40.5k → 67.9k. This is
    one run, so prompt effect and NIM variance are not separated.
  - Fix-ups went from 2 to 14 (32 s → 190 s); 11 were lookup problems, 9 of
    them on 胰臟癌.
  - The lookups took 108 s in total.
- Labels: 12 of 16 matched, as before, but not the same 12.
  `compare_kras_cldn182_pdac` now matches. `pdac_drug_repurposing` now misses
  its `join_path`, which is unrelated to the lookup.
- Executable: 17 of 18 pass the operation rules and compile. The exception is
  first-in-class, which is blocked as before.

Live run of the verify-only version (`outputs/plans/slot_verify_all18_v1`,
same NIM model, all 18 questions):

| | no lookup (`slot_all18_v1`) | near hits returned | verify only |
|---|---|---|---|
| total / median | 361 s / 15.4 s | 937 s / 39.7 s | 635 s / 21.1 s |
| first calls / output tokens | 329 s / 40.5k | 639 s / 67.9k | 580 s / 67.1k |
| questions with a fix-up | 2 | 14 | 3 |
| lookup time | — | 108 s | 18 s |
| tables matching labels | 12/16 | 12/16 | 12/16 |
| pass rules and compile | 16/18 | 17/18 | 17/18 |
| entities with an ID | — | 27/29 (胰臟癌 drifted) | 16/29 |

- Verified: every target and drug, including the aliases (KRAS, CLDN18.2 →
  CLDN18, SHP2 → PTPN11, FAK → PTK2, olaparib, erlotinib). Also verified:
  PDAC where the question writes it, and 肺癌 → lung carcinoma.
- Unresolved: 胰臟癌 in 12 questions, which the model writes as "pancreatic
  carcinoma" or "pancreatic cancer", and 非小細胞肺癌 once ("non-small cell lung
  cancer"). Open Targets search finds no hit for "胰臟癌", so these questions
  still stop at the resolve step in execution, as they did before the lookup.
  A reviewed disease-name table would settle them, but what 胰臟癌 covers needs
  a person's decision.
- Cost: the lookup itself is about 1 s per question. Both runs with
  `english_name` in the prompt used about 66% more output tokens on the first
  call than the run without it. That is most of the extra time: the median went
  from 15.4 s to 21.1 s.
- The fix-ups were the usual validation catches: a filter or evidence row on
  association rows that no path reaches.
- Label mismatches: CLDN18.2 (filter vs evidence), Phase 2 (path stops at
  targets), KRAS vs CLDN18.2 (compare_evidence_types instead of
  compare_targets) and SHP2/FAK (context entities left out). These are
  reading errors that also showed up in the earlier runs; none comes from the
  lookup.
- The fourth row went from 16 to 17 because the CLDN18.2 assembler fix came
  after `slot_all18_v1`, not because of the lookup.

Automated regression: 443 tests passed.

### Review of the acceptance set (2026-11-22)

An external reviewer checked the set's medical and biological premises, in two
rounds. The set is now v1.1. Its file has a top-level `version` and a
`data_snapshot` (Open Targets 26.09, query date 2026-11-22).
`tests/fixtures/planner_acceptance_cases.CHANGELOG.md` lists:
- every change, with the reason for the one holdout change;
- the definitions decided but not yet built;
- the time-sensitive facts (daraxonrasib approval);
- the open decisions.

Changes to the set (facts and definitions only):
- `pdac_known_targets`: the question text now matches its intent.
- `pdac_clinical_mechanism_distribution`: ADC is no longer filed under
  immunotherapy. The categories still overlap, which is open.
- `pdac_phase2_not_approved` (holdout): now requires
  `database_approval_requires_official_confirmation`. The approval-filter
  contract now adds it.
- `pdac_score_tractability_filter`: the answer sheet and the label both use
  `overall_association_score` and `small_molecule_pocket`. Scoring-side aliases
  were tried first and then removed, because they quietly narrowed "all small
  molecule tractability" to pockets.
- Both CLDN18.2 questions now require `isoform_resolved_to_gene_level`.

Code changes:
- The pocket filter counts only High- and Med-Quality Pocket buckets
  (`SM_POCKET_LABELS`, `execution/analysis.py`); the old one counted every SM
  bucket.
- Reviewed disease names (`REVIEWED_NAMES`):
  - 胰臟癌 and PDAC → MONDO_0005184, with the scope stated on the resolve step;
  - 肺癌 → MONDO_0008903;
  - 非小細胞肺癌 → MONDO_0005233.
- The planner adds `isoform_resolved_to_gene_level` to any target written as
  `SYMBOL.N`. It reads only the mention, so no lookup is needed.
- `load_acceptance_set_info` reads the set's version and data snapshot, and
  `compare_slot_planner.py` records both in `summary.json`.

Automated regression: 449 tests passed.

Correctness run on set v1.1 (`outputs/plans/slot_v11_all18_v1`, same NIM
model, all 18 questions). The run used the first-round v1.1 code. Its tables
were then rescored offline against the second-round set; the prompt did not
change between the rounds, so the model's tables stand.
- Entity IDs: all 29 named entities resolved, and every ID is the intended one:
  - 胰臟癌 and PDAC → MONDO_0005184 in all 18 questions;
  - 肺癌 → MONDO_0008903, 非小細胞肺癌 → MONDO_0005233;
  - CLDN18.2 → CLDN18, SHP2 → PTPN11, FAK → PTK2;
  - KRAS, olaparib and erlotinib.
- Reading: 12 of 16 tables match the labels. The four misses repeat the
  earlier runs:
  - CLDN18.2: evidence types not written as a filter;
  - KRAS vs CLDN18.2: an extra `evidence_by_type`;
  - Phase 2: the path stops at targets;
  - SHP2/FAK: the context entity 正常組織 is left out.
- Plans: 17 of 18 pass the operation rules and compile. First-in-class is
  blocked by design.
- Answer sheet: 7 of 18 pass it in full, the same 7 as the label tables. For
  the 12 matching tables, the plans have exactly the label plans' known gaps.
  Two misreads add gaps of their own: CLDN18.2 misses the `evidence_type`
  filter, and SHP2/FAK misses the `tissue:正常組織` entity. The other two
  misreads assemble the same plan as their labels.

Audit of the set against Open Targets 26.09 and the ontology decision
(2026-11-22). The full table is in the set's change log.
- 胰臟癌 → PDAC: Open Targets records much on broader terms. The highest PDAC
  association score is 0.529, so "score > 0.7" is empty on the PDAC node. That
  is still open. Olaparib's and erlotinib's approvals sit on pancreatic
  neoplasm.
- Decision: approval checks use the ontology.
  - `classify_indication` now also reports narrower-subtype approvals.
  - A broader approval counts only inside a reviewed scope (`APPROVAL_SCOPES`;
    for PDAC, the pancreatic-neoplasm branch). Approvals on "neoplasm" and
    similar terms are listed as `generic_approvals`.
  - `check_indication` and the Phase 2 filter both use the scope. The Phase 2
    filter used to compare the exact disease ID only.
- Live: olaparib, erlotinib and paclitaxel → `approved_on_broader_term`;
  adagrasib → `studied_not_approved`. Gemcitabine and irinotecan are approved
  for pancreatic cancer, but ChEMBL has them only on "neoplasm", so they also
  come out `studied_not_approved`. Only an official source can settle those.
- An earlier audit note said `check_indication` would answer "not approved"
  for olaparib. It already handled ancestors, so that note was corrected.

Automated regression: 455 tests passed.

Third review round (2026-11-22):
- `pdac_score_tractability_filter` keeps 0.7 and the PDAC node.
  - 0.529 is already PDAC's indirect (default) score; direct scores reach
    0.487.
  - `filter_targets` now returns a `threshold_report` (rows scanned, observed
    range, nearest rows, fetched/total, `threshold_covered_by_fetch`), so the
    empty answer shows its work. Live: 10 of 7,656 fetched, maximum 0.529,
    covered.
- `APPROVAL_SCOPES` splits PDAC's branch into specific and mixed terms.
  "Pancreatic neoplasm" and "malignant pancreatic neoplasm" also hold pNET
  drugs (everolimus, streptozocin), so approvals there come out
  `approved_on_mixed_term` and need official confirmation.
- Salt forms are merged into the parent drug's indications. Gemcitabine's
  approval sits on its hydrochloride, so it now comes out
  `approved_on_broader_term`.
- `formulation_specific_approval` is now on both approval contracts and both
  approval answer sheets. ChEMBL records approvals per molecule, so
  nab-paclitaxel and liposomal irinotecan show up on the plain molecule.

Automated regression: 458 tests passed.

Ranking decision (2026-11-22): the question text decides. Five answer sheets
required a ranking their question does not ask for, and those rankings were
removed:
- `pdac_drug_repurposing` (holdout): the `rank_candidates` step as well;
- `pdac_score_tractability_filter`: the `rank_targets` step as well;
- `pdac_genetic_supported_without_clinical_drug`;
- `pdac_phase2_not_approved` (holdout);
- `pdac_first_in_class_opportunity`: only the named order; its
  `rank_opportunities` step is the label's own analysis.

Full answer-sheet passes went from 7 to 9, for both the label tables and the
v1.1 model tables. The two added are repurposing (holdout) and the score
filter. Results tables must state the set version.

Still open:
- the `evidence_type` filter in `compare_kras_cldn182_pdac`, which the same
  rule would remove; kept for now by decision;
- the missing expression ranking in the SHP2/FAK label.

Automated regression: 458 tests passed.

### Set v1.2 and the executor changes (2026-11-23)

Fourth review round. Details and the effect of each change are in
`tests/fixtures/planner_acceptance_cases.CHANGELOG.md` (v1.2).

Set changes:
- `pdac_drugs_other_cancers`:
  - 「目前用於」 → 「已核准用於」;
  - new `approved_for_index_disease` filter;
  - two approval safeguards added.
- `pdac_clinical_mechanism_distribution`: a priority rule, one category per
  drug, in a new `definitions` field.
- `shp2_fak_safety_expression`:
  - marked `scored: false` with a reason;
  - expression metric fixed: HPA tissue specificity plus GTEx median TPM;
  - both genes are "Low tissue specificity".

Executor changes, in order:
1. Four-state approval answers, from a reviewed openFDA label table
   (`execution/reviewed_labels.py`, 13 rows, product level).
2. Phase 2 means the drug's highest stage in any indication; Phase 1/2 is
   listed apart.
3. Explicit direct or indirect association scores; rankings use direct.
4. Genetic means germline; direction of effect on every genetic row.
5. KRAS variant drugs in three groups, from ChEMBL mechanism records.

After each change the 18 saved plans were run again (`outputs/executions/`).
Answers changed in three questions:
- olaparib: approved with conditions;
- Phase 2: 112 → 109 → 115 kept pairs, same 7 targets;
- KRAS variants: G12C-specific vs RAS-family groups.

Review packet: `tests/fixtures/planner_acceptance_review_packet_v1.6.md` (human sign-off waived in v1.6).
It covers names, the six scope nodes with their approvals, the label rows and
the new definitions, and has room for two reviewers.

Still open:
- sign-off by a named reviewer;
- the executor's mechanism classifier still uses rule v1 (action-type keywords),
  not the new priority rule;
- the SHP2/FAK label needs a slot for the expression ranking;
- answer-level data versions.

Automated regression: 478 tests passed.

Model run on v1.2 (`outputs/plans/slot_v12_all18_v1`, executed in
`outputs/executions/v12_run`). Scored against v1.2, on 17 scored questions:

| | v1.1 run | v1.2 run |
|---|---|---|
| Model table matches the label | 11 | 12 |
| Plan meets the whole answer sheet | 7 | 8 |

New failure: the model put the new approval filter on `association` rows, and
the fix-up dropped it. The validator's message does not say which row type the
filter belongs to.

### Set v1.3: consistency review by four LLM reviewers (2026-11-23)

Four reviewers checked the nine questions whose two halves disagreed: Claude
Opus 5.5 (`claude-opus-5-5`), Sonnet 5.5 (`claude-sonnet-5-5`) and Haiku 5.5
(`claude-haiku-5-5`), and the project's NIM model, NVIDIA Nemotron 3.5 Super
(`nvidia/nemotron-3.5-super-vl-120b-a12b`). They
reviewed independently, then discussed the disputed points in a second round.
Records are in `outputs/reviews/v1.3/`; the changes are in the
changelog (v1.3).

Most defects were in the answer sheets:
- sources no step reads;
- filter names no operation can carry;
- a Phase 2 requirement that contradicted the decided definition.

The first-in-class question now states its threshold (≥ 0.5) and asks for
tractability. Two questions without a label are now unscored, with reasons.

Result: all 18 questions are consistent. The 15 scored ones pass their own
answer sheets from their labels, and the 3 unscored ones state why.

Still open:
- the planner vocabulary extension that would let those three be labelled;
- owner confirmation of the 撤回 definition;
- a signed human review.

Automated regression: 480 tests passed.


### Set v1.4: all 18 answer sheets reviewed against their questions (2026-11-23)

Four new reviewers reviewed every answer sheet from the question text, the
owner's definitions and the operation catalog only, without the labels. They
were the same four models as v1.3: `claude-opus-5-5`, `claude-sonnet-5-5`,
`claude-haiku-5-5` and `nvidia/nemotron-3.5-super-vl-120b-a12b`. A second
round settled the disputed points, and the owner decided the one that split
2–2 (dependency edges: main chain only). Records are in
`outputs/reviews/v1.4/`.

Changes, all in the development set:
- olaparib: resolve 胰臟癌 before the approval check;
- shared targets: the unasked score comparison removed;
- `missing_not_negative` added where an absence is part of the answer (other
  cancers, score filter, shared targets);
- an unneeded score safeguard removed from the genetic question.

No holdout sheet changed; two holdout gaps are flagged in the changelog.

Result: the 15 scored questions pass their own answer sheets from their labels,
and 480 tests passed.

Still open:
- the vocabulary extension for the three unscored questions;
- owner confirmation of the 撤回 definition;
- a signed human review;
- the scorer's substring entity matching.

### Set v1.5: the owner's last decisions on the set (2026-11-23)

- The planner vocabulary is not extended. The three unscored questions stay
  unscored with their reasons.
- `kras_associated_diseases` (holdout) now resolves 胰臟癌 before the
  rank-position check and requires `missing_not_negative`; this is the same
  definition fix as olaparib.
- 「現有藥物」 in the repurposing question is defined: any drug with a
  clinical-stage record for the target, approved drugs included.
- The 撤回 definition is confirmed.

Result: the 15 scored questions pass their own answer sheets, and 480 tests
passed. Remaining work is outside the JSON: the signed human review, executor
gaps and the scorer's entity matching.

### Set v1.6: whole-case review; human sign-off waived (2026-11-24)

The owner waived human sign-off; the assistant decides. The assistant re-checked
the review packet's three tables live: the 13 label rows against openFDA, and
the disease IDs and approval-scope nodes against Open Targets 26.09. Five LLM
reviewers then reviewed every field of every case:
- Claude: Opus 5.5 (`claude-opus-5-5`), Sonnet 5.5 (`claude-sonnet-5-5`) and
  Haiku 5.5 (`claude-haiku-5-5`);
- on NIM: Nemotron 3.5 Super (`nvidia/nemotron-3.5-super-vl-120b-a12b`) and
  Nemotron 3 Ultra (`nvidia/nemotron-3-ultra-550b-a55b`).

Four of them took part in a second round: Opus, Sonnet, Haiku and Nemotron
Ultra. Three more NIM models were tried:
- Kimi K3.1 Pro (`moonshotai/kimi-k3.1-pro`), re-run after a timeout, found only
  the stale text already fixed.
- Mistral Large 4 (`mistralai/mistral-large-4-1t-a52b`) and GLM 5.3 Flash
  (`z-ai/glm-5.3-flash`) returned nothing.

The assistant that decided is Claude Opus 5.5 (`claude-opus-5-5`).

Records are in `outputs/reviews/v1.6/`.

Facts the set had wrong, now corrected:
- **Evidence types.** Open Targets 26.09 has no `known_drug` evidence type: it
  is `clinical`, and germline literature moved to `genetic_literature`. The
  planner's evidence-type list was fixed in `planner_acceptance.py`.
- **Datasource contribution.** It is weighted (europepmc 0.2). For KRAS–PDAC
  the largest contributor is cancer_gene_census, not europepmc.
- **Clinical records.** Open Targets clinical records are multi-source since
  26.03, not ChEMBL-only.

Other changes:
- The other-cancers question now names its two drugs: the label never covered
  every approved drug.
- First-in-class and the score-filter question: tractability may be fetched
  for the candidates only. The scorer now accepts a required edge from any step
  of an operation, not only the first, so a correct plan with two filter steps
  passes.
- Several definitions spell out their readings. Two answers are empty in 26.09:
  no PDAC target is above 0.7, and none has germline evidence.

Result: the 15 scored questions pass their own answer sheets from their labels,
and 482 tests passed.

Remaining, outside the set:
- **Executor:**
  - weighted contribution ranking;
  - reading `genetic_literature`;
  - mechanism rule v1.
- **Scorer:**
  - no check of filter values;
  - substring entity matching.

Model run on v1.6 (`outputs/plans/slot_v16_all18_v1`; slot planner only, NIM
`nvidia/nemotron-3.5-super-vl-120b-a12b`, 2026-11-24):
- **All 18 questions:** 818.5 s in total. Of that, 814.3 s were NIM model
  calls; lookup, assembly and checks took 4.2 s.
- **The 12 questions of the plan-query baseline (`plan_query_new12_v1`):**

| | plan-query (old) | first slot run (`slot_all18_v1`) | v1.6 run |
|---|---|---|---|
| Seconds | 3340.5 | 275.8 | 644.6 |
| Runnable (rules pass and compiles) | 7/12 | 10/12 | 12/12 |

- **15 scored questions:** all runnable; 14/15 pass their answer sheet.
  - 11/15 tables equal the label.
  - Three of the four mismatches still build the label's exact plan: a
    redundant evidence slot, or a shorter path the analysis extends.
  - The only real miss is `cldn182_pdac_evidence_types`. The model left out
    the filter for the three evidence types the question lists.
- **Timing varies from run to run on the same model.** For example, the
  withdrawn/terminated question took 39 s in the first slot run and 143 s now,
  one model call each.

Repeat runs on v1.6 (`outputs/plans/slot_v16_all18_v2`, `slot_v16_all18_v3`).
These used the same code, set and model, and ran one after the other on
2026-11-25:

| | first slot run (11-19) | v1.6 run 1 | run 2 | run 3 |
|---|---|---|---|---|
| All 18 questions, s | 361.0 | 818.5 | 1264.8 | 958.6 |
| 12 baseline questions, s | 275.8 | 644.6 | 1104.2 | 803.0 |
| Runnable, 12 baseline questions | 10/12 | 12/12 | 11/12 | 12/12 |
| Scored 15: answer sheet passed | (older sheets) | 14/15 | 13/15 | 14/15 |
| Scored 15: table equals label | (older labels) | 11/15 | 10/15 | 11/15 |
| Model output tokens, 18 questions | 43,714 | 70,630 | 90,239 | 91,009 |
| Output tokens per second | 121.1 | 86.7 | 71.6 | 95.6 |
| Name lookup, s | none | 4.1 | 4.5 | 6.7 |

- **Results are stable.**
  - The same four tables differ from the label in all three runs:
    - `cldn182_pdac_evidence_types`, the real miss;
    - three tables that build the label's plan.
  - The only other miss is in run 2. `pdac_drugs_other_cancers` gave no
    valid table in two attempts (247 s). The model walked erlotinib and
    olaparib along one path that cannot keep the two drugs apart.
- **Seconds are not stable.**
  - The same code took 819–1265 s for all 18 questions.
  - One question, withdrawn/terminated, took 143, 460 and 110 s, with one
    model call each time.
  - Generation speed across all slot runs since 11-19 ranged from 72 to
    154 tokens/s.
- **Why the 11-19 run was faster: the model now writes far more output.**
  - The 11-19 run wrote 43.7k output tokens. Every slot run since 11-20
    (six runs) wrote 69k–91k, and 15 of the 18 questions write more than
    they did on 11-19.
  - The acceptance JSON is not in the prompt; it only scores the result.
  - The prompt is built from `slot_planner.py` and `planner_acceptance.py`.
    Both changed after 11-19:
    - the `english_name` field and its instructions, added with the name
      lookup;
    - evidence-type values `known_drug` → `clinical`, plus
      `genetic_literature`;
    - the `small_molecule_pocket` filter.
  - Input per model call grew from 2,203 to about 2,400 tokens.
  - The lookup itself runs after the model and takes 4–7 s.
  - Not tested: whether these prompt changes cause the longer reasoning. That
    needs the old and new code run back to back.

#### Faster, steadier slot runs (2026-11-25)

Goal: fewer seconds and less spread on the same NIM model, without losing
accuracy. Changes in `slot_planner.py`, plus one filter text in
`planner_acceptance.py`:
- **Reasoning cap.** The table call sends
  `chat_template_kwargs.reasoning_budget=1000`; `SLOT_PLANNER_REASONING_BUDGET`
  sets another cap, and `default` sends none.
  - NIM honours it: each reply is the budget plus the table.
  - `max_thinking_tokens` and `thinking_budget` are rejected with HTTP 400.
  - Alternating capped and uncapped calls on the same question showed no
    added wait: each call took 7–25 s either way.
- **Assembly failures get a fix-up.** A table that passes the checks can
  still fail assembly (a filter no step on its paths supports). The model now
  gets the reason and the remaining attempts. Before, the run stopped there.
- **Three attempts instead of two:** `run_with_report`, `agent.py
  plan-query-slots` and `compare_slot_planner.py`.
- **Prompt and fix-up messages, all general rules:**
  - `via` also covers named middle entities ("the X drugs A and B");
  - association rows exist only for a path with an end, and a listed row's
    score belongs to that row (targets of a disease → `on_type` target);
  - how strong results are is a ranking, not evidence;
  - a fact about a named start entity is not a filter;
  - `approved_for_index_disease` applies even when the drugs are named.
  - The fix-up messages now say the fix: use `via` for merged starts, which
    rows a filter applies to, and that an analysis name put in `combine` goes
    in `analyses`.

Other settings tried, one run each of the 18 questions:

| Setting | Output tokens | Runnable | Answer sheet |
|---|---|---|---|
| Thinking off (`enable_thinking: false`) | 5,205 | 13/18 | 10/15 |
| `reasoning_effort: none` | 5,157 | 12/18 | 9/15 |
| Cap 1,000 / 2,000 / 4,000 (before the fixes) | 27k / 41k / 50k | 18/18 each | 14 / 13 / 12 of 15 |

Thinking off answers in about 140 tokens, but it misreads too many questions.

Three runs each, one after the other: uncapped (`slot_v16_all18_v1`–`v3`)
against the final version (`slot_v16_cap1000_v3_r1`–`r3`):

| | Uncapped | Final (cap 1000 + fixes) |
|---|---|---|
| All 18 questions, s | 819 / 1265 / 959 (mean 1014) | 751 / 614 / 577 (mean 647) |
| 12 baseline questions, s | 645 / 1104 / 803 | 574 / 425 / 385 |
| Slowest question, s | 143 / 460 / 148 | 102 / 64 / 70 |
| Output tokens | 70k / 90k / 91k | 28k / 24k / 24k |
| Model calls | 21 / 22 / 20 | 26 / 21 / 22 |
| Runnable | 18 / 17 / 18 | 18 / 18 / 18 |
| Scored 15: answer sheet, as scored | 14 / 13 / 14 | 14 / 15 / 14 |
| Scored 15: answer sheet, CLDN18.2 counted as a miss | 14 / 13 / 14 | 13 / 14 / 13 |
| Scored 15: table equals label | 11 / 10 / 11 | 8 / 10 / 9 |

- **Seconds:** the mean is down 36%. The spread across runs went from 446 s
  to 174 s, and no question took more than 102 s.
  - The withdrawn/terminated question went from 110–460 s to 31–64 s.
  - The erlotinib/olaparib question went from 67–247 s to 45–102 s.
- **Accuracy: slightly lower than uncapped, not equal.**
  - Runnable is 18/18 in every run.
  - The capped `cldn182_pdac_evidence_types` passes are false passes. The
    capped tables add an `evidence_by_type` row. Its step carries the fixed
    `evidence_type` filter with all eight types, and the answer sheet checks
    the filter name only. The three types the question asks for are still
    missing, as in the uncapped runs.
  - Counted correctly, the answer sheet passes 40 of 45 runs, against 41 of
    45 uncapped.
  - Scorer limit: `required_filters` checks names only. It cannot be changed
    to ignore filters that keep every value: `compare_kras_cldn182_pdac`
    requires the same `evidence_type` name and legitimately keeps every type
    to compare them. The question-to-table check below catches the CLDN18.2
    reading instead.
  - The label matches less often (8–10 vs 10–11). The extra mismatches pass
    the answer sheet; the tables add an evidence or ranking row that is not
    in the label (`pdac_drug_repurposing`).
  - `pdac_drugs_other_cancers` misses `approved_for_index_disease` and the
    join in 2 of 3 capped runs. Uncapped it failed 1 of 3, with no valid
    table.
  - `pdac_drug_repurposing` adds a mechanism row and a ranking the question
    does not ask for in all 3 capped runs. The answer sheet still passes.
- **What is left is NIM's wait per call.** At about 1,100 tokens a call
  takes 8–35 s, so time now follows the number of calls.
  - Fix-ups are the remaining lever. `kras_associated_diseases` still adds
    `evidence_by_type` on its first attempt in most runs.
  - Intermediate runs: `slot_v16_cap1000_r1`–`r3` (cap only, 404–618 s,
    runnable 15–17/18), `slot_v16_cap1000_fix_r1`–`r3` and
    `slot_v16_cap1000_v2_r1`–`r3`.
- Tests: 484 passed.

#### Question-to-table check against misreadings (2026-11-25)

A table can be well formed and still read the question wrongly. Before this
check, such a table assembled and ran, and nothing downstream noticed.
`question_grounding_problems` in `slot_planner.py` now runs with the table
checks:
- **Additions are refused.**
  - Every filter, ranking and extra fact needs its topic word in the
    question.
  - Every threshold must be written in the question with the same comparison.
- **Omissions are refused.** These must be in the table:
  - a stated threshold (`> 0.7`, `≥ 0.5`);
  - 「已核准用於」 → `approved_for_index_disease`;
  - the evidence types the question names, when the table compares evidence
    types;
  - a side-by-side analysis (meaning 並列比較) when the question says 比較.
- **Links are kept.** A path of two or more hops that no analysis uses must
  be joined.
- **The plan's own operation rules are checked inside the fix-up loop.** In
  one live run, a fix-up wrote CLDN18.2 as mention `CLDN18` with variant
  `18.2`. The plan was refused only after the last attempt.

The model is told each problem and gets up to three attempts. None of the 16
labels triggers a problem. Run over every earlier model table, the check
flagged none of the tables that equal their label, and it caught the known
misreadings:
- CLDN18.2 types: 14 of 15;
- missing 「已核准用於」: 6 of 6;
- unasked repurposing extras: 9 of 10;
- the compare question without a side-by-side analysis;
- the erlotinib/olaparib path without its join.

Answer-sheet limit found on the way: `required_filters` checks names only.
`compare_kras_cldn182_pdac` legitimately keeps every evidence type under the
same name, so the scorer was left as it is; the check above covers CLDN18.2.

Three runs per version. A plan is counted as correct when it passes the
answer sheet; for CLDN18.2, only when its `evidence_type` filter is exactly
the three named types:

| Version | Correct (45) | Silently wrong | Visible failure | 18 questions, s | 12 baseline questions, s | Slowest, s |
|---|---|---|---|---|---|---|
| Uncapped | 41 | 3 | 1 | 819 / 1265 / 959 | 645 / 1104 / 803 | 143 / 460 / 148 |
| Cap 1000 + fixes | 40 | 5 | 0 | 751 / 614 / 577 | 574 / 425 / 385 | 102 / 64 / 70 |
| + question check (first) | 40 | 2 | 3 | 276 / 272 / 253 | 195 / 199 / 179 | — |
| + compare and join rules | 44 | 0 | 1 | 297 / 315 / 306 | 194 / 205 / 218 | 33 / 29 / 49 |
| + plan rules in the fix-up (final) | **45** | **0** | **0** | 270 / 281 / 251 | 177 / 165 / 178 | 30 / 29 / 27 |

The final runs are `outputs/plans/slot_v16_grounded3_r1`–`r3`.
- In run 3, NIM returned `OpenAIConnectionError` for two unscored questions.
  They were rerun into `slot_v16_grounded3_r3b` and copied in.
- Every plan was runnable, 12/12 of the baseline questions in each run.
- The table equals the label in 33 of 45. The other 12 differ only in wording
  the answer sheet accepts: phase 2, first-in-class and the compare question.

Read these numbers with care:
- **NIM speed.** Since the check was added, NIM has generated at
  86–112 tokens/s, against 37–42 in the cap-only runs. Much of the drop in
  seconds is NIM, not the code. The check itself adds fix-up calls: 23–27
  calls per run, against 20–22 uncapped.
- **The rules were written while looking at these 18 questions, holdouts
  included.** 45/45 on the same questions is not an unbiased measure. New
  questions are needed for that.
- **The rules match words.** A new phrasing (核可 for 核准, a threshold
  written in words) is not caught. A topic word that is missing from the list
  sends a correct table back for a fix-up.
- **What holds by construction:**
  - answers come from database queries, and no model writes facts into them;
  - entity IDs come only from exact-name lookups;
  - steps come from the operation table;
  - the model only reads the question, and the check above covers that
    reading for the condition types it lists.
- Tests: 507 passed.


#### Weighted contribution in the executor (2026-11-25)

"Which datasource contributes most" and "which evidence type does the
association mainly come from" are now answered by contribution to the
association score, as question set v1.6 defines. Before, they were answered
by raw score. Details and live checks are in
`tests/fixtures/planner_acceptance_cases.CHANGELOG.md` ("v1.6 corrections").
- **Weights.** `query_opentargets.ASSOCIATION_DATASOURCE_WEIGHTS`:
  europepmc, expression_atlas and impc 0.2; cancer_biomarkers 0.5; others 1.
  With them the harmonic sum reproduces the API score exactly (110
  associations).
- **`rank_datasource_contributions`.** It ranks by weight × score. It used to
  fail at execution (`metric not available in data: datasource_score`).
  Live KRAS–PDAC: cancer_gene_census first, not europepmc.
- **`compare_evidence_types`.** It ranks by each type's share of the score,
  and it uses the narrowest evidence_type filter. Live CLDN18.2: literature,
  over the three named types only. KRAS: somatic mutation, where the raw
  scores said literature.
- **Datasource → type mapping.** 26.09 returns none, so a checked mapping is
  used (`ASSOCIATION_DATASOURCE_TYPES_2609`). `SOMATIC_DATASOURCES` drops
  cancer_biomarkers, which is `affected_pathway`.
- **Still open:**
  - the direct score is not reported;
  - `genetic_literature` is not read by the genetic adapters;
  - mechanism rule v1;
  - targets are capped at the top 10 per disease.
- Tests: 514 passed.

#### Names looked up before the table (2026-11-26)

The 2026-11-20 suggestion was to look the question's names up first and give
the model what was found, so it plans with that knowledge. Both earlier
lookups ran after the table: the 11-20 version sent near hits back in a
fix-up, and the current one only verifies IDs. This version looked up first.
It was tried behind a switch and then removed (see the end of this section).
- One extra model call lists the question's diseases,
  targets and drugs with English names. Names not written in the question are
  dropped.
- The program looks them up with the same rule as the check after the table
  (reviewed names first, then exact-name search) and adds a note to the table
  call: verified names with ID and scope; for the rest "not verified" and the
  closest hits, with an instruction not to copy one. Fix-ups keep the note.
- The lookup after the table still decided every ID. Searches were cached per
  run, so a name was searched once.

Three runs of all 18 questions (`slot_v16_prelookup_r1`–`r3`) against the
current version (`slot_v16_grounded3_r1`–`r3`), same NIM model:

| | Current | Names looked up first |
|---|---|---|
| Correct (15 scored × 3) | 45 | 44 |
| Silently wrong | 0 | 1 |
| Table equals label | 33 | 35 |
| 18 questions, s | 270 / 281 / 251 | 407 / 320 / 416 |
| 12 baseline questions, s | 177 / 165 / 178 | 265 / 207 / 303 |
| Name step, s | — | 122 / 115 / 134 |
| Table attempts | 25 / 23 / 25 | 28 / 24 / 27 |
| Runnable | 18 / 18 / 18 | 18 / 18 / 18 |

- No accuracy gain here. Every ID was already right with the current version
  (29/29), and the remaining errors were reading errors, not name errors.
  Fix-ups did not drop.
- About 7 s more per question: one extra call.
- The note steers which entities go into the table:
  - run 2, `kinase_drug_coverage_pdac_vs_lung`: the note listed only the two
    diseases, and the table left out the context entity 「kinase 家族」. The
    plan ran but failed the answer sheet (silently wrong);
  - runs 1 and 3, `shp2_fak_safety_expression` (unscored): KRAS, written only
    inside 「KRAS pathway」, became a named entity.
- Not tested: questions with names outside the reviewed table, where a
  lookup before the table could matter most. The 18 questions cannot show it.
- Removed at the owner's request (2026-11-26): the code, its tests and the
  `compare_slot_planner.py` fields are gone; the planner is as in
  "Question-to-table check against misreadings". The run outputs stay in
  `outputs/plans/slot_v16_prelookup_r1`–`r3` and `slot_prelookup_smoke`.
- Tests: 514 passed after the removal.

#### One name rule, no reviewed names (2026-11-27)

The owner asked for no per-name exceptions. The reviewed disease-name table
(`REVIEWED_NAMES`, four names) is removed. One rule now resolves every
disease, target and drug, in the planner's lookup and at execution
(`query_opentargets.exact_name_matches`, used by `resolve_entity` and the
slot lookup):
- a search hit whose name is the searched English name; if none, a hit that
  lists it as an exact synonym (`candidate_synonyms`: disease ontology exact
  synonyms; target symbol and name synonyms; drug synonyms and trade names,
  fetched only when no hit carries the name itself);
- taken only when exactly one hit matches; otherwise the entity stays
  unresolved, as before.
- The lookup reports `matched_on` (name or synonym). The plan no longer
  states a 胰臟癌 = PDAC scope.
- Question set v1.7 (`tests/fixtures/planner_acceptance_cases.CHANGELOG.md`):
  the definitions that fixed 胰臟癌 to PDAC now follow the rule, and the facts
  on the node 胰臟癌 now reaches were rechecked live.
- Tests: 515 passed.

Three runs of all 18 questions (`slot_v17_namerule_r1`–`r3`) against the
previous version (`slot_v16_grounded3_r1`–`r3`):

| | Reviewed names | One name rule |
|---|---|---|
| Correct (15 scored × 3) | 45 | 43 |
| Silently wrong / visible failure | 0 / 0 | 1 / 1 |
| 18 questions, s | 270 / 281 / 251 | 252 / 243 / 254 |
| 12 baseline questions, s | 177 / 165 / 178 | 181 / 177 / 178 |
| Names with a verified ID | 87/87 | 72/84 |

- The two misses (run 2) are reading errors, not lookups: the lookup runs
  after the table and nothing from it goes back to the model.
  `cldn182_pdac_evidence_types` lost the CLDN18.2 entity, and
  `pdac_drugs_other_cancers` found no valid table in three attempts (both
  have failed this way in earlier versions).
- Where names land: 胰臟癌 → MONDO_0005192 exocrine pancreatic carcinoma in
  25 of 38 lookups, unresolved (several hits share "pancreatic cancer") in
  12, PDAC in 1. 肺癌 → MONDO_0005138 lung carcinoma. PDAC, 非小細胞肺癌,
  KRAS, CLDN18.2 (→ CLDN18), SHP2 (→ PTPN11), FAK (→ PTK2), olaparib and
  erlotinib are verified every time.
- An unresolved 胰臟癌 stops execution at its resolve step: about one run in
  three for those questions.
- Executed live: the score-and-pocket plan with 胰臟癌 → MONDO_0005192 returns
  TP53, PALB2, SMAD4 and STK11, the four the v1.7 recheck found. The step is
  `partial_truncated` because discovery takes the top 10 targets.
- Still PDAC-specific: the executor's approval scope (`APPROVAL_SCOPES`).
- The `python -m execution` report printer expects ranked rows and fails
  with `KeyError: 'ranked_position'` on a plan that ends in a filter. The
  run itself completes.

#### Every operation labelled; clinical trials as a path type (2026-11-27)

The 11.20 point "some operations have no start or end" meant that 20 of the
64 operations had no `path_role`, so no table could reach them (11 were never
used; 9 only as automatic prerequisites). Now every operation has one:
- `clinical_trial` (「臨床」 in the table) is an entity and row type. Hops:
  disease → clinical_trial (`retrieve_clinical_trials`) and
  clinical_trial → drug (`retrieve_interventions`).
- Attributes: trial status and stop reason; drug mechanism and modality,
  clinical stage; target genetic evidence, genetic and somatic evidence,
  terminated trials, negative publications; association datasource scores
  and datasource evidence.
- Tools work on rows, so they have no start or end, only the row type:
  - new kinds `classify` (rule on a row type: mechanism_category,
    termination_reason, kinase_family, evidence_layer) and `count` (rows per
    field; the groups are rows of `object_type`: drug categories are mechanism
    rows, so a ranking can order them);
  - `rank_mechanism_categories` ranks mechanism rows by `category_count`;
  - `normalize_comparison_dimensions` is a follow-up the table adds.
- The small table gains `classify` and `count`, and paths may walk through
  `clinical_trial`. The prompt lists them from the table.
- Wording check: a clinical_trial path or trial evidence needs a trial word in
  the question (臨床, 試驗, 終止, 撤回 …); classify and count need their topic.
- Contracts for the trial chain and the tools (`requires`/`provides`), so
  prerequisites are added from the table. `retrieve_mechanisms_and_modalities`
  requires a resolved drug or target-drug records: trial interventions carry
  drug names only, so "trial drugs → mechanisms" is refused at compile time
  until those names are resolved to IDs (executor gap).
- Tests: 521 passed. New: every operation has a label; a trial path needs
  trial wording; the stopped-trials table assembles from general tools and
  compiles; the mechanism-distribution table assembles and is refused for the
  gap above; no labelled question's plan has a trial step.
- Executed live: disease → clinical_trial → status and stop reason → classify
  termination reason → count by drug program ran end to end (12 terminated
  records, 13 programs). The trials are those registered for the disease, not
  for drugs on its targets, which is what the withdrawn/terminated question
  asks; and 胰臟癌 reached exocrine pancreatic carcinoma, so non-oncology
  trials (pancrelipase) appear.

Three runs of all 18 questions (`slot_v17_labels_r1`–`r3`) against the name
rule runs (`slot_v17_namerule_r1`–`r3`):

| | Name rule | Every operation labelled |
|---|---|---|
| Correct (15 scored × 3) | 43 | 43 |
| Silently wrong / visible failure | 1 / 1 | 1 / 1 |
| 18 questions, s | 252 / 243 / 254 | 299 / 262 / 386 |
| 12 baseline questions, s | 181 / 177 / 178 | 214 / 195 / 305 |
| Runnable | 18 / 17 / 18 | 17 / 17 / 16 |

- The misses are reading errors seen before: `pdac_drugs_other_cancers`
  without `cancer_only` (run 1) and `compare_kras_cldn182_pdac` with no valid
  table in three attempts (run 3).
- Trial steps appear only in `pdac_clinical_mechanism_distribution`
  (unscored), in runs 1 and 3: disease → clinical_trial → drug, classify by
  mechanism_category, count, ranked. Both were refused at compile for the
  executor gap; run 2 gave no valid table. No other question's plan has a
  trial step. The withdrawn/terminated question kept its old reading.
- In run 3 `kinase_drug_coverage_pdac_vs_lung` used `classify` kinase_family
  and `count` drug_coverage instead of the named analysis; it still passes the
  answer sheet.
- Slower: the prompt is longer (9.3k characters). Run 3 was the slowest of
  any recent run; NIM speed varies, so part of it may be NIM.
- The question set is unchanged (v1.7); the two trial questions stay unscored.

### P1 closed (2026-12-01)

P1 (slow, unstable Plans with wrong dependencies) is closed. The completion
criteria, the measured values and the known limits are in
`docs/CURRENT_PROBLEMS_AND_SOLUTIONS.md`, problem 4.
- Measured on `slot_v17_labels_r1`–`r3`, the runs recorded for the code in
  `8b4dea6`: 18 questions in 299 / 262 / 386 s against 3,871 s for
  `plan-query`; longest question 45.6 s; no timeouts; no missing dependencies
  in the 45 scored plans; 43 of 45 correct, 1 silently wrong.
- The thresholds record the level reached in these runs. A later change to
  the slot planner meets them on three runs before it is kept.
- Carried forward, not P1: reading errors that still run (phase 2, quality);
  the 胰臟癌 lookup policy (research team); the trial-intervention executor
  gap (problem 1; drug IDs resolved on 2026-12-02, see below).

### Trial interventions resolved to drug IDs (2026-12-02)

`pdac_clinical_mechanism_distribution` (unscored) was planned as disease →
clinical_trial → drug → mechanisms → classify → count since 11-27, and refused
at compile: trial interventions carried drug names only, and the mechanism
step needs drug IDs. The 11-25 plan for it compiled, but only because it
skipped the trials (disease drugs → mechanisms); it failed the answer sheet.
- `retrieve_interventions` (the clinical_trial → drug hop) now resolves its
  DRUG and BIOLOGICAL intervention names with the one name rule: an Open
  Targets drug hit whose name, or else exact synonym, is the name, taken only
  when exactly one drug matches. It adds `drugs` (ID, names, trial count,
  most-used first) and `drug_lookup` (unresolved, not searched, failed) and
  provides `intervention_evidence`. At most 100 names per step
  (`MAX_INTERVENTION_LOOKUPS`), most-used first; the rest are listed and the
  step is `partial_truncated`. A failed lookup makes it `partial_error`.
- `retrieve_mechanisms_and_modalities` accepts `intervention_evidence` after
  `resolved_drug` and `target_drug_evidence`, so every plan that reached it
  before reads the same drugs.
- Unchanged: the slot planner prompt (same text) and the plans assembled from
  all 16 labels. Tests: 526 passed (5 new in
  `tests/test_trial_interventions.py`).

Executed live (`outputs/plans/trial_mechanism_exec_v1`, the plan from
`slot_v17_labels_r1`): all six steps `success`, 421 s.
- 胰臟癌 → MONDO_0005192; 44 trials; 65 drug or biological intervention
  names, 48 resolved, 17 unresolved (placebo, regimens such as "gemcitabine;
  irinotecan; leucovorin; 5-fluorouracil; oxaliplatin", code names such as
  CEND-1 and SGN-CD47M, "liposomal cisplatin").
- 48 drugs classified: inhibition 40, unspecified 6, other 3, activation 1.

The chain runs, but the result does not answer the question yet:
- the executor classifies by `mechanism_category_rules_v1` (action types).
  The question set's `mechanism_priority_v1` (cell therapy, immune
  mechanism, ADC, other antibody, targeted small molecule, chemotherapy; one
  category per drug) is decided but not implemented;
- the `clinical_development` rule is not applied: the plan has no trial
  status filter, and drugs from comparator arms and background chemotherapy
  are counted (only experimental-arm investigational drugs should be);
- salt forms are separate drugs (GEMCITABINE and GEMCITABINE HYDROCHLORIDE);
- the 胰臟癌 node brings supportive-care trials (PANCRELIPASE);
- lookups are sequential: 219 s for 65 names, 180 s for 48 drugs' mechanisms.


### Questions beyond the test set (2026-12-02)

The 18 questions are a test set; real use will bring other diseases, targets
and wording. `tests/fixtures/generalization_questions_v1.json` holds 20
questions drafted by the assistant: 17 keep the shape of a test question and
change the disease, target or drug (breast, colorectal and lung cancer,
melanoma, Alzheimer's, Parkinson's, rheumatoid arthritis, Crohn's, type 2
diabetes; EGFR, BRAF, HER2, ALK, JAK1, TYK2; trastuzumab, osimertinib,
gefitinib), and 3 change only the wording (「已核可」, a threshold in words, an
English question). Their `expected_slots` are the source labels with names
swapped, not reviewed answer sheets. `run_generalization.py` plans them and
executes the plans that compile. One run, NIM, `outputs/plans/generalization_v1`.

Planner:
- 19 of 20 plans pass the operation rules and compile; median 15.7 s per
  question. One call for the BRAF/melanoma question took 543 s (NIM).
- All 31 names resolved to one ID, including HER2 → ERBB2, 阿茲海默症,
  類風濕性關節炎, and English disease names.
- 12 tables equal the swapped label; 5 add rows that do not change the answer.
- `p02_threshold_in_words`, silently wrong: 「高於 0.6」 has no `>` sign, so the
  question check refused the model's correct `gt 0.6` filter three times; the
  last table dropped it and the plan runs without the threshold.
- `p01_approved_worded_differently`, no valid table: 「已核可治療」 is not in the
  approval word list (「已核准用於」 only), and the model's reading drug → target
  → disease has no join operation.
- `g17_jak1_tyk2_safety_expression` leaves out the integrating analysis.

Executor (19 plans): every step ran; no error or refusal. Checked by hand:
- trastuzumab → ERBB2, approved for breast carcinoma (`approved_exact`);
  osimertinib and gefitinib approved for NSCLC, their EGFR paths reach other
  cancers. Non-oncology diseases ran like the others.
- `g13_breast_phase2_not_approved` keeps INAVOLISIB (PIK3CA), approved for a
  breast cancer subgroup, in the answer with `approved_on_broader_term`: its
  approval is recorded on "breast neoplasm". This follows the set's decided
  rule (「尚未核准」 = not confirmed approved in the checked sources; an
  approval only on a broader or mixed term is kept and flagged for official
  confirmation). Whether a broader term confirms approval is decided only
  inside a reviewed scope, and `APPROVAL_SCOPES` (`execution/analysis.py`)
  has one, keyed to MONDO_0005184 (PDAC). 胰臟癌 now resolves to
  MONDO_0005192, so even the PDAC question runs without it: SOTORASIB and
  ADAGRASIB, approved on "neoplasm", are flagged instead of judged not
  approved. A general scope rule is a research-team decision.
- `g03_egfr_variant_drugs`: the ChEMBL call for variant groups failed twice
  (connection dropped; on a second execution, HTTP 500 for one request
  listing 82 drug IDs, likely too many for one call). `variant_error` is recorded but the
  step reports `success`. The 50-drug mechanism cap cut OSIMERTINIB, the
  T790M drug, from the mechanisms.
- `g17`: Open Targets has no safety liability records for JAK1 or TYK2
  (`no_records`, stated as not evidence of safety).
- `g14_t2d_first_in_class`: no candidate among the top 10 targets
  (`no_records`).

### Names looked up first; quality judged by AI comparison (2026-12-05 to 2026-12-11)

The advisor's notes on P1 (2026-12-05):
- Look the question's names up before the slot table is filled. The data lookup stays.
- Judge quality by comparing what two versions produce, with an AI judge.
- Keep the whole set, planning plus execution, near 10 minutes. This budget
  covers the finished pipeline, stages after P1 included, so P1 wall time is
  reported but is not a pass/fail bar for now.

Every fix is one general rule, with no per-question or per-name exception.
Since 2026-12-07 quality is measured only on the advisor's 18 questions,
worded as in the advisor's file (`tests/fixtures/advisor_question_set_v1.json`,
`run_full_set.py --questions advisor`).

`5d9792f` (2026-12-06) holds the name lookup and the shared-name choice. The
changes made after it are listed below.

#### How two versions are compared

- **The two sides.** Lookup is `--names-first on`, the default; no lookup is
  `--names-first off`. Only these two are compared, never a third version.
- **Runs.** Each side runs 3 times with `run_full_set.py --questions advisor`
  (plan, then execute what compiles). The 3 batches run one at a time: six at
  once caused Open Targets "Max retries" failures.
- **Same sources on both sides.** When only the lookup side's code changes,
  the no-lookup side re-executes saved plans from an earlier run, at the same
  time, so both sides meet the same live sources.
- **Blind packets.** `compare_outputs.py --a OFF --b ON --output DIR --seed N`
  shortens each question's executed results and puts the two outputs in one
  packet as Output X and Output Y, in random order. Which is which goes only to
  `key.json`. Identical outputs are marked `same` and are not judged.
- **Judge.** A Claude Opus subagent judges each packet with a fixed prompt. It
  judges in this order:
  1. Was an answer produced?
  2. Are the named entities resolved? A broader or a narrower ontology term is
     equally acceptable, unless it changes whether the result answers the
     question.
  3. Does it answer what was asked?
  4. Is there unasked or misleading content?

  Length is not rewarded. The judge writes `better`, `margin`, `reason`,
  `answers_question` (for each side) and `gaps`. `compare_outputs.py --unblind
  DIR` maps the verdicts back to the two sides.
- **Outages first.** Before a verdict, external failures are counted per side
  (`server error|HTTPError|timed out|Too Many Requests|request failed|Max
  retries` in the execution files). Questions hit by an outage are
  re-executed once the source is back, or held out. ChEMBL returned HTTP 500
  for mechanism and molecule calls on several days.
- **Keep or drop.** The owner decides whether a change is kept. A gain of one
  question or less over 3 runs counts as noise.

#### What the lookup does now

1. **Name call** (`SLOT_NAMES_FIRST`, on). The model lists each named entity,
   with up to 3 English names and the aliases the question writes.
2. **Search.** Each name is searched in Open Targets with the one name rule
   (`resolve_entity`): a hit named exactly that, or else one listing it as an
   exact synonym, taken only when exactly one hit matches.
3. **A disease name several diseases share** (`SLOT_SHARED_NAME_CHOICE`, on;
   `_choose_disease_terms` in `slot_planner.py`). The steps run in this order:
   1. A name the question itself writes that names exactly one disease is
      taken. For example, PDAC gives pancreatic ductal adenocarcinoma.
   2. Candidates, at most 4: the diseases a name names exactly, plus the
      search hits that list a name as a broad synonym
      (`broad_synonym_carriers` in `query_opentargets.py`). For example,
      exocrine pancreatic carcinoma lists "pancreatic cancer" this way.
   3. When the question names a cancer (癌, 惡性, cancer, carcinoma,
      malignan; not 癌前 or precancer), candidates outside MONDO_0004992
      "cancer" in the ontology are left out. Pancreatic neoplasm, for
      example, also covers benign tumours.
   4. A candidate is left out when another holds all of its data the question
      asks about, and more (`_data_profile`, `_less_data`). This follows Pangu
      ("Don't Generate, Discriminate", ACL 2023): the program rules
      candidates out by data, and the model picks only among the rest. The
      data compared:
      - for each named target, the evidence types with a score;
      - when no target is named, how many of the term's top 50 targets have a
        score on each asked evidence type (`fetch_disease_choice(...,
        types=)`);
      - for each named drug, whether it has a record.
   5. If one candidate is left, it is taken without a model call. Otherwise
      the model picks from each candidate's data: its targets, strongest
      targets, drug records, the named targets' scores and evidence types, and
      the named drugs' stages.
4. **Profiles** (`SLOT_ENTITY_PROFILES`, on; `entity_profiles.py`). Short Open
   Targets profiles of each verified entity are added to the table prompt.
   Measured on 2026-12-06, they added nothing over names only. They stay
   because the data lookup stays.

The report shows each choice in `names_first.shared_names`: the candidates,
which ones were left out and why, and which one was taken or chosen.

#### Table checks and assembly, after `5d9792f`

- **Thresholds written in words** (高於, 至少, 以上, above …) count as
  thresholds (`stated_thresholds`). This applies only to numbers below 1, so
  "Phase 2 以上" is not a threshold.
- **Join advice** is given only for a path shape some join exists for
  (`_join_advice`). Ranking advice is given only when a join gives the metric.
- **Required classification.** When the question writes a rule's sort words
  and the table already fetches the records it sorts, the plan must classify
  them (`missing_classify_problems`). Identical steps are reused.
- **Stop words set trial statuses** (`stated_trial_statuses`): 終止 or 中止
  gives TERMINATED, 撤回 gives WITHDRAWN, 暫停 gives SUSPENDED, and 停止 gives
  all three.
- **Ongoing trials.** 臨床開發中, 進行中 and ongoing set the active trial
  statuses (`states_active_trials`, `ACTIVE_TRIAL_STATUSES`) on every step that
  lists trials or a disease's drugs.

#### Executor, after `5d9792f`

- **Genetic support.** A genetic score of 0 is not genetic support.
- **Approval check.** An approval on a broader term without a reviewed scope
  no longer hides an approval on a subtype (`classify_indication`).
- **No 50-drug caps.** Approvals and mechanisms check every drug, and
  per-target fetches run 8 at a time.
- **Score floors.** Each step gets the filters of the later steps that use its
  rows (`StepContext.downstream_filters`). `discover_targets` fetches the top N
  plus every target above the loosest later threshold, on the overall or a
  datatype score, up to `MAX_FLOOR_TARGETS` (500). A target list that feeds
  later steps takes the top 50 (`POOL_TOP_N`); a list that is itself the answer
  keeps 10 (`ANSWER_TOP_N`).
- **Names beside IDs.** `id_names` is added beside bare IDs in step outputs
  (`execution/labels.py`).
- **One drug reader.** Per-drug steps read drugs from the plan through one
  reader (`_drugs_for_step`). Clinical stage groups by target or by disease.
- **Mechanism categories.** `classify_mechanism_categories` runs the set's
  `mechanism_priority_v1`: one category per drug, the first that fits in the
  order cell_therapy > immune_mechanism > adc > other_antibody >
  targeted_small_molecule > chemotherapy, then other and unclassified. It uses
  ChEMBL ATC codes (`get_drug_classes`).
- **Drugs in clinical development.**
  - On the disease path, a disease's drugs are kept only with an
    interventional trial in an active status (`_keep_drugs_in_trials`).
  - On the trial path, interventions used in control arms only go to
    `comparator_only_drugs`.
- **Trial search.** The search adds the disease's Open Targets exact synonyms
  (up to 10). Up to 2000 trials are kept per query (`MAX_TRIALS_PER_QUERY`).
  Intervention names are looked up 8 at a time, up to 2000.

#### Tried and removed

- Counting chemotherapy regimens beside drugs (`regimen_view`, 2026-12-09). It
  brought no measurable gain.
- Adding a side-by-side analysis such as `integrate_safety_and_expression`
  automatically (2026-12-11). It fixed one question, and the whole set
  stayed within noise.

#### Latest full run (2026-12-11)

Over 18 questions × 3 runs (54 pairs), with 0 outage errors and 653 tests
passing:

| | Lookup | No lookup |
|---|---|---|
| Won (clear) | 12 (11) | 1 (0) |
| Ties / identical | 23 / 18 | |
| Answers the question (judged) | 33 of 36 | 23 of 36 |
| Runs stopped at the first step (胰臟癌 not resolved) | 0 | 5 |
| Wall time for 18 questions | 204–300 s | 86–269 s |

- **Losses from a wrong disease term:** 3 before the term rules (2026-12-10),
  0 now. Exocrine pancreatic carcinoma is taken for both CLDN18 questions,
  since only it carries CLDN18's expression data.
- **Most clear wins** are no-lookup runs that fail to resolve 胰臟癌.
- **Planning variance stays.** In 0–2 runs out of 54 per round, a table is
  still filled wrongly: no plan after three attempts, or a path stopped short. The
  question it happens on changes each round.
- **Gaps the judges name on both sides:**
  - The KRAS rank check does not give the named disease's own score and rank.
  - The withdrawn/terminated question checks stopped trials only and ends
    with counts.
  - The pocket-only tractability filter drops KRAS.
  - Chemotherapy combinations are counted drug by drug.

## P2: scientific acceptance (2026-12-17)

P2 in the handoff deck (slide 6) is "科學驗收仍需人工": a correct schema and
plan do not mean the biomedical interpretation is correct. It is split into
three layers. Only the second one measures correctness.

1. **Data coverage** (`scientific_check.py`). It flags answers whose data were
   cut off: an absence claim ("not yet approved") on a cut-off target list
   fails; a ranking or a set calculation (intersection, coverage rate) on
   cut-off data gets a warning; a plain list or a "有沒有" question gets a note.
   In a test, 8 saved plans were run again with the top-N doubled (50 → 100, the
   API maximum). All 4 flagged answers grew (434 → 993 rows on the phase-2
   question); 3 of the 4 unflagged answers stayed the same. One answer was
   missed: `pdac_score_tractability_filter` (101 → 201), where a filter runs on
   a cut-off top-N pool. This layer checks how much data there is, not whether
   the interpretation is right.
2. **Reference answers** (`reference_check.py`,
   `tests/fixtures/reference_answers_v1.json`). Each assertion is checked
   against a source the question does not read, and names that source and how
   independent it is. There are 5 assertions on 3 questions: the PDAC driver
   genes (TCGA, Cancer Cell 2017), the KRAS G12C drugs and their G12C-only
   mechanism (FDA labels), and olaparib's PARP targets and gBRCA-only
   pancreatic approval (FDA label).
   - Runs of 2026-12-07: two interpretation errors in all 9 runs. Olaparib was
     reported as approved for pancreatic cancer with no BRCA condition (the
     question resolved to "pancreatic neoplasm", outside the reviewed label
     rows). Sotorasib and adagrasib were given the mechanism "GTPase KRas
     inhibitor" with no G12C (4 of 9 agreed).
   - Runs of 2026-12-13/15: all 5 assertions agree (40 of 40 checks). One run
     had no check_indication step, so it could not be checked.
3. **Definitions for experts.** Where no reference exists (which disease node a
   question means, what counts as strong evidence, the tractability
   definition), the item is listed in `docs/DECISIONS_REQUIRED.md` and nothing
   is decided here.

`scientific_review_sheet.py` writes one readable page per question (choices,
data used, reported limits) for the expert in layer 3.

### Reference answers for the 18-question set (2026-12-17)

`reference_answers_v1.json` now covers all 18 questions of
`advisor_question_set_v1.json` (Questions_set.rtf):

- 9 questions have 13 assertions from sources the question does not read:
  FDA labels via openFDA, TCGA PDAC (10.1016/j.ccell.2017.07.007), TCGA lung
  adenocarcinoma (10.1038/nature13385) and CLDN18.2 immunohistochemistry in
  PDAC (10.1002/ijc.28400).
- 9 questions have no independent answer. Each one gives its reason
  (`no_reference`), for example that "may be effective" or "first-in-class" is
  a judgement, or that the only source is the one the system already reads.
  These wait for expert definitions.

On the newest runs with the lookup (`fullset31_on_advisor_r1..3`, 2026-12-13),
12 of 13 assertions agree in all 3 runs. One disagrees in all 3:

- `pdac_known_targets` ("目前有哪些已知的治療標的") returns the 10 most associated
  genes (KRAS, TP53, CDKN2A, POLE, POLD1, TOP1, SMAD4, ...). EGFR and PARP1, the
  targets of drugs approved for pancreatic cancer (erlotinib, olaparib), are
  missing. The question asks for therapeutic targets; the plan reads it as
  associated targets.

Without the lookup (`fullset31_off_advisor_r1..3`), more assertions fail
(other cancers, shared drivers, KRAS's pancreatic row), mostly where 胰臟癌
was not resolved.

Two assertions need care when read: the phase-2 check only shows that no
approved drug was wrongly kept (a drug never fetched also agrees), and the
KRAS/CLDN18 comparison checks the contrast itself, because the system names no
leader when one target has no score.

### Therapeutic targets (2026-12-17)

`pdac_known_targets` in the advisor's wording asks for "已知的治療標的". The
owner chose to list both the targets of drugs for the disease and the most
associated targets, so key genes with no drug yet (TP53, CDKN2A, SMAD4) stay.

- `slot_planner.question_grounding_problems`: a question that says 治療標的,
  藥物標的, 治療靶點, 藥物靶點, therapeutic target or drug target needs a path
  disease -> drug -> target and a path disease -> target. Missing either is
  sent back to the model. One general rule; it names no question or entity.
- `retrieve_drug_targets` now takes drugs from any drug list (a disease's
  drugs, trial interventions), not only named drugs.
- A sentence in the prompt with the same rule was tried and removed: it led
  the model to write disease -> drug -> target -> disease on
  `pdac_drug_repurposing`, which failed in 2 of 3 runs.

Three runs of the 18 questions (`p2tt3_on_advisor_r1..3`): all 18 run in every
round; `pdac_known_targets` writes both paths on its second attempt; the
reference check agrees on all 13 assertions in all 3 runs (39 of 39), against
12 of 13 before. Scored answers stay at 11 per round with 0 silently wrong, the
same as `fullset31_on_advisor`. The drug path lists the targets of every drug
recorded for the disease at any stage (about 266 targets), so it is wide.

Open:
- Fixed 2026-12-17: the coverage check now warns when a filter runs on a cut-off pool, even when the truncated flag is false (`filter_vs_cutoff`); `pdac_score_tractability_filter` now gets a warn. Its answer is still only the top 50 tested.
- 9 of the 18 questions have no independent reference and need expert
  definitions.
- Neither check is part of `run_full_set.py` yet.

### Names-first on/off: per-question human review (2026-12-25)

The owner reviewed the two 2026-12-12 18-question runs (`fixcheck32_on_r1`,
`fixcheck32_off_r1`) one question at a time instead of relying only on the
blind AI-judge tally in "Names looked up first; quality judged by AI
comparison" above. For each question, both the lookup-on and lookup-off
output were read directly (entities resolved, step statuses, final step's
result), grouped by what was actually observed:

- **A — identical (6 questions):** `cldn182_pdac_evidence_types`,
  `kras_pdac_datasource_contribution`, `kras_variant_drugs`,
  `pdac_first_in_class_opportunity`, `pdac_known_targets`,
  `shp2_fak_safety_expression`. Both sides resolve to the same entity and the
  same downstream numbers.
- **B — lookup-off fails outright (5 questions):**
  `compare_kras_cldn182_pdac`, `kinase_drug_coverage_pdac_vs_lung`,
  `pdac_drugs_other_cancers`, `pdac_genetic_supported_without_clinical_drug`,
  `pdac_score_tractability_filter`. 胰臟癌 resolves to `ambiguous` with lookup
  off; the first step errors and every later step is `not_executed`.
- **C — both run, but 胰臟癌 resolves to a different MONDO term (7
  questions):** `kras_associated_diseases`, `olaparib_targets_indications`,
  `pdac_nsclc_shared_targets`, `pdac_phase2_not_approved`,
  `pdac_clinical_mechanism_distribution`, `pdac_withdrawn_terminated_drugs`,
  `pdac_drug_repurposing`. Lookup-on mostly resolves to MONDO_0009831
  (malignant pancreatic neoplasm); lookup-off mostly resolves to
  MONDO_0005192 (exocrine pancreatic carcinoma). Three of the seven change the
  actual answer: `pdac_clinical_mechanism_distribution` (top mechanism
  category flips between targeted small molecule and chemotherapy),
  `pdac_withdrawn_terminated_drugs` (2 market withdrawals found vs. 0),
  `pdac_drug_repurposing` (TP53-mediated candidate scores differ by close to
  2x). The other four keep the same qualitative conclusion with different
  exact numbers or stage labels.

Each question was then decided individually by the owner, not by the AI
judge. Result: 10 of 18 favor lookup-on (the 5 group-B questions plus
`olaparib_targets_indications`, `pdac_phase2_not_approved`,
`pdac_clinical_mechanism_distribution`, `pdac_withdrawn_terminated_drugs`,
`pdac_drug_repurposing`), 8 of 18 are ties (the 6 group-A questions plus
`kras_associated_diseases` and `pdac_nsclc_shared_targets`), 0 of 18 favor
lookup-off.

**Decision:** names-first lookup stays on by default (`SLOT_NAMES_FIRST=on`),
confirmed per-question rather than by the AI-judge tally alone.
