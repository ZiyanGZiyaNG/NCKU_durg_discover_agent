"""Readable names for the bare IDs a step's output lists.

A step often lists IDs on their own: kept_target_ids, excluded_target_ids,
dicts keyed by drug or target ID, rows with a target_id but no symbol. A
reader cannot tell ENSG00000133703 is KRAS. After each step, every such ID
gets the name some record on the board (or the step itself) already gave it,
in one id_names field: the same rule for every operation, nothing per step.
"""

from __future__ import annotations

from typing import Any

# Fields that name the ID in "<prefix>_id", best first.
_NAME_SUFFIXES = ("_symbol", "_name")


def _name_of(record: dict, prefix: str) -> str | None:
    for suffix in _NAME_SUFFIXES:
        value = record.get(prefix + suffix)
        if isinstance(value, str) and value.strip():
            return value
    return None


def collect_names(*sources: Any) -> dict[str, str]:
    """ID -> name from every record in sources: "<x>_id" beside "<x>_symbol"
    or "<x>_name", "id" beside "symbol", "approvedSymbol" or "name", and plan
    entities ("entity_id" beside "canonical_name")."""
    names: dict[str, str] = {}

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                if key.endswith("_id") and isinstance(item, str) and item:
                    name = _name_of(value, key[:-3])
                    if name and item not in names:
                        names[item] = name
            ident = value.get("id")
            if isinstance(ident, str) and ident and ident not in names:
                for key in ("symbol", "approvedSymbol", "name"):
                    name = value.get(key)
                    if isinstance(name, str) and name.strip():
                        names[ident] = name
                        break
            entity_id, canonical = value.get("entity_id"), value.get("canonical_name")
            if isinstance(entity_id, str) and isinstance(canonical, str) and canonical:
                names.setdefault(entity_id, canonical)
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    for source in sources:
        walk(source)
    return names


def bare_ids(payload: Any, names: dict[str, str]) -> list[str]:
    """Known IDs the payload lists without their name, in order of appearance:
    items of a list of strings, dict keys, and "<x>_id" values with no
    "<x>_symbol" or "<x>_name" beside them."""
    found: dict[str, None] = {}

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                if key in names:
                    found.setdefault(key, None)
                if (
                    key.endswith("_id") and isinstance(item, str) and item in names
                    and _name_of(value, key[:-3]) is None
                ):
                    found.setdefault(item, None)
                walk(item)
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, str):
                    if item in names:
                        found.setdefault(item, None)
                else:
                    walk(item)

    walk(payload)
    return list(found)


def with_id_names(payload: Any, *sources: Any) -> Any:
    """The payload with id_names ({id: name}) for its bare IDs, when it has any.
    sources are what the names may come from (the board, the plan entities);
    the payload itself is always one."""
    if not isinstance(payload, dict):
        return payload
    names = collect_names(payload, *sources)
    listed = bare_ids({k: v for k, v in payload.items() if k != "id_names"}, names)
    if not listed:
        return payload
    return {**payload, "id_names": {ident: names[ident] for ident in listed}}
