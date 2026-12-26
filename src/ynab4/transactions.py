"""Read-only views of YNAB 4 payees and transactions."""

import datetime
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from typing import Self

from ynab4._records import entity_id, name


@dataclass(frozen=True)
class Payee:
    """An active payee in a saved budget."""

    id: str
    name: str

    @classmethod
    def from_record(cls, record: dict) -> Self:
        """Read an active payee's ID and display name."""
        return cls(id=entity_id(record, "payee"), name=name(record, "name"))


@dataclass(frozen=True)
class Transaction:
    """A posted or scheduled entry, including imports that retain only their FITID."""

    date: datetime.date | None
    amount: Decimal | None
    payee: Payee | None
    fitid: str | None
    is_deleted: bool
    is_cleared: bool | None
    balance_issue: str | None = None

    @classmethod
    def _by_account(cls, records: list[dict], payees: dict[str, Payee]) -> dict[str, list[Self]]:
        """Resolve payees and index entries once, retaining deleted imports with an account ID."""
        entries = defaultdict(list)
        for record in records:
            account_id = record.get("accountId")
            if not isinstance(account_id, str):
                if record.get("isTombstone") is True:
                    continue
                raise ValueError("A YNAB transaction has no valid account ID.")
            payee_id = record.get("payeeId")
            payee = payees.get(payee_id) if isinstance(payee_id, str) else None
            entries[account_id].append(cls.from_record(record, payee))
        return entries

    @classmethod
    def from_record(cls, record: dict, payee: Payee | None) -> Self:
        """Parse a YNAB entry and check whether its amount can be used in a balance."""
        deleted = record.get("isTombstone", False)
        if not isinstance(deleted, bool):
            raise ValueError("Invalid transaction deletion status in YNAB snapshot.")
        fitid = record.get("FITID")
        if not isinstance(fitid, str):
            fitid = None

        # Deleted records and FITID-only imports can lack both the date and amount.
        id_only = fitid is not None and "date" not in record and "amount" not in record
        if id_only or (deleted and ("date" not in record or "amount" not in record)):
            return cls(
                date=None, amount=None, payee=payee, fitid=fitid, is_deleted=deleted, is_cleared=None
            )

        try:
            day = datetime.date.fromisoformat(record["date"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("Invalid YNAB transaction date.") from exc

        amount = _amount(record)

        status = record.get("cleared")
        if status not in (None, "Cleared", "Reconciled", "Uncleared"):
            raise ValueError("Unknown YNAB transaction clearing status.")
        return cls(
            date=day,
            amount=amount,
            payee=payee,
            fitid=fitid,
            is_deleted=deleted,
            is_cleared=None if status is None else status != "Uncleared",
            balance_issue=_balance_issue(record, amount),
        )


def _amount(record: dict) -> Decimal:
    value = record.get("amount")
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        raise ValueError("YNAB transaction must have a numeric amount.")
    amount = Decimal(str(value))
    if not amount.is_finite():
        raise ValueError("YNAB transaction amount must be finite.")
    return amount


def _balance_issue(record: dict, amount: Decimal) -> str | None:
    """Check that the parent amount represents the whole entry without double counting."""
    if record.get("entityType") != "transaction":
        return f"unexpected entityType {record.get('entityType')!r}"
    if record.get("matchedTransactions"):
        return "matchedTransactions present"
    parts = record.get("subTransactions")
    if parts is None or parts == []:
        return None
    if not isinstance(parts, list):
        return "invalid subTransactions"
    total = Decimal(0)
    for part in parts:
        if not isinstance(part, dict) or not isinstance(part.get("isTombstone", False), bool):
            return "invalid split entry"
        if part.get("isTombstone") is True:
            continue
        try:
            total += _amount(part)
        except ValueError:
            return "invalid split amount"
    if total != amount:
        return "split amounts do not sum to the parent amount"
    return None
