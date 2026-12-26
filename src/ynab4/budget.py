"""Query a consistent local YNAB 4 snapshot."""

from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from heapq import nlargest, nsmallest
from pathlib import Path
from typing import Literal, Self

from ynab4._records import active_records, records
from ynab4.accounts import Account
from ynab4.categories import (
    INCOME_CATEGORIES, Category, CategoryBudget, CategoryInfo, SpecialCategory, read_categories,
)
from ynab4.snapshot import read_snapshot
from ynab4.transactions import Payee, Split, Transaction


@dataclass
class TransactionTotal:
    group: str | None
    count: int = 0
    amount: Decimal = Decimal(0)
    category_id: str | None = None
    master_category: str | None = None


@dataclass(frozen=True)
class CategoryAllocation:
    category: str
    category_id: str | None
    amount: Decimal


@dataclass(frozen=True)
class TransactionRow:
    date: date
    account: str
    payee: str | None
    amount: Decimal
    transaction_amount: Decimal
    is_cleared: bool | None
    allocations: list[CategoryAllocation]


@dataclass(frozen=True)
class _TransactionMatch:
    account: Account
    transaction: Transaction
    allocations: dict[str, Decimal]

    @property
    def amount(self) -> Decimal:
        return sum(self.allocations.values(), Decimal(0))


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

    def list_categories(self) -> list[CategoryInfo]:
        """List spending categories and special transaction filters without calculating activity."""
        categories = [
            CategoryInfo(item.name, item.id, item.master_category)
            for item in self._categories.values()
        ]
        categories.extend(CategoryInfo(label, key) for key, label in INCOME_CATEGORIES.items())
        categories.extend(CategoryInfo(label) for label in SpecialCategory if label not in INCOME_CATEGORIES.values())
        return categories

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
        account_scope: Literal["all", "on_budget", "off_budget"] = "all",
    ) -> list[TransactionTotal]:
        """Sum posted entries over an inclusive date range, counting each parent once per group."""
        if group_by not in (None, "account", "category", "payee"):
            raise ValueError("Unknown transaction grouping.")
        names = self.categories | INCOME_CATEGORIES
        category = _resolve_category(category, names)

        totals: dict[str | None, TransactionTotal] = {}
        if group_by is None:
            totals[None] = self._category_total(None, category)
        matches = self._matching_transactions(account, payee, start, end, account_scope, category)
        for match in matches:
            amounts = match.allocations
            if group_by != "category":
                group = None
                if group_by == "account":
                    group = match.account.name
                elif group_by == "payee" and match.transaction.payee:
                    group = match.transaction.payee.name
                amounts = {group: match.amount}
            for group, amount in amounts.items():
                if group not in totals:
                    if group_by == "category" and group is not None:
                        totals[group] = self._category_total(names.get(group, group), group)
                    else:
                        totals[group] = self._category_total(group, category)
                total = totals[group]
                total.count += 1
                total.amount += amount
        return list(totals.values())

    def list_transactions(
        self, *, account: str | None = None, category: str | None = None, payee: str | None = None,
        start: date | None = None, end: date | None = None,
        account_scope: Literal["all", "on_budget", "off_budget"] = "all",
        order: Literal["newest", "oldest"] = "newest", limit: int = 50,
    ) -> list[TransactionRow]:
        """Return one row per matching posted transaction, ordered by date."""
        if type(limit) is not int or not 1 <= limit <= 200:
            raise ValueError("Limit must be an integer from 1 to 200.")
        if order not in ("newest", "oldest"):
            raise ValueError("Unknown transaction order.")
        names = self.categories | INCOME_CATEGORIES
        category = _resolve_category(category, names)
        matches = self._matching_transactions(account, payee, start, end, account_scope, category)
        select = nlargest if order == "newest" else nsmallest
        rows = []
        for match in select(limit, matches, key=lambda match: match.transaction.date):
            entry = match.transaction
            rows.append(TransactionRow(
                date=entry.date,
                account=match.account.name,
                payee=entry.payee.name if entry.payee else None,
                amount=match.amount,
                transaction_amount=entry.amount,
                is_cleared=entry.is_cleared,
                allocations=[
                    CategoryAllocation(
                        category=names.get(key, key),
                        category_id=None if isinstance(key, SpecialCategory) else key,
                        amount=amount,
                    )
                    for key, amount in match.allocations.items()
                ],
            ))
        return rows

    def _category_total(self, label: str | None, key: str | None) -> TransactionTotal:
        if key is None or isinstance(key, SpecialCategory):
            return TransactionTotal(label)
        category = self._categories.get(key)
        return TransactionTotal(
            label, category_id=key, master_category=category.master_category if category else None
        )

    def _matching_transactions(
        self, account: str | None, payee: str | None, start: date | None, end: date | None,
        account_scope: Literal["all", "on_budget", "off_budget"],
        category: str | None,
    ) -> Iterator[_TransactionMatch]:
        if account_scope not in ("all", "on_budget", "off_budget"):
            raise ValueError("Unknown account scope.")
        if start and end and start > end:
            raise ValueError("Start date must be on or before end date.")
        accounts = self.accounts if account is None else (self.account(account),)
        selected_payee = self.payee(payee) if payee is not None else None
        for current in accounts:
            if account_scope == "on_budget" and current.on_budget is False:
                continue
            if account_scope == "off_budget" and current.on_budget is not False:
                continue
            for entry in current.transactions(payee=selected_payee):
                if entry.date is None:
                    raise ValueError("Incomplete YNAB transaction.")
                if (start and entry.date < start) or (end and entry.date > end):
                    continue
                allocations = defaultdict(Decimal)
                for part in entry._parts():
                    key = _category_key(part, current)
                    if category is None or category == key:
                        allocations[key] += part.amount
                if allocations:
                    yield _TransactionMatch(account=current, transaction=entry, allocations=allocations)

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


def _resolve_category(value: str | None, names: dict[str, str]) -> str | None:
    """Resolve a filter once, giving explicit IDs precedence over display names."""
    if value is None or value in names:
        return value
    matches = [key for key, label in names.items() if label == value]
    if value in (SpecialCategory.TRANSFER, SpecialCategory.OFF_BUDGET, SpecialCategory.UNCATEGORIZED):
        matches.append(SpecialCategory(value))
    if not matches:
        raise ValueError(f"Unknown YNAB category {value!r}.")
    if len(matches) > 1:
        raise ValueError(f"Ambiguous YNAB category {value!r}. Use a category ID from list_categories.")
    return matches[0]


def _category_key(part: Split, account: Account) -> str:
    if part.category_id is not None:
        return part.category_id
    if part.is_transfer:
        return SpecialCategory.TRANSFER
    if account.on_budget is False:
        return SpecialCategory.OFF_BUDGET
    return SpecialCategory.UNCATEGORIZED
