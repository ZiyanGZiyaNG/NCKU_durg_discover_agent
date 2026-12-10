"""ChEMBL REST queries retained from the original project with timeouts."""

from __future__ import annotations

import time

import requests


CHEMBL_ENDPOINT = "https://www.ebi.ac.uk/chembl/api/data"
TIMEOUT_SECONDS = 30


def _get(path: str, params: dict | None = None) -> dict:
    response = requests.get(
        f"{CHEMBL_ENDPOINT}/{path}", params=params, timeout=TIMEOUT_SECONDS
    )
    response.raise_for_status()
    return response.json()


def _find_chembl_id(drug_name: str) -> tuple[str, str] | tuple[None, None]:
    for params in [
        {"pref_name__iexact": drug_name.upper(), "format": "json", "limit": 1},
        {
            "molecule_synonyms__molecule_synonym__iexact": drug_name,
            "format": "json",
            "limit": 1,
        },
    ]:
        molecules = _get("molecule", params).get("molecules", [])
        if molecules:
            molecule = molecules[0]
            return (
                molecule["molecule_chembl_id"],
                molecule.get("pref_name") or drug_name,
            )
    return None, None


def get_admet_properties(drug_name: str) -> dict | None:
    chembl_id, preferred_name = _find_chembl_id(drug_name)
    if not chembl_id:
        return None
    molecule = _get(f"molecule/{chembl_id}", {"format": "json"})
    props = molecule.get("molecule_properties") or {}
    return {
        "chembl_id": chembl_id,
        "drug_name": preferred_name,
        "max_phase": molecule.get("max_phase"),
        "oral": molecule.get("oral"),
        "parenteral": molecule.get("parenteral"),
        "topical": molecule.get("topical"),
        "black_box_warning": molecule.get("black_box_warning"),
        "withdrawn": molecule.get("withdrawn_flag"),
        "alogp": props.get("alogp"),
        "psa": props.get("psa"),
        "hbd": props.get("hbd"),
        "hba": props.get("hba"),
        "num_ro5_violations": props.get("num_ro5_violations"),
        "ro3_pass": props.get("ro3_pass"),
        "qed_weighted": props.get("qed_weighted"),
        "np_likeness_score": props.get("np_likeness_score"),
        "rtb": props.get("rtb"),
    }


def get_structural_physicochemical_properties(drug_name: str) -> dict | None:
    chembl_id, preferred_name = _find_chembl_id(drug_name)
    if not chembl_id:
        return None
    molecule = _get(f"molecule/{chembl_id}", {"format": "json"})
    props = molecule.get("molecule_properties") or {}
    structures = molecule.get("molecule_structures") or {}
    return {
        "chembl_id": chembl_id,
        "drug_name": preferred_name,
        "molecule_type": molecule.get("molecule_type"),
        "molecular_formula": props.get("full_molformula"),
        "molecular_weight": props.get("full_mwt"),
        "mw_freebase": props.get("mw_freebase"),
        "heavy_atoms": props.get("heavy_atoms"),
        "aromatic_rings": props.get("aromatic_rings"),
        "rotatable_bonds": props.get("rtb"),
        "chirality": molecule.get("chirality"),
        "canonical_smiles": structures.get("canonical_smiles"),
        "standard_inchi_key": structures.get("standard_inchi_key"),
        "first_approval": molecule.get("first_approval"),
        "atc_classifications": molecule.get("atc_classifications"),
    }


def get_mechanism_variants(chembl_ids: list[str]) -> dict[str, list[dict]]:
    """ChEMBL mechanism rows per molecule, with the variant each one names.

    Open Targets drops ChEMBL's variant_sequence, so a G12C-specific inhibitor
    and a pan-RAS one look alike there. Each row keeps the mutation (or None),
    the target's type and its UniProt accessions (a protein family lists all).
    Raises requests.RequestException when ChEMBL cannot be reached.
    """
    ids = sorted(set(chembl_ids))
    if not ids:
        return {}
    rows = _get(
        "mechanism.json",
        {"molecule_chembl_id__in": ",".join(ids), "limit": 1000},
    ).get("mechanisms", [])
    targets: dict[str, dict] = {}
    for target_id in sorted({row["target_chembl_id"] for row in rows if row.get("target_chembl_id")}):
        record = _get(f"target/{target_id}.json")
        targets[target_id] = {
            "target_type": record.get("target_type"),
            "target_name": record.get("pref_name"),
            "accessions": [
                c["accession"] for c in record.get("target_components") or [] if c.get("accession")
            ],
        }
    by_molecule: dict[str, list[dict]] = {chembl_id: [] for chembl_id in ids}
    for row in rows:
        target = targets.get(row.get("target_chembl_id") or "", {})
        by_molecule.setdefault(row["molecule_chembl_id"], []).append(
            {
                "mechanism_of_action": row.get("mechanism_of_action"),
                "mutation": (row.get("variant_sequence") or {}).get("mutation"),
                "target_chembl_id": row.get("target_chembl_id"),
                "target_type": target.get("target_type"),
                "target_name": target.get("target_name"),
                "accessions": target.get("accessions", []),
            }
        )
    return by_molecule


ATC_BATCH_SIZE = 80
ATC_ATTEMPTS = 3


def _get_with_retries(path: str, params: dict) -> dict:
    """ChEMBL is often slow; a batch is tried up to ATC_ATTEMPTS times."""
    for attempt in range(ATC_ATTEMPTS):
        try:
            return _get(path, params)
        except requests.RequestException:
            if attempt == ATC_ATTEMPTS - 1:
                raise
            time.sleep(2 * (attempt + 1))
    raise AssertionError("unreachable")


def get_drug_classes(chembl_ids: list[str]) -> dict[str, dict]:
    """ATC codes per molecule, in batches: {id: {"atc_codes": [...],
    "atc_from": id}}. A salt or hydrate with no ATC code of its own takes its
    parent molecule's, and atc_from then names the parent. Molecules ChEMBL
    does not list are left out. Raises requests.RequestException when ChEMBL
    cannot be reached."""

    def molecules(ids: list[str]) -> dict[str, dict]:
        found: dict[str, dict] = {}
        for i in range(0, len(ids), ATC_BATCH_SIZE):
            batch = ids[i : i + ATC_BATCH_SIZE]
            rows = _get_with_retries(
                "molecule.json",
                {
                    "molecule_chembl_id__in": ",".join(batch),
                    "only": "molecule_chembl_id,atc_classifications,molecule_hierarchy",
                    "limit": 1000,
                },
            ).get("molecules", [])
            for row in rows:
                found[row["molecule_chembl_id"]] = row
        return found

    ids = sorted(set(chembl_ids))
    own = molecules(ids)
    parent_of = {
        chembl_id: ((row.get("molecule_hierarchy") or {}).get("parent_chembl_id") or chembl_id)
        for chembl_id, row in own.items()
    }
    wanted = sorted(
        {
            parent
            for chembl_id, parent in parent_of.items()
            if parent != chembl_id
            and not own[chembl_id].get("atc_classifications")
            and parent not in own
        }
    )
    parents = {**own, **molecules(wanted)} if wanted else own
    classes: dict[str, dict] = {}
    for chembl_id, row in own.items():
        codes, source = list(row.get("atc_classifications") or []), chembl_id
        parent = parent_of[chembl_id]
        if not codes and parent != chembl_id:
            codes = list((parents.get(parent) or {}).get("atc_classifications") or [])
            source = parent
        classes[chembl_id] = {"atc_codes": sorted(codes), "atc_from": source}
    return classes
