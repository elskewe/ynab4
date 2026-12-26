"""Shared validation for YNAB snapshot records."""

from collections.abc import Iterator


def records(snapshot: dict, key: str) -> list[dict]:
    """Return a required list of records from the snapshot."""
    entries = snapshot.get(key)
    if not isinstance(entries, list) or not all(isinstance(entry, dict) for entry in entries):
        raise ValueError(f"YNAB snapshot must contain a list of {key} records.")
    return entries


def active_records(snapshot: dict, key: str, *, optional: bool = False) -> Iterator[dict]:
    """Skip deleted records before reading their identities."""
    if optional and key not in snapshot:
        return iter(())
    return (record for record in records(snapshot, key) if not record.get("isTombstone", False))


def entity_id(record: dict, kind: str) -> str:
    """Read the required ID of an account or payee."""
    value = record.get("entityId")
    if not isinstance(value, str) or not value:
        raise ValueError(f"YNAB {kind} has no valid ID.")
    return value


def name(record: dict, key: str) -> str:
    """Read the display name from the given field."""
    value = record.get(key)
    if not isinstance(value, str):
        raise ValueError(f"Invalid YNAB {key}.")
    return value
