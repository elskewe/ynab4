"""Read-only views of YNAB 4 payees and transactions."""

import datetime
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from typing import NamedTuple, Self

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


class Split(NamedTuple):
    """One active part of a split transaction."""

    category_id: str | None
    amount: Decimal
    is_transfer: bool = False
    target_account_id: str | None = None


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
    category_id: str | None = None
    splits: tuple[Split, ...] = ()
    is_transfer: bool = False
    frequency: str | None = None
    target_account_id: str | None = None

    @classmethod
    def _by_account(
        cls, records: list[dict], payees: dict[str, Payee], *, scheduled: bool = False,
    ) -> dict[str, list[Self]]:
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
            entries[account_id].append(cls.from_record(record, payee, scheduled=scheduled))
        return entries

    @classmethod
    def from_record(cls, record: dict, payee: Payee | None, *, scheduled: bool = False) -> Self:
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

        day = _date(record)
        amount = _amount(record)
        issue = _balance_issue(record, amount, day, scheduled=scheduled)
        frequency = record.get("frequency") if scheduled else None
        if frequency is not None and not isinstance(frequency, str):
            raise ValueError("Invalid YNAB schedule frequency.")
        try:
            splits = _splits(record.get("subTransactions"), amount)
        except ValueError as exc:
            splits = ()
            issue = issue or str(exc)

        target = _target_account_id(record)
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
            balance_issue=issue,
            category_id=record.get("categoryId"),
            splits=splits,
            is_transfer=target is not None,
            target_account_id=target,
            frequency=frequency,
        )

    def _parts(self) -> tuple[Split, ...]:
        """Use the parent as the sole part of a transaction without splits."""
        if self.amount is None:
            raise ValueError("Incomplete YNAB transaction.")
        if self.balance_issue:
            raise ValueError(f"Unsupported YNAB transaction structure: {self.balance_issue}.")
        return self.splits or (Split(self.category_id, self.amount, self.is_transfer, self.target_account_id),)

    def allocations(self) -> dict[str | None, Decimal]:
        """Return signed amounts by category, combining repeated parts of a split."""
        amounts = defaultdict(Decimal)
        for split in self._parts():
            amounts[split.category_id] += split.amount
        return dict(amounts)


def _target_account_id(record: dict) -> str | None:
    target = record.get("targetAccountId")
    if target is not None and not isinstance(target, str):
        raise ValueError("Invalid YNAB transfer target account ID.")
    return target or None


def _date(record: dict) -> datetime.date:
    try:
        return datetime.date.fromisoformat(record["date"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("Invalid YNAB transaction date.") from exc


def _amount(record: dict) -> Decimal:
    value = record.get("amount")
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        raise ValueError("YNAB transaction must have a numeric amount.")
    amount = Decimal(str(value))
    if not amount.is_finite():
        raise ValueError("YNAB transaction amount must be finite.")
    return amount


def _balance_issue(record: dict, amount: Decimal, day: datetime.date, *, scheduled: bool) -> str | None:
    """Check that the parent amount represents the whole entry without double counting."""
    entity_type = record.get("entityType")
    if entity_type != "transaction" and not (scheduled and entity_type == "scheduledTransaction"):
        return f"unexpected entityType {record.get('entityType')!r}"
    matches = record.get("matchedTransactions")
    if matches is not None and matches != []:
        if not _valid_match(record, matches, amount, day):
            return "invalid matchedTransactions"
    return None


def _splits(parts: object, amount: Decimal) -> tuple[Split, ...]:
    """Parse active split parts and verify their sum against the parent amount."""
    if parts is None or parts == []:
        return ()
    if not isinstance(parts, list):
        raise ValueError("invalid subTransactions")
    splits = []
    for part in parts:
        if not isinstance(part, dict) or not isinstance(part.get("isTombstone", False), bool):
            raise ValueError("invalid split entry")
        if part.get("isTombstone") is True:
            continue
        try:
            value = _amount(part)
        except ValueError as exc:
            raise ValueError("invalid split amount") from exc
        target = _target_account_id(part)
        splits.append(Split(
            category_id=part.get("categoryId"),
            amount=value,
            is_transfer=target is not None,
            target_account_id=target,
        ))
    if sum(split.amount for split in splits) != amount:
        raise ValueError("split amounts do not sum to the parent amount")
    return tuple(splits)


def _valid_match(parent: dict, matches: object, amount: Decimal, day: datetime.date) -> bool:
    """Verify an imported entry matched to a manual entry before counting the parent once."""
    if not isinstance(matches, list) or len(matches) != 2:
        return False
    first, second = matches
    try:
        parent_id = entity_id(parent, "transaction")
        first_date = _matched_date(first, parent_id, parent.get("accountId"), amount)
        second_date = _matched_date(second, parent_id, parent.get("accountId"), amount)
    except ValueError:
        return False
    if first["entityId"] == second["entityId"]:
        return False
    imported = (first.get("source") == "Imported", second.get("source") == "Imported")
    return imported.count(True) == 1 and day in (first_date, second_date)


def _matched_date(match: object, parent_id: str, account_id: object, amount: Decimal) -> datetime.date:
    """Validate one matched record and return its date for comparison with the parent."""
    if not isinstance(match, dict) or match.get("entityType") != "matchedTransaction":
        raise ValueError("Invalid matched transaction.")
    if match.get("isTombstone", False) is not False:
        raise ValueError("Deleted matched transaction.")
    if match.get("parentTransactionIdIfMatched") != parent_id or match.get("accountId") != account_id:
        raise ValueError("Matched transaction belongs to a different parent or account.")
    entity_id(match, "matched transaction")
    if _amount(match) != amount:
        raise ValueError("Matched amount differs from the parent amount.")
    if match.get("cleared") not in ("Uncleared", "Cleared", "Reconciled"):
        raise ValueError("Invalid matched transaction clearing status.")
    return _date(match)
