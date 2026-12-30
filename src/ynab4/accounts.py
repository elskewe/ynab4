"""Account queries and balances for a saved YNAB 4 budget."""

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Self

from ynab4._records import entity_id, name
from ynab4.transactions import Payee, Transaction


@dataclass(frozen=True)
class Account:
    """An active account with its posted and scheduled transactions."""

    name: str
    id: str
    on_budget: bool | None
    hidden: bool | None
    _posted: tuple[Transaction, ...] = field(repr=False)
    _scheduled: tuple[Transaction, ...] = field(repr=False)
    account_type: str | None = None

    @classmethod
    def from_record(
        cls,
        record: dict,
        *,
        posted_by_account: Mapping[str, Sequence[Transaction]] | None = None,
        scheduled_by_account: Mapping[str, Sequence[Transaction]] | None = None,
    ) -> Self:
        """Read an active account and attach its entries from the optional transaction indexes."""
        account_id = entity_id(record, "account")
        return cls(
            name=name(record, "accountName"),
            id=account_id,
            on_budget=record.get("onBudget"),
            hidden=record.get("hidden"),
            account_type=record.get("accountType"),
            _posted=tuple((posted_by_account or {}).get(account_id, ())),
            _scheduled=tuple((scheduled_by_account or {}).get(account_id, ())),
        )

    @property
    def is_liquid(self) -> bool:
        return self.account_type in ("Checking", "Savings", "Cash")

    def transactions(
        self, *, payee: Payee | None = None, on: date | None = None, include_deleted: bool = False
    ) -> Iterator[Transaction]:
        """Yield posted entries, optionally filtering by payee and date."""
        return _select(self._posted, payee, on, include_deleted)

    def scheduled_transactions(
        self, *, payee: Payee | None = None, on: date | None = None, include_deleted: bool = False
    ) -> Iterator[Transaction]:
        """Yield scheduled entries, optionally filtering by payee and date."""
        return _select(self._scheduled, payee, on, include_deleted)

    def cleared_balance(self, *, through: date | None = None, reject_later_cleared: bool = False) -> Decimal:
        """Sum cleared and reconciled posted entries through the inclusive cutoff.

        By default, ignore entries dated after through, or include all dates if through is None.
        For reconciliation, set reject_later_cleared=True to raise ValueError if any cleared
        or reconciled entry is dated after through. This option requires a cutoff date.
        Uncleared entries never contribute to the cleared balance.
        """
        if reject_later_cleared and through is None:
            raise ValueError("A cutoff date is required to reject later cleared transactions.")
        return self._balance(through, include_uncleared=False, reject_later_cleared=reject_later_cleared)

    def working_balance(self, *, through: date | None = None) -> Decimal:
        """Sum all posted entries, including uncleared ones, through the inclusive cutoff."""
        return self._balance(through, include_uncleared=True)

    def _balance(self, through: date | None, *, include_uncleared: bool, reject_later_cleared: bool = False) -> Decimal:
        balance = Decimal(0)
        for position, transaction in enumerate(self.transactions(), start=1):
            if transaction.date is None or transaction.amount is None:
                raise ValueError(f"Incomplete transaction in YNAB account {self.name!r}.")
            later = through is not None and transaction.date > through
            if later and not reject_later_cleared:
                continue
            issue = transaction.balance_issue
            if issue:
                raise ValueError(
                    f"Unsupported YNAB transaction structure at posted entry {position}: {issue}."
                )
            if transaction.is_cleared is None:
                raise ValueError(f"Missing clearing status in YNAB account {self.name!r}.")
            if not transaction.is_cleared and not include_uncleared:
                continue
            if later:
                raise ValueError(f"YNAB account {self.name!r} has a future-dated cleared transaction; review it first.")
            amount = transaction.amount
            if amount != amount.quantize(Decimal("0.01")):
                raise ValueError(f"Transaction in {self.name!r} has fractions of a cent.")
            balance += amount
        return balance


def _select(
    entries: tuple[Transaction, ...], payee: Payee | None, on: date | None, include_deleted: bool
) -> Iterator[Transaction]:
    """Select matching entries, excluding undated records from date queries."""
    for entry in entries:
        if entry.is_deleted and not include_deleted:
            continue
        if payee is not None and entry.payee != payee:
            continue
        if on is not None and entry.date != on:
            continue
        yield entry
