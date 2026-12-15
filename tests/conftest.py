import pytest

import execution.more_adapters as more


@pytest.fixture(autouse=True)
def no_live_direction_lookup(monkeypatch):
    """Genetic adapters also read direction of effect; tests never reach the API."""
    monkeypatch.setattr(
        more,
        "get_evidence_directions",
        lambda efo_id, ensembl_ids: {
            "disease_id": efo_id, "by_target": {}, "fetched_rows": 0, "total_rows": 0,
        },
    )


@pytest.fixture(autouse=True)
def no_live_chembl_variants(monkeypatch):
    """Variant grouping reads ChEMBL mechanisms; tests never reach the API."""
    import execution.adapters as adapters

    monkeypatch.setattr(adapters, "get_mechanism_variants", lambda ids: {i: [] for i in ids})


@pytest.fixture(autouse=True)
def no_live_join_lineage(monkeypatch):
    """The disease-target-drug join reads the disease's subtypes; tests that
    need a lineage set their own."""
    monkeypatch.setattr(
        more,
        "get_disease_lineage",
        lambda efo_id: {
            "disease_id": efo_id, "disease_name": "", "ancestor_ids": [], "descendant_ids": [],
        },
    )


@pytest.fixture(autouse=True)
def no_live_chembl_classes(monkeypatch):
    """Modality steps read ChEMBL ATC codes; tests never reach the API."""
    monkeypatch.setattr(more, "get_drug_classes", lambda ids: {})


@pytest.fixture(autouse=True)
def no_live_disease_synonyms(monkeypatch):
    """Trial and literature searches add a disease's synonyms; tests never reach the API."""
    import execution.external_source_adapters as external

    monkeypatch.setattr(external, "get_disease_exact_synonyms", lambda efo_id: [])
