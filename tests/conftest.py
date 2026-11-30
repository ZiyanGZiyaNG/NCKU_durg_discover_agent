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
