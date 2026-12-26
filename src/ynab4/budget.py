"""Query a consistent local YNAB 4 snapshot."""

from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Literal, Self

from ynab4._records import active_records, records
from ynab4.accounts import Account
from ynab4.categories import INCOME_CATEGORIES, Category, CategoryBudget, SpecialCategory, read_categories
from ynab4.snapshot import read_snapshot
from ynab4.transactions import Payee, Split, Transaction


@dataclass
class TransactionTotal:
    group: str | None
    count: int = 0
    amount: Decimal = Decimal(0)


@dataclass(frozen=True)
class Budget:
    """The active accounts, payees and categories from one saved budget."""

    accounts: tuple[Account, ...] = field(repr=False)
    payees: tuple[Payee, ...] = field(repr=False)
    _categories: dict[str, Category] = field(default_factory=dict, repr=False, hash=False)

    @property
    def categories(self) -> dict[str, str]:
        """Map active spending category IDs to their display names."""
        return {key: category.name for key, category in self._categories.items()}

    def __repr__(self) -> str:
        """Summarize active records for the Python prompt and print()."""
        posted = sum(1 for account in self.accounts for _ in account.transactions())
        scheduled = sum(1 for account in self.accounts for _ in account.scheduled_transactions())
        return (
            f"Budget(accounts={len(self.accounts)}, payees={len(self.payees)}, "
            f"transactions={posted}, scheduled_transactions={scheduled})"
        )

    @classmethod
    def open(cls, path: str | Path, *, require_closed: bool = False) -> Self:
        """Read a .ynab4 directory, optionally checking for a running YNAB 4 process on Windows."""
        snapshot = read_snapshot(path, require_closed=require_closed)
        payees = tuple(Payee.from_record(record) for record in active_records(snapshot, "payees"))
        payees_by_id = {payee.id: payee for payee in payees}
        posted = Transaction._by_account(records(snapshot, "transactions"), payees_by_id)
        scheduled = Transaction._by_account(records(snapshot, "scheduledTransactions"), payees_by_id)
        accounts = tuple(
            Account.from_record(record, posted_by_account=posted, scheduled_by_account=scheduled)
            for record in active_records(snapshot, "accounts")
        )
        return cls(accounts=accounts, payees=payees, _categories=read_categories(snapshot))

    def transaction_totals(
        self, *, account: str | None = None, category: str | None = None, payee: str | None = None,
        start: date | None = None, end: date | None = None,
        group_by: Literal["account", "category", "payee"] | None = None,
    ) -> list[TransactionTotal]:
        """Sum posted entries over an inclusive date range, counting each parent once per group."""
        if group_by not in (None, "account", "category", "payee"):
            raise ValueError("Unknown transaction grouping.")
        names = self.categories | INCOME_CATEGORIES
        labels = {*SpecialCategory, *names.values()}
        if category is not None and category not in names and category not in labels:
            raise ValueError(f"Unknown YNAB category {category!r}.")

        totals = {None: TransactionTotal(None)} if group_by is None else {}
        for current, entry in self._matching_transactions(account, payee, start, end):
            amounts = _group_amounts(entry, current, names, category, group_by)
            for group, amount in amounts.items():
                total = totals.setdefault(group, TransactionTotal(group))
                total.count += 1
                total.amount += amount
        return list(totals.values())

    def _matching_transactions(
        self, account: str | None, payee: str | None, start: date | None, end: date | None,
    ) -> Iterator[tuple[Account, Transaction]]:
        if start and end and start > end:
            raise ValueError("Start date must be on or before end date.")
        accounts = self.accounts if account is None else (self.account(account),)
        selected_payee = self.payee(payee) if payee is not None else None
        for current in accounts:
            for entry in current.transactions(payee=selected_payee):
                if entry.date is None:
                    raise ValueError("Incomplete YNAB transaction.")
                if (start and entry.date < start) or (end and entry.date > end):
                    continue
                yield current, entry

    def monthly_budget(self, month: date) -> list[CategoryBudget]:
        """Return category amounts for the calendar month containing the given date."""
        month = month.replace(day=1)
        activity = {key: defaultdict(Decimal) for key in self._categories}
        for account in self.accounts:
            if account.on_budget is False:
                continue
            for entry in account.transactions():
                if entry.date is None:
                    raise ValueError("Incomplete YNAB transaction.")
                start = entry.date.replace(day=1)
                if start <= month:
                    for category_id, amount in entry.allocations().items():
                        if category_id in activity:
                            activity[category_id][start] += amount
        return [category.monthly_budget(month, activity[category.id]) for category in self._categories.values()]

    def account(self, name: str) -> Account:
        """Find the unique active account with this name."""
        matches = [account for account in self.accounts if account.name == name]
        if len(matches) != 1:
            raise ValueError(f"Expected exactly one active YNAB account named {name!r}.")
        return matches[0]

    def payee(self, name: str) -> Payee:
        """Find the unique active payee with this name."""
        matches = [payee for payee in self.payees if payee.name == name]
        if len(matches) != 1:
            raise ValueError(f"Expected exactly one active YNAB payee named {name!r}.")
        return matches[0]


def _category_label(part: Split, account: Account, names: dict[str, str]) -> str:
    if part.category_id is not None:
        return names.get(part.category_id, part.category_id)
    if part.is_transfer:
        return SpecialCategory.TRANSFER
    if account.on_budget is False:
        return SpecialCategory.OFF_BUDGET
    return SpecialCategory.UNCATEGORIZED


def _group_amounts(
    entry: Transaction, account: Account, names: dict[str, str], category: str | None, group_by: str | None,
) -> dict[str | None, Decimal]:
    """Combine matching split parts before counting the parent once per group."""
    group = None
    if group_by == "account":
        group = account.name
    elif group_by == "payee" and entry.payee:
        group = entry.payee.name

    amounts = defaultdict(Decimal)
    for part in entry._parts():
        label = _category_label(part, account, names)
        if category is None or category in (label, part.category_id):
            amounts[label if group_by == "category" else group] += part.amount
    return amounts
