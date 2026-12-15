"""Approvals read from official labels, matched at product level.

ChEMBL records approvals per molecule. A label approves a product, so a
molecule can be approved for a disease in one formulation only (nab-paclitaxel,
liposomal irinotecan), or only for a biomarker-defined group (olaparib, gBRCAm).

Rows were drafted by the assistant from openFDA drug labels on 2026-11-23. The
owner waived human sign-off on 2026-11-24; the assistant re-checked every row
against its openFDA label that day (review packet v1.6).

States (decision of 2026-11-22, built 2026-11-23):
- approved: the label names the disease; line, stage and combination limits
  are kept in ``label_scope`` but do not change the state.
- approved_with_conditions: the label limits the approval to a biomarker group
  or to one formulation of the molecule.
- not_approved: the label approves the molecule only for other diseases.
- unknown: no reviewed label row, and the database cannot settle it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

LABEL_SOURCE = "openFDA drug label (api.fda.gov), queried 2026-11-23"
LABELS_REVIEWED_BY: str | None = "assistant, 2026-11-24 (owner waived human sign-off; rows checked against openFDA)"

PDAC = "MONDO_0005184"
# Names of the diseases label rows are keyed to, for readers of a subtype match.
LABEL_DISEASE_NAMES = {PDAC: "pancreatic ductal adenocarcinoma"}

LabelState = Literal["approved", "approved_with_conditions", "not_approved"]


@dataclass(frozen=True)
class LabelApproval:
    drug_name: str
    drug_id: str | None  # ChEMBL parent id; None when Open Targets lacks the drug
    disease_id: str
    state: LabelState
    products: tuple[str, ...]  # products the label row covers
    label_scope: str  # line, stage, combination, as the label words them
    label_text: str  # the label's indication sentence (US labels are public domain)
    set_id: str
    effective_time: str
    formulation: str | None = None  # set when only this formulation is approved
    biomarker: str | None = None
    note: str = ""


_ROWS = [
    LabelApproval(
        "OLAPARIB", "CHEMBL521686", PDAC, "approved_with_conditions", ("LYNPARZA",),
        "first-line maintenance, metastatic, no progression on >=16 weeks of first-line platinum-based chemotherapy",
        "for the maintenance treatment of adult patients with deleterious or suspected deleterious gBRCAm "
        "metastatic pancreatic adenocarcinoma whose disease has not progressed on at least 16 weeks of a "
        "first-line platinum-based chemotherapy regimen.",
        "741ff3e3-dc1a-45a6-84e5-2481b27131aa", "20250710",
        biomarker="deleterious or suspected deleterious germline BRCA mutation (gBRCAm)",
    ),
    LabelApproval(
        "ERLOTINIB", "CHEMBL553", PDAC, "approved", ("TARCEVA", "erlotinib generics"),
        "first-line, locally advanced, unresectable or metastatic, in combination with gemcitabine",
        "First-line treatment of patients with locally advanced, unresectable or metastatic pancreatic "
        "cancer, in combination with gemcitabine.",
        "2c4c7353-b81c-4651-8aac-6d15e88145af", "20191025",
        note="The label says 'pancreatic cancer'; the PDAC scope note applies.",
    ),
    LabelApproval(
        "GEMCITABINE", "CHEMBL888", PDAC, "approved", ("GEMZAR", "gemcitabine generics", "AVGEMSI"),
        "first-line, locally advanced (nonresectable stage II or III) or metastatic (stage IV)",
        "first-line treatment for patients with locally advanced (nonresectable Stage II or Stage III) or "
        "metastatic (Stage IV) adenocarcinoma of the pancreas.",
        "06dd9d40-74fc-4409-93b1-a46be7126331", "20241111",
    ),
    LabelApproval(
        "PACLITAXEL", "CHEMBL428647", PDAC, "approved_with_conditions",
        ("ABRAXANE", "paclitaxel protein-bound particles (albumin-bound) generics"),
        "first-line, metastatic, in combination with gemcitabine",
        "ABRAXANE is indicated for the first-line treatment of patients with metastatic adenocarcinoma of "
        "the pancreas, in combination with gemcitabine.",
        "24d10449-2936-4cd3-b7db-a7683db721e4", "20221031",
        formulation="albumin-bound (nab-)paclitaxel only; conventional paclitaxel (TAXOL) has no pancreatic indication",
    ),
    LabelApproval(
        "IRINOTECAN", "CHEMBL481", PDAC, "approved_with_conditions", ("ONIVYDE",),
        "metastatic; first-line with oxaliplatin, fluorouracil and leucovorin (NALIRIFOX), or after "
        "gemcitabine-based therapy with fluorouracil and leucovorin",
        "ONIVYDE is indicated, in combination with oxaliplatin, fluorouracil and leucovorin for the "
        "first-line treatment of adult patients with metastatic pancreatic adenocarcinoma.",
        "c8b58efa-1820-48a4-b70d-62918fc4abfc", "20250303",
        formulation="liposomal irinotecan (ONIVYDE; ChEMBL IRINOTECAN SUCROSOFATE) only; CAMPTOSAR's label covers colorectal cancer only",
    ),
    LabelApproval(
        "FLUOROURACIL", "CHEMBL185", PDAC, "approved", ("fluorouracil injection",),
        "as written on the label (pancreatic adenocarcinoma)",
        "Pancreatic Adenocarcinoma",
        "19735014-c6fb-0a05-c330-2e9389c71216", "20260219",
    ),
    LabelApproval(
        "CAPECITABINE", "CHEMBL1773", PDAC, "approved", ("XELODA", "capecitabine generics"),
        "adjuvant, as a component of a combination chemotherapy regimen",
        "XELODA is indicated for the adjuvant treatment of adults with pancreatic adenocarcinoma as a "
        "component of a combination chemotherapy regimen.",
        "e702d84d-7162-4751-bf37-d724cc7e45a5", "20260205",
    ),
    LabelApproval(
        "DARAXONRASIB", None, PDAC, "approved", ("RASONQUE",),
        "metastatic, after at least one prior systemic therapy or not a candidate for multiagent therapy; "
        "no RAS-mutation restriction",
        "RASONQUE is indicated for the treatment of adult patients with metastatic pancreatic "
        "adenocarcinoma who have received at least one prior systemic therapy or who are not candidates "
        "for multiagent systemic therapy.",
        "13a65923-d072-4dac-8620-8eabbf8c3641", "20260827",
        note="Not in Open Targets 26.09; the database lags the approval.",
    ),
    LabelApproval(
        "ZENOCUTUZUMAB", "CHEMBL4298025", PDAC, "approved_with_conditions", ("BIZENGRI",),
        "advanced, unresectable or metastatic, after prior systemic therapy",
        "BIZENGRI is indicated for the treatment of adults with advanced unresectable or metastatic "
        "pancreatic adenocarcinoma harboring a neuregulin 1 (NRG1) gene fusion with disease "
        "progression on or after prior systemic therapy.",
        "203daea4-fc87-40a4-a92f-ba2351b16de1", "20260519",
        biomarker="NRG1 gene fusion",
        note="Found on 'pancreatic neoplasm' while drafting the review packet.",
    ),
    LabelApproval(
        "EVEROLIMUS", "CHEMBL1908360", PDAC, "not_approved", ("AFINITOR",),
        "pancreatic neuroendocrine tumours (PNET) only",
        "adult patients with progressive neuroendocrine tumors of pancreatic origin (PNET) with "
        "unresectable, locally advanced or metastatic disease.",
        "2150f73a-179b-4afc-b8ce-67c85cc72f04", "20260601",
        note="Approved for PNET, a different disease from PDAC.",
    ),
    LabelApproval(
        "SUNITINIB", "CHEMBL535", PDAC, "not_approved", ("SUTENT",),
        "pancreatic neuroendocrine tumours (pNET) only",
        "treatment of progressive, well-differentiated pancreatic neuroendocrine tumors (pNET) in adult "
        "patients with unresectable locally advanced or metastatic disease.",
        "43a4d7f8-48ae-4a63-9108-2fa8e3ea9d9c", "20260220",
        note="Approved for pNET, a different disease from PDAC.",
    ),
    LabelApproval(
        "OXALIPLATIN", "CHEMBL414804", PDAC, "not_approved", ("ELOXATIN", "oxaliplatin generics"),
        "no pancreatic indication on its own label",
        "(no pancreatic indication)",
        "11377169-7986-45b1-8298-6f0533efa3c3", "20241003",
        note="Named in ONIVYDE's NALIRIFOX indication; that approval belongs to ONIVYDE's label.",
    ),
    LabelApproval(
        "FOLINIC ACID", "CHEMBL1232801", PDAC, "not_approved", ("leucovorin calcium", "levoleucovorin"),
        "no pancreatic indication on its own label (27 leucovorin and 9 levoleucovorin labels checked)",
        "(no pancreatic indication)",
        "1cb701ca-2478-4268-9d69-80293965d59d", "20220601",
        note="Named in ONIVYDE's indications as a combination partner; that approval belongs to ONIVYDE's label.",
    ),
]

REVIEWED_LABELS: dict[tuple[str, str], LabelApproval] = {}
for _row in _ROWS:
    REVIEWED_LABELS[(_row.drug_name, _row.disease_id)] = _row
    if _row.drug_id:
        REVIEWED_LABELS[(_row.drug_id, _row.disease_id)] = _row


# Salt and hydrate words. ChEMBL lists a salt as its own molecule (GEMCITABINE
# HYDROCHLORIDE), and a disease's drug list can hold both; a label row covers
# the parent molecule in every salt form, with its formulation limit.
_SALT_WORDS = {
    "HYDROCHLORIDE", "DIHYDROCHLORIDE", "MALATE", "MESYLATE", "TOSYLATE", "SUCROSOFATE",
    "SODIUM", "POTASSIUM", "CALCIUM", "CITRATE", "SULFATE", "ACETATE", "PHOSPHATE",
    "MONOHYDRATE", "TRIHYDRATE", "HYDRATE",
}


def parent_name(drug_name: str | None) -> str:
    """The name with trailing salt and hydrate words removed."""
    words = (drug_name or "").upper().split()
    while len(words) > 1 and words[-1] in _SALT_WORDS:
        words.pop()
    return " ".join(words)


def label_for(drug_id: str | None, drug_name: str | None, disease_id: str) -> LabelApproval | None:
    """The reviewed label row for a drug and disease: by ChEMBL id, by name,
    then by the parent name of a salt form."""
    for key in (drug_id, (drug_name or "").upper(), parent_name(drug_name)):
        if key and (key, disease_id) in REVIEWED_LABELS:
            return REVIEWED_LABELS[(key, disease_id)]
    return None


def subtype_label_for(
    drug_id: str | None, drug_name: str | None, descendant_ids
) -> LabelApproval | None:
    """An approving label row on a subtype (descendant) of the asked disease.
    Only approvals carry up: a label that approves a drug for PDAC approves it
    for a subtype of "pancreatic cancer"; a not_approved row on one subtype
    says nothing about the others (everolimus is approved for pNET)."""
    for disease_id in descendant_ids:
        row = label_for(drug_id, drug_name, disease_id)
        if row is not None and row.state != "not_approved":
            return row
    return None


def labels_for_disease(disease_id: str, descendant_ids=()) -> list[LabelApproval]:
    """Every reviewed label row for one disease, once each; with
    descendant_ids, also the approving rows on its subtypes."""
    subtypes = set(descendant_ids)
    return [
        row for row in _ROWS
        if row.disease_id == disease_id
        or (row.disease_id in subtypes and row.state != "not_approved")
    ]
