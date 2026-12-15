"""Local analysis adapters over trial, literature and evidence records."""

from __future__ import annotations

from execution.labels import collect_names
import time
import re

from execution.analysis import (
    APPROVAL_SCOPES,
    APPROVED_STATES,
    approval_state,
    classify_indication,
)
from execution.common import _resolved_for_step, error_result
from execution.contracts import StepContext, StepResult
from query_opentargets import OpenTargetsError, get_disease_lineage

ROW_KEYS = ("records", "rows", "targets", "items", "trials")


def _rows_of(payload) -> list[dict] | None:
    if isinstance(payload, list):
        rows = payload
    elif isinstance(payload, dict):
        rows = next(
            (payload[key] for key in ROW_KEYS if isinstance(payload.get(key), list)),
            None,
        )
    else:
        return None
    if rows and all(isinstance(row, dict) for row in rows):
        return rows
    return None

def _has_empty_rows(candidate) -> bool:
    """An upstream result whose record list exists but is empty."""
    return isinstance(candidate, dict) and any(
        isinstance(candidate.get(key), list) and not candidate[key] for key in ROW_KEYS
    )


class AggregateCategoryDistributionAdapter:
    """Count records per category for the requested fields."""

    source = "local_analysis"

    def run(self, ctx: StepContext) -> StepResult:
        start = time.monotonic()
        spec = (ctx.aggregation or {}).get("category_distribution") or {}
        metrics = spec.get("metrics")
        if (
            not isinstance(metrics, list)
            or not metrics
            or not all(isinstance(m, str) for m in metrics)
        ):
            return error_result(
                ctx,
                self.source,
                start,
                "aggregate_category_distribution needs "
                "aggregation.category_distribution.metrics (a list of field names)",
            )

        rows = None
        latest_fields: list[str] = []
        for candidate in list(ctx.inputs.values()) + list(reversed(list(ctx.board.values()))):
            found = _rows_of(candidate)
            if not found:
                continue
            if not latest_fields:
                latest_fields = sorted(found[0])
            if all(metric in found[0] for metric in metrics):
                rows = found
                break
        if rows is None and ctx.inputs and all(
            _has_empty_rows(value) for value in ctx.inputs.values()
        ):
            rows = []
        if rows is None:
            return error_result(
                ctx,
                self.source,
                start,
                f"no upstream records contain all of the fields {metrics}; "
                f"fields of the latest upstream records: {latest_fields}",
            )

        total = len(rows)
        distributions: dict[str, list[dict]] = {}
        for metric in metrics:
            counts: dict[str, int] = {}
            for row in rows:
                value = row.get(metric)
                values = value if isinstance(value, list) else [value]
                categories = {
                    "(missing)" if v is None else str(v) for v in values
                } or {"(missing)"}
                for category in categories:
                    counts[category] = counts.get(category, 0) + 1
            distributions[metric] = [
                {
                    "category": category,
                    "category_count": n,
                    "category_fraction": round(n / total, 4),
                }
                for category, n in sorted(counts.items(), key=lambda item: (-item[1], item[0]))
            ]

        return StepResult(
            step_id=ctx.step_id,
            operation=ctx.operation,
            status="success" if total else "no_records",
            source=self.source,
            payload={
                "source_row_count": total,
                "metrics": metrics,
                "distributions": distributions,
                "limitations": [
                    "Counts cover the records of the nearest upstream result that contains "
                    "all requested fields; list-valued fields count each element once, so "
                    "fractions can add up to more than 1.",
                    "A category count describes the retrieved records only; it is not an "
                    "evidence level.",
                ],
            },
            provides=["category_distribution"],
            total_count=total,
            fetched_count=total,
            elapsed_seconds=time.monotonic() - start,
        )


class RankMechanismCategoriesAdapter:
    """Rank the categories of a finished distribution by category_count."""

    source = "local_analysis"

    def run(self, ctx: StepContext) -> StepResult:
        start = time.monotonic()
        distribution = next(
            (
                p
                for p in ctx.inputs.values()
                if isinstance(p, dict) and "distributions" in p
            ),
            None,
        )
        if distribution is None:
            candidate = ctx.board.get("category_distribution")
            if isinstance(candidate, dict) and "distributions" in candidate:
                distribution = candidate
        if distribution is None:
            return error_result(
                ctx,
                self.source,
                start,
                "rank_mechanism_categories needs a category distribution "
                "from aggregate_category_distribution",
            )

        rankings: dict[str, list[dict]] = {}
        for metric, rows in distribution["distributions"].items():
            ordered = sorted(rows, key=lambda r: (-r["category_count"], r["category"]))
            rankings[metric] = [
                {"rank": position, **row} for position, row in enumerate(ordered, start=1)
            ]
        total = sum(len(rows) for rows in rankings.values())

        return StepResult(
            step_id=ctx.step_id,
            operation=ctx.operation,
            status="success" if total else "no_records",
            source=self.source,
            payload={
                "ranked_by": "category_count",
                "rankings": rankings,
                "limitations": [
                    "Categories with equal counts are ordered alphabetically; the order "
                    "between them carries no meaning.",
                    "category_fraction is the share of records, and a record can carry "
                    "several categories, so fractions can add up to more than 1.",
                ],
            },
            total_count=total,
            fetched_count=total,
            elapsed_seconds=time.monotonic() - start,
        )

MECHANISM_RULE_VERSION = "mechanism_priority_v1"

# mechanism_priority_v1 (project owner, 2026-11-23): one category per drug, the
# first that fits in this order.
MECHANISM_PRIORITY = {
    "cell_therapy": "cell therapy (CAR-T and other cell products)",
    "immune_mechanism": "immune mechanism: immune checkpoint inhibitors and CD3 bispecific T-cell engagers",
    "adc": "antibody-drug conjugate (ADC)",
    "other_antibody": "other antibody (monoclonal antibodies, non-CD3 bispecifics)",
    "targeted_small_molecule": "targeted small molecule (acts on a recorded human protein target)",
    "chemotherapy": "cytotoxic chemotherapy",
}
OUTSIDE_PRIORITY = {
    "other": "fits none of the six: drugs approved only outside cancer and immunology, "
    "proteins, enzymes, nucleic acids, genes and vaccines without an immune mechanism, "
    "small molecules acting only on non-human targets",
    "unclassified": "no mechanism record and no ATC code; missing data, not a negative",
}
# Immune checkpoint receptors and ligands, and the CD3 chains T-cell engagers bind.
IMMUNE_TARGETS = frozenset(
    {"PDCD1", "CD274", "PDCD1LG2", "CTLA4", "LAG3", "HAVCR2", "TIGIT", "VSIR", "BTLA",
     "CD3E", "CD3D", "CD3G"}
)
IMMUNE_ATC = ("L01FF",)  # PD-1/PD-L1 inhibitors
# WHO ATC classes of cytotoxic drugs: alkylating agents, antimetabolites, plant
# alkaloids and other natural products, cytotoxic antibiotics, platinum compounds.
CYTOTOXIC_ATC = ("L01A", "L01B", "L01C", "L01D", "L01XA")
# The targets those classes act through, for drugs without such an ATC code:
# microtubules, topoisomerases, and nucleotide and DNA synthesis.
CYTOTOXIC_TARGETS = ("TUBA", "TUBB", "TOP1", "TOP2", "TYMS", "DHFR", "RRM1", "RRM2",
                     "POLA", "POLD", "POLE", "PRIM")


def _drug_category(drug: dict) -> tuple[str, str]:
    """(category, basis): the drug's mechanism_priority_v1 category and the
    data that decided it. A drug's own ATC code, when it has one, decides
    chemotherapy and non-cancer use before its targets do."""
    modality = str(drug.get("modality") or drug.get("drug_type") or "").strip().lower()
    symbols = sorted(
        {t.get("target_symbol") for t in drug.get("targets") or [] if t.get("target_symbol")}
    )
    atc = drug.get("atc_codes")  # None when the codes were not retrieved
    codes = list(atc or [])
    mechanisms = drug.get("mechanisms") or []

    if modality == "cell":
        return "cell_therapy", "modality: Cell"
    immune = [s for s in symbols if s in IMMUNE_TARGETS]
    if immune:
        return "immune_mechanism", "targets: " + ", ".join(immune)
    immune_codes = [c for c in codes if c.startswith(IMMUNE_ATC)]
    if immune_codes:
        return "immune_mechanism", "ATC " + ", ".join(immune_codes)
    if modality == "antibody drug conjugate":
        return "adc", "modality: Antibody drug conjugate"
    if modality == "antibody":
        if not mechanisms:
            return "other_antibody", "modality: Antibody (no mechanism record)"
        return "other_antibody", "modality: Antibody; targets: " + (", ".join(symbols) or "none recorded")
    cytotoxic_codes = [c for c in codes if c.startswith(CYTOTOXIC_ATC)]
    if cytotoxic_codes:
        return "chemotherapy", "ATC " + ", ".join(cytotoxic_codes)
    if modality != "small molecule":
        if modality in ("", "unknown") and not mechanisms and not codes:
            return "unclassified", "drug type unknown; no mechanism record or ATC code"
        return "other", f"modality: {drug.get('modality') or drug.get('drug_type') or 'unknown'}"
    if codes and not any(c.startswith("L") for c in codes):
        return "other", "ATC " + ", ".join(codes) + " (approved only outside cancer and immunology)"
    if symbols and all(s.startswith(CYTOTOXIC_TARGETS) for s in symbols):
        return "chemotherapy", "targets: " + ", ".join(symbols)
    if symbols:
        return "targeted_small_molecule", "targets: " + ", ".join(symbols)
    if mechanisms:
        return "other", "mechanism on a non-human target"
    return "unclassified", "small molecule; no mechanism record or ATC code"


class ClassifyMechanismCategoriesAdapter:
    """One mechanism_priority_v1 category per drug, from its modality, its ATC
    code and its recorded targets."""

    source = "local_analysis"

    def run(self, ctx: StepContext) -> StepResult:
        start = time.monotonic()
        by_drug = None
        for candidate in list(ctx.inputs.values()) + list(reversed(list(ctx.board.values()))):
            if not isinstance(candidate, dict):
                continue
            drugs = candidate.get("by_drug")
            if (
                isinstance(drugs, dict)
                and drugs
                and all(isinstance(d, dict) and "mechanisms" in d for d in drugs.values())
            ):
                by_drug = drugs
                break
        if by_drug is None:
            return error_result(
                ctx,
                self.source,
                start,
                "classify_mechanism_categories needs drug mechanism records "
                "(from retrieve_mechanisms or retrieve_drug_targets)",
            )

        records = []
        for drug_id, drug in by_drug.items():
            mechanisms = drug.get("mechanisms") or []
            category, basis = _drug_category(drug)
            records.append(
                {
                    "drug_id": drug.get("drug_id") or drug_id,
                    "drug_name": drug.get("drug_name"),
                    "modality": drug.get("modality") or drug.get("drug_type") or "unknown",
                    "category": category,
                    "mechanism_categories": [category],
                    "basis": basis,
                    "action_types": sorted(
                        {m.get("action_type") for m in mechanisms if m.get("action_type")}
                    ),
                    "mechanism_count": len(mechanisms),
                }
            )

        order = list(MECHANISM_PRIORITY) + list(OUTSIDE_PRIORITY)
        counts = {name: 0 for name in order}
        for record in records:
            counts[record["category"]] += 1
        ranked = sorted(
            ((name, n) for name, n in counts.items() if n), key=lambda item: (-item[1], order.index(item[0]))
        )
        bare_antibodies = sum(1 for r in records if r["basis"].endswith("(no mechanism record)"))
        limitations = [
            "One category per drug: the first that fits in the order of 'priority' "
            f"({MECHANISM_RULE_VERSION}). A drug's ATC code, when it has one, decides "
            "chemotherapy and non-cancer use; otherwise its recorded targets decide.",
            "chemotherapy means cytotoxic drugs: ATC classes L01A-L01D and L01XA, or, "
            "without such a code, drugs whose recorded targets are all microtubule, "
            "topoisomerase or nucleotide/DNA-synthesis proteins. A regimen is not a drug: "
            "in a combination each drug is classified on its own.",
            "targeted_small_molecule covers every small molecule with a recorded human "
            "protein target, including supportive-care drugs given beside cancer treatment.",
            f"drug_count is the {len(records)} drugs with a mechanism record fetched; "
            "category_counts add up to it.",
        ]
        if bare_antibodies:
            limitations.append(
                f"{bare_antibodies} antibodies have no mechanism record and are other_antibody "
                "on modality alone; some of them may act on immune checkpoints."
            )
        if counts["unclassified"]:
            limitations.append(
                f"{counts['unclassified']} drugs have neither a mechanism record nor an ATC "
                "code and are unclassified: missing data, not a negative."
            )
        if not any("atc_codes" in drug for drug in by_drug.values()):
            limitations.append(
                "ATC codes were not retrieved, so chemotherapy and non-cancer use are decided "
                "from recorded targets only."
            )

        return StepResult(
            step_id=ctx.step_id,
            operation=ctx.operation,
            status="success",
            source=self.source,
            provides=["mechanism_classification"],
            payload={
                "rule_version": MECHANISM_RULE_VERSION,
                "priority": list(MECHANISM_PRIORITY),
                "categories": {**MECHANISM_PRIORITY, **OUTSIDE_PRIORITY},
                "drug_count": len(records),
                "category_counts": dict(ranked),
                "records": records,
                "limitations": limitations,
            },
            total_count=len(records),
            fetched_count=len(records),
            elapsed_seconds=time.monotonic() - start,
        )

STOP_STATUSES = {"TERMINATED", "WITHDRAWN", "SUSPENDED"}
COMBINATION_DRUG_TYPES = {"DRUG", "BIOLOGICAL", "COMBINATION_PRODUCT"}
TERMINATION_RULE_VERSION = "termination_reason_rules_v1"
SAFETY_TERMS = (
    "safety",
    "toxic",
    "adverse",
    "side effect",
    "tolerab",
    "dose-limiting",
    "dose limiting",
)
EFFICACY_TERMS = (
    "efficacy",
    "futility",
    "futile",
    "limited anti",
    "limited activity",
    "lack of activity",
    "lack of response",
    "no clinical benefit",
    "no benefit",
    "ineffective",
    "insufficient activity",
    "insufficient clinical",
    "primary endpoint not met",
    "did not meet the primary",
    "failed to meet the primary",
)
_CONCERN = r"\b(?:safety|efficacy|toxicity|adverse)\w*"
_NEGATED_CONCERN = re.compile(
    r"\b(?:not|nor)\s+(?:be\s+)?(?:based\s+on|due\s+to|related\s+to|because\s+of"
    r"|a\s+result\s+of|driven\s+by|caused\s+by)\b[^.;]{0,60}" + _CONCERN
    + r"|\b(?:unrelated\s+to|independent\s+of)\b[^.;]{0,60}" + _CONCERN
    + r"|\bno\b(?:\s+\w+){0,2}\s+(?:safety|toxicity)\s+(?:concern|issue|signal|problem)s?",
    re.IGNORECASE,
)


def _find_payload(ctx: StepContext, predicate):
    for candidate in list(ctx.inputs.values()) + list(reversed(list(ctx.board.values()))):
        if isinstance(candidate, dict) and predicate(candidate):
            return candidate
    return None


def _records_with_key(node, key):
    if isinstance(node, dict):
        if key in node and not isinstance(node[key], (dict, list)):
            yield node
        else:
            for value in node.values():
                yield from _records_with_key(value, key)
    elif isinstance(node, list):
        for item in node:
            yield from _records_with_key(item, key)


def _classify_reason(text) -> tuple[list[str], list[str]]:
    reason = str(text).strip() if text is not None else ""
    if not reason:
        return ["no_reason_recorded"], []
    cleaned = _NEGATED_CONCERN.sub(" ", reason).lower()
    safety = [term for term in SAFETY_TERMS if term in cleaned]
    efficacy = [term for term in EFFICACY_TERMS if term in cleaned]
    categories = []
    if safety:
        categories.append("safety")
    if efficacy:
        categories.append("efficacy")
    return (categories or ["other"]), safety + efficacy


def _drug_names(record: dict) -> list[str]:
    names = []
    for drug in record.get("drugs") or []:
        if not isinstance(drug, dict):
            continue
        name = (
            drug.get("drug_name")
            or drug.get("name")
            or drug.get("drug_id")
            or drug.get("id")
            or next((v for v in drug.values() if isinstance(v, str)), None)
        )
        if name:
            names.append(str(name))
    for item in record.get("interventions") or []:
        if item.get("type") in COMBINATION_DRUG_TYPES and item.get("name"):
            names.append(str(item["name"]))
    return sorted(set(names))


# Reasons quoted per withdrawn drug; the same withdrawal is often described
# several ways, once per source.
MAX_WITHDRAWAL_REASONS = 3


def classified_withdrawals(payloads: list) -> tuple[str | None, list[dict]]:
    """The market withdrawals a trial-termination step read, each with the
    same safety / efficacy / other rule as a stop reason. A recorded toxicity
    class counts as safety. Also the step's line on how many drugs were checked."""
    check = None
    rows: dict[str, dict] = {}
    for payload in payloads:
        if not isinstance(payload, dict):
            continue
        check = check or payload.get("market_withdrawal_check")
        for item in payload.get("market_withdrawals") or []:
            key = item.get("drug_id") or item.get("drug_name")
            if key in rows:
                continue
            reasons = list(item.get("reasons") or [])
            categories, matched = _classify_reason(" ; ".join(reasons) or None)
            categories = [c for c in categories if c != "no_reason_recorded"]
            if item.get("toxicity_classes") and "safety" not in categories:
                categories = ["safety", *[c for c in categories if c != "other"]]
            rows[key] = {
                "drug_name": item.get("drug_name") or item.get("drug_id"),
                "years": list(item.get("years") or []),
                "countries": list(item.get("countries") or []),
                "categories": categories or ["no_reason_recorded"],
                "toxicity_classes": list(item.get("toxicity_classes") or []),
                "reasons": reasons[:MAX_WITHDRAWAL_REASONS],
                "matched_terms": matched,
                "target_symbols": list(item.get("target_symbols") or []),
            }
    return check, sorted(rows.values(), key=lambda r: r["drug_name"] or "")


class ClassifyTerminationReasonsAdapter:
    """Rule-based safety / efficacy / other classification of recorded stop reasons."""

    source = "local_analysis"

    def run(self, ctx: StepContext) -> StepResult:
        start = time.monotonic()
        payloads = list(ctx.inputs.values()) or [
            p
            for p in (
                ctx.board.get("trial_termination_evidence"),
                ctx.board.get("clinical_trial_evidence"),
            )
            if p
        ]
        if not payloads:
            return error_result(
                ctx,
                self.source,
                start,
                "classify_termination_reasons needs trial termination or trial status records",
            )

        seen: set[tuple[str, str]] = set()
        records = []
        for payload in payloads:
            for rec in _records_with_key(payload, "why_stopped"):
                record_id = rec.get("report_id") or rec.get("nct_id")
                origin = "open_targets" if "report_id" in rec else "clinicaltrials_gov"
                status = rec.get("overall_status") or rec.get("status")
                reason = rec.get("why_stopped")
                stopped = str(status or "").upper() in STOP_STATUSES
                if not (stopped or (reason and str(reason).strip())):
                    continue
                if record_id:
                    if (origin, record_id) in seen:
                        continue
                    seen.add((origin, record_id))
                categories, matched = _classify_reason(reason)
                records.append(
                    {
                        "record_id": record_id,
                        "origin": origin,
                        "status": status,
                        "drug_names": _drug_names(rec),
                        "why_stopped": reason,
                        "categories": categories,
                        "matched_terms": matched,
                        "source_stop_reason_categories": list(
                            rec.get("stop_reason_categories") or []
                        ),
                    }
                )

        counts: dict[str, int] = {}
        for rec in records:
            for category in rec["categories"]:
                counts[category] = counts.get(category, 0) + 1
        check, withdrawals = classified_withdrawals(payloads)

        return StepResult(
            step_id=ctx.step_id,
            operation=ctx.operation,
            status="success" if records or withdrawals else "no_records",
            source=self.source,
            payload={
                "rule_version": TERMINATION_RULE_VERSION,
                **(
                    {"market_withdrawal_check": check, "market_withdrawals": withdrawals}
                    if check is not None else {}
                ),
                "drugs_by_category": drugs_by_category(records),
                "records": records,
                "category_counts": counts,
                "limitations": [
                    "Categories come from a fixed keyword rule on the recorded stop "
                    "reason text (see rule_version); matched_terms shows what triggered "
                    "each label. A reason that mentions both safety and efficacy keeps both.",
                    "A record without a stop reason is labelled no_reason_recorded; no "
                    "reason is inferred, and a missing reason is not evidence of failure.",
                    "Only records that are terminated, withdrawn or suspended, or that "
                    "carry a stop reason, are included.",
                    *(
                        ["market_withdrawals are drugs taken off the market, apart from the "
                         "trial records; the same keyword rule labels their recorded reason, "
                         "and a recorded toxicity class counts as safety."]
                        if check is not None else []
                    ),
                ],
            },
            provides=["termination_classification"],
            total_count=len(records),
            fetched_count=len(records),
            elapsed_seconds=time.monotonic() - start,
        )


def kept_by_target(records: list[dict], names: dict[str, str]) -> list[dict]:
    """The kept pairs read per target: its symbol and each kept drug as one
    line with its highest stage and approval answer, targets with the most
    advanced drug first. The same pairs as records, laid out for a reader."""
    grouped: dict[str, list[dict]] = {}
    for rec in records:
        grouped.setdefault(rec["target_id"], []).append((
            rec.get("stage_rank") or 0,
            str(rec.get("drug_name") or rec.get("drug_id")),
            f"{rec.get('max_clinical_stage')}, approval here: {rec.get('approval_state')}",
        ))
    rows = []
    for target_id, drugs in grouped.items():
        drugs.sort(key=lambda d: (-d[0], d[1]))
        rows.append({
            "target_id": target_id,
            "target_symbol": names.get(target_id, ""),
            "drug_count": len(drugs),
            "drugs": [f"{name} ({detail})" for _, name, detail in drugs],
            "_best": drugs[0][0],
        })
    rows.sort(key=lambda r: (-r["_best"], -r["drug_count"], r["target_symbol"] or r["target_id"]))
    for row in rows:
        row.pop("_best")
    return rows


# record_ids per drug and category; record_count keeps the full number.
MAX_IDS_PER_STOPPED_DRUG = 20


def drugs_by_category(records: list[dict]) -> dict[str, list[dict]]:
    """Which drugs were stopped for each reason category: per category, each
    drug with its stopped records (count, statuses, record IDs), most records
    first. A reader asking which drugs were stopped for safety or efficacy
    finds the drugs here instead of only the counts."""
    grouped: dict[str, dict[str, dict]] = {}
    for rec in records:
        for category in rec["categories"]:
            for name in rec.get("drug_names") or ["(no drug named)"]:
                row = grouped.setdefault(category, {}).setdefault(
                    name, {"drug_name": name, "record_count": 0, "statuses": "", "record_ids": []}
                )
                row["record_count"] += 1
                seen = row["statuses"].split(", ") if row["statuses"] else []
                if rec.get("status") and rec["status"] not in seen:
                    row["statuses"] = ", ".join(seen + [rec["status"]])
                if rec.get("record_id") and len(row["record_ids"]) < MAX_IDS_PER_STOPPED_DRUG:
                    row["record_ids"].append(rec["record_id"])
    order = {"safety": 0, "efficacy": 1}
    return {
        category: sorted(drugs.values(), key=lambda d: (-d["record_count"], d["drug_name"]))
        for category, drugs in sorted(grouped.items(), key=lambda kv: (order.get(kv[0], 2), kv[0]))
    }


class AggregateFailedProgramsAdapter:
    """Group classified termination records by drug program."""

    source = "local_analysis"

    def run(self, ctx: StepContext) -> StepResult:
        start = time.monotonic()
        classification = _find_payload(
            ctx,
            lambda p: p.get("rule_version") == TERMINATION_RULE_VERSION
            and isinstance(p.get("records"), list),
        )
        if classification is None:
            return error_result(
                ctx,
                self.source,
                start,
                "aggregate_failed_programs needs the output of classify_termination_reasons",
            )

        programs: dict[str, dict] = {}
        for rec in classification["records"]:
            for name in rec.get("drug_names") or ["(no drug recorded)"]:
                program = programs.setdefault(
                    name,
                    {
                        "program": name,
                        "terminated_record_count": 0,
                        "category_counts": {},
                        "record_ids": [],
                    },
                )
                program["terminated_record_count"] += 1
                for category in rec["categories"]:
                    program["category_counts"][category] = (
                        program["category_counts"].get(category, 0) + 1
                    )
                if rec.get("record_id"):
                    program["record_ids"].append(rec["record_id"])

        rows = sorted(
            programs.values(),
            key=lambda p: (-p["terminated_record_count"], p["program"]),
        )
        for row in rows:
            counts = row["category_counts"]
            row["has_recorded_safety_or_efficacy_reason"] = bool(
                counts.get("safety") or counts.get("efficacy")
            )

        return StepResult(
            step_id=ctx.step_id,
            operation=ctx.operation,
            status="success" if rows or classification.get("market_withdrawals") else "no_records",
            source=self.source,
            payload={
                **{
                    key: classification[key]
                    for key in ("market_withdrawal_check", "market_withdrawals")
                    if key in classification
                },
                "program_count": len(rows),
                "record_count": len(classification["records"]),
                "programs": rows,
                "limitations": [
                    "Only programs with at least one recorded termination are listed; a "
                    "termination record is not proof that the program failed, and a "
                    "program without records is not evidence of success.",
                    "A record naming several drugs counts toward each of them, so program "
                    "counts can exceed the number of records.",
                ],
            },
            total_count=len(rows),
            fetched_count=len(rows),
            elapsed_seconds=time.monotonic() - start,
        )

MIN_STAGE_RANK = 2
# Decision of 2026-11-22: "Phase 2 or above" means the drug's highest stage in
# any indication is Phase 2 or later. A drug whose highest stage is Phase 1/2
# is not counted; it is listed apart so the reader can see it.
PHASE_DEFINITION = (
    "A drug counts as Phase 2 or above when its highest stage in any indication "
    "(Open Targets maximumClinicalStage, from ChEMBL) is Phase 2 or later. Drugs whose "
    "highest stage is Phase 1/2 are excluded with reason phase_1_2_only and counted "
    "in phase_1_2_only_count."
)


def _is_phase_1_2(stage) -> bool:
    text = str(stage or "").upper()
    return "PHASE" in text and sorted(int(n) for n in re.findall(r"\d+", text)) == [1, 2]


def _stage_rank(stage) -> int | None:
    text = str(stage or "").upper()
    if not text:
        return None
    if text.startswith("APPROV"):
        return 5
    if text.startswith("PREAPPROV"):
        return 4
    numbers = [int(n) for n in re.findall(r"\d+", text)]
    if "PHASE" in text and numbers:
        return max(numbers)
    return None


def _is_clinical_stage_payload(payload: dict) -> bool:
    by_target = payload.get("by_target")
    return (
        isinstance(by_target, dict)
        and bool(by_target)
        and all(isinstance(v, dict) and "stages_present" in v for v in by_target.values())
    )


def _is_approval_payload(payload: dict) -> bool:
    by_drug = payload.get("by_drug")
    return (
        isinstance(by_drug, dict)
        and bool(by_drug)
        and all(isinstance(v, dict) and "indications" in v for v in by_drug.values())
    )


class FilterPhase2NotApprovedAdapter:
    """Keep drug-target pairs at Phase 2 or later that are not confirmed approved
    for the step's disease."""

    source = "local_analysis"

    def run(self, ctx: StepContext) -> StepResult:
        start = time.monotonic()
        diseases = _resolved_for_step(ctx, "disease", "resolved_disease")
        if len(diseases) != 1:
            return error_result(
                ctx,
                self.source,
                start,
                "this filter needs exactly one resolved disease",
            )
        disease = diseases[0]
        stage_evidence = _find_payload(ctx, _is_clinical_stage_payload)
        approval = _find_payload(ctx, _is_approval_payload)
        if stage_evidence is None:
            return error_result(
                ctx, self.source, start, "this filter needs clinical stage evidence "
                "(retrieve_clinical_stage)",
            )
        if approval is None:
            return error_result(
                ctx, self.source, start, "this filter needs approved-indication evidence "
                "(retrieve_approved_indications)",
            )

        # Approval is judged across the disease's ontology: ChEMBL often records
        # a label approval on a broader term (olaparib and erlotinib in
        # pancreatic cancer sit on "pancreatic neoplasm"), so an exact-ID match
        # alone would count approved drugs as "not approved".
        try:
            lineage = get_disease_lineage(disease.get("id"))
        except OpenTargetsError as exc:
            return error_result(ctx, self.source, start, str(exc))
        # A broader approval excludes a pair only on a reviewed specific term;
        # on a mixed term (one that also covers other diseases) or without a
        # reviewed scope it is kept and flagged in approval_status, since an
        # ancestor can be as broad as "neoplasm".
        scope = APPROVAL_SCOPES.get(disease.get("id"))
        verdicts: dict[str, dict] = {}
        states: dict[str, dict] = {}
        names: dict[str, str | None] = {}
        for drug_id, drug in approval["by_drug"].items():
            names[drug_id] = drug.get("drug_name")
            verdicts[drug_id] = classify_indication(
                [
                    {
                        "disease_id": row.get("disease_id"),
                        "disease_name": row.get("disease_name") or "",
                        "max_clinical_stage": row.get("max_clinical_stage"),
                    }
                    for row in drug.get("indications") or []
                ],
                disease.get("id"),
                lineage["ancestor_ids"],
                lineage["descendant_ids"],
                scope,
            )
            states[drug_id] = approval_state(
                drug_id, names[drug_id], disease.get("id"), verdicts[drug_id],
                lineage["descendant_ids"],
            )

        records: list[dict] = []
        excluded: list[dict] = []
        for target_id, target in stage_evidence["by_target"].items():
            for drug in target.get("drugs") or []:
                drug_id = drug.get("drug_id")
                stage = drug.get("drug_max_clinical_stage") or drug.get("max_clinical_stage")
                stage_basis = (
                    "drug_maximum" if drug.get("drug_max_clinical_stage") else "target_drug_row"
                )
                rank = _stage_rank(stage)
                verdict = verdicts.get(drug_id)
                approval_status = verdict["status"] if verdict else None
                state = states.get(drug_id) or {}
                if rank is None:
                    reason = "stage_unparsed"
                elif _is_phase_1_2(stage):
                    reason = "phase_1_2_only"
                elif rank < MIN_STAGE_RANK:
                    reason = "below_phase_2"
                elif state.get("approval_state") in APPROVED_STATES:
                    reason = state["approval_state"]
                else:
                    reason = None
                if reason:
                    excluded.append(
                        {
                            "target_id": target_id,
                            "drug_id": drug_id,
                            "max_clinical_stage": stage,
                            "reason": reason,
                            "approval_status": approval_status,
                            "state_source": state.get("state_source"),
                            "conditions": state.get("conditions", []),
                            "approval_terms": (
                                (verdict or {}).get("broader_approvals", [])
                                + (verdict or {}).get("narrower_approvals", [])
                            ),
                        }
                    )
                    continue
                records.append(
                    {
                        "target_id": target_id,
                        "drug_id": drug_id,
                        "drug_name": names.get(drug_id),
                        "max_clinical_stage": stage,
                        "stage_basis": stage_basis,
                        "stage_rank": rank,
                        "approval_checked": drug_id in approval["by_drug"],
                        "approval_status": approval_status,
                        "approval_state": state.get("approval_state", "unknown"),
                        "state_source": state.get("state_source", "database"),
                        "approval_terms": (
                            (verdict or {}).get("mixed_approvals", [])
                            or (verdict or {}).get("broader_approvals", [])
                        ) if approval_status and approval_status.startswith("approved") else [],
                    }
                )

        failed = {
            "clinical_stage": dict(stage_evidence.get("failed_targets") or {}),
            "approval": dict(approval.get("failed_drugs") or {}),
        }
        if any(failed.values()):
            status = "partial_error"
        elif not records:
            status = "no_records"
        else:
            status = "success"

        return StepResult(
            step_id=ctx.step_id,
            operation=ctx.operation,
            status=status,
            source=self.source,
            payload={
                "disease_id": disease.get("id"),
                "disease_name": disease.get("name"),
                "min_stage_rank": MIN_STAGE_RANK,
                "phase_definition": PHASE_DEFINITION,
                "phase_1_2_only_count": len(
                    {r["drug_id"] for r in excluded if r["reason"] == "phase_1_2_only"}
                ),
                "kept_by_target": kept_by_target(records, collect_names(ctx.board)),
                "records": records,
                "kept_target_ids": sorted({r["target_id"] for r in records}),
                "excluded": excluded,
                "failed": failed,
                "limitations": [
                    PHASE_DEFINITION,
                    "stage_basis 'target_drug_row' means the drug's overall maximum was not "
                    "available and the stage of its record for this target was used.",
                    "A pair is excluded when the drug's four-state answer is approved or "
                    "approved_with_conditions. A reviewed official label row decides first "
                    "(state_source 'official_label', matched at product level, so a "
                    "formulation- or biomarker-limited approval still counts as approved, "
                    "with the limit in conditions); an approving label row on a subtype "
                    "of the disease counts as approved_with_conditions, the subtype named "
                    "in conditions; otherwise the database status below.",
                    "Approval is checked across the disease's ontology: an approval on "
                    "the disease or on a narrower subtype (approved_on_narrower_term) "
                    "excludes the pair, and so does one on a broader term inside the "
                    "disease's reviewed approval scope (approved_on_broader_term); the "
                    "matched terms are listed in approval_terms. An approval on a mixed "
                    "term (e.g. 'pancreatic neoplasm', which includes neuroendocrine "
                    "tumours), or on a broader term without a reviewed scope, is kept "
                    "and shown in approval_status: it needs official confirmation.",
                    "Approvals are recorded per molecule, not per product: a "
                    "formulation-specific approval (nab-paclitaxel, liposomal "
                    "irinotecan) can appear on the plain molecule.",
                    "approval_checked is false when the drug has no approved-indication "
                    "record; such pairs are kept because approval was not confirmed, not "
                    "because it was ruled out.",
                    "Pairs whose stage cannot be read as a phase are excluded as "
                    "stage_unparsed.",
                ],
            },
            total_count=len(records),
            fetched_count=len(records),
            elapsed_seconds=time.monotonic() - start,
        )