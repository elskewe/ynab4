"""Query a consistent local YNAB 4 snapshot."""

from calendar import monthrange
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from heapq import nlargest, nsmallest
from pathlib import Path
from typing import Literal, Self, TypeVar

from ynab4._records import active_records, records
from ynab4.accounts import Account
from ynab4.categories import (
    SPECIAL_CATEGORIES, SPECIAL_CATEGORY_IDS, Category, CategoryBudget, CategoryInfo, SpecialCategory, read_categories,
)
from ynab4.snapshot import read_snapshot
from ynab4.transactions import Payee, Split, Transaction


_Entity = TypeVar("_Entity", Account, Payee)


@dataclass(frozen=True)
class BudgetSurplus:
    start: date
    through: date
    income: Decimal
    expenses: Decimal
    net_transfers_out: Decimal
    surplus: Decimal
    surplus_rate: Decimal | None

    @classmethod
    def _from_totals(
        cls, start: date, through: date, income: Decimal, expenses: Decimal, net_transfers_out: Decimal,
        *, months: int = 1,
    ) -> Self:
        surplus = income - expenses - net_transfers_out
        rate = surplus / income if income > 0 else None
        return cls(
            start, through, income / months, expenses / months, net_transfers_out / months, surplus / months, rate,
        )


@dataclass(frozen=True)
class LiquidityBuffer:
    through: date
    account_ids: list[str]
    balance: Decimal
    expense_start: date
    expense_end: date
    average_monthly_expenses: Decimal
    months_covered: Decimal | None


@dataclass(frozen=True)
class AccountEffect:
    account_id: str
    name: str
    effect: Decimal


@dataclass(frozen=True)
class NetWorthBreakdown:
    start: date
    through: date
    opening_net_worth: Decimal
    closing_net_worth: Decimal
    change: Decimal
    income: Decimal
    expenses: Decimal
    off_budget: list[AccountEffect]
    starting_balances: list[AccountEffect]

    @property
    def income_minus_expenses(self) -> Decimal:
        return self.income - self.expenses


@dataclass(frozen=True)
class NetWorth:
    through: date
    assets: Decimal
    liabilities: Decimal
    net_worth: Decimal


@dataclass
class TransactionTotal:
    group: str | None
    count: int = 0
    amount: Decimal = Decimal(0)
    category_id: str | None = None
    master_category: str | None = None
    account_id: str | None = None
    payee_id: str | None = None


class TransactionTotalPage(list[TransactionTotal]):
    """Transaction totals with the offset for the next page of groups."""

    next_offset: int | None = None


@dataclass(frozen=True)
class CategoryAllocation:
    category: str
    category_id: str | None
    amount: Decimal
    target_account_id: str | None = None


@dataclass(frozen=True)
class TransactionRow:
    date: date
    account: str
    payee: str | None
    amount: Decimal
    transaction_amount: Decimal
    is_cleared: bool | None
    allocations: list[CategoryAllocation]
    account_id: str | None = None
    payee_id: str | None = None
    frequency: str | None = None
    target_account_id: str | None = None


@dataclass(frozen=True)
class PayeePage:
    result: list[Payee]
    next_offset: int | None


class TransactionPage(list[TransactionRow]):
    """A list of matching transactions with the offset for the next page."""

    next_offset: int | None = None


@dataclass(frozen=True)
class _AllocationKey:
    category: str
    target_account_id: str | None


@dataclass(frozen=True)
class _TransactionMatch:
    account: Account
    transaction: Transaction
    allocations: dict[_AllocationKey, Decimal]

    def category_amounts(self) -> dict[str, Decimal]:
        """Count each category once per entry, even with multiple transfer targets."""
        amounts = defaultdict(Decimal)
        for key, amount in self.allocations.items():
            amounts[key.category] += amount
        return amounts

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

    def list_payees(self, *, search: str | None = None, limit: int = 50, offset: int = 0) -> PayeePage:
        """Find active payees by case-insensitive substring in snapshot order."""
        end_index = _page_end(offset, limit)
        matches = self.payees
        if search:
            term = search.casefold()
            matches = tuple(payee for payee in matches if term in payee.name.casefold())
        return PayeePage(
            result=list(matches[offset:end_index]),
            next_offset=end_index if len(matches) > end_index else None,
        )

    def list_categories(self) -> list[CategoryInfo]:
        """List spending categories and special transaction filters without calculating activity."""
        categories = [
            CategoryInfo(item.name, item.id, item.master_category)
            for item in self._categories.values()
        ]
        categories.extend(CategoryInfo(label, key) for key, label in SPECIAL_CATEGORIES.items())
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
        scheduled = Transaction._by_account(records(snapshot, "scheduledTransactions"), payees_by_id, scheduled=True)
        accounts = tuple(
            Account.from_record(record, posted_by_account=posted, scheduled_by_account=scheduled)
            for record in active_records(snapshot, "accounts")
        )
        return cls(accounts=accounts, payees=payees, _categories=read_categories(snapshot))

    def transaction_totals(
        self, *, account: str | None = None, category: str | None = None, payee: str | None = None,
        account_id: str | None = None, payee_id: str | None = None,
        start: date | None = None, end: date | None = None,
        group_by: Literal["account", "category", "payee"] | None = None,
        account_scope: Literal["all", "on_budget", "off_budget"] = "all",
        cleared: bool | None = None,
        order: Literal["snapshot", "amount_asc", "amount_desc", "count_desc"] = "snapshot",
        limit: int | None = None, offset: int = 0,
    ) -> TransactionTotalPage:
        """Sum posted entries over an inclusive date range, counting each parent once per group."""
        if group_by not in (None, "account", "category", "payee"):
            raise ValueError("Unknown transaction grouping.")
        if order not in ("snapshot", "amount_asc", "amount_desc", "count_desc"):
            raise ValueError("Unknown transaction total order.")
        _validate_offset(offset)
        if group_by is None and offset:
            raise ValueError("An offset requires group_by.")
        end_index = _page_end(offset, limit) if limit is not None else None
        names = self.categories | SPECIAL_CATEGORIES
        category = self._resolve_category(category, names)

        totals: dict[str | None, TransactionTotal] = {}
        if group_by is None:
            totals[None] = self._category_total(None, category)
        matches = self._matching_transactions(
            account, payee, start, end, account_scope, category, account_id=account_id, payee_id=payee_id,
            cleared=cleared,
        )
        for match in matches:
            entity = None
            if group_by == "account":
                entity = match.account
            elif group_by == "payee":
                entity = match.transaction.payee
            group_id = entity.id if entity else None
            amounts = match.category_amounts() if group_by == "category" else {group_id: match.amount}
            for key, amount in amounts.items():
                if key not in totals:
                    if group_by == "category" and key is not None:
                        totals[key] = self._category_total(names.get(key, key), key)
                    else:
                        total = self._category_total(entity.name if entity else None, category)
                        if group_by == "account":
                            total.account_id = group_id
                        else:
                            total.payee_id = group_id
                        totals[key] = total
                total = totals[key]
                total.count += 1
                total.amount += amount
        rows = list(totals.values())
        # Stable sorting preserves first appearance for ties across pages.
        if order == "count_desc":
            rows.sort(key=lambda row: row.count, reverse=True)
        elif order in ("amount_asc", "amount_desc"):
            rows.sort(key=lambda row: row.amount, reverse=order == "amount_desc")
        page = TransactionTotalPage(rows[offset:end_index])
        if end_index is not None and len(rows) > end_index:
            page.next_offset = end_index
        return page

    def list_transactions(
        self, *, account: str | None = None, category: str | None = None, payee: str | None = None,
        account_id: str | None = None, payee_id: str | None = None,
        start: date | None = None, end: date | None = None,
        account_scope: Literal["all", "on_budget", "off_budget"] = "all",
        cleared: bool | None = None,
        order: Literal["newest", "oldest"] = "newest", limit: int = 50, offset: int = 0,
        scheduled: bool = False,
    ) -> TransactionPage:
        """List posted entries by default, or saved schedules when scheduled=True."""
        end_index = _page_end(offset, limit)
        if order not in ("newest", "oldest"):
            raise ValueError("Unknown transaction order.")
        names = self.categories | SPECIAL_CATEGORIES
        category = self._resolve_category(category, names, scheduled=scheduled)
        matches = self._matching_transactions(
            account, payee, start, end, account_scope, category, account_id=account_id, payee_id=payee_id,
            scheduled=scheduled, cleared=cleared,
        )
        select = nlargest if order == "newest" else nsmallest
        # Stable ordering keeps same-day entries in snapshot order across pages.
        selected = select(end_index + 1, matches, key=lambda match: match.transaction.date)
        rows = TransactionPage()
        if len(selected) > end_index:
            rows.next_offset = end_index
        for match in selected[offset:end_index]:
            entry = match.transaction
            rows.append(TransactionRow(
                date=entry.date,
                account=match.account.name,
                account_id=match.account.id,
                payee_id=entry.payee.id if entry.payee else None,
                payee=entry.payee.name if entry.payee else None,
                amount=match.amount,
                transaction_amount=entry.amount,
                is_cleared=entry.is_cleared,
                frequency=entry.frequency,
                target_account_id=entry.target_account_id,
                allocations=[
                    CategoryAllocation(
                        category=names.get(key.category, key.category),
                        category_id=key.category,
                        target_account_id=key.target_account_id,
                        amount=amount,
                    )
                    for key, amount in match.allocations.items()
                ],
            ))
        return rows

    def _resolve_category(self, value: str | None, names: dict[str, str], *, scheduled: bool = False) -> str | None:
        """Resolve active and historical IDs before looking up display names."""
        if isinstance(value, SpecialCategory):
            return SPECIAL_CATEGORY_IDS[value]
        if value is None or value in names:
            return value
        # Removed categories can still appear in entries and individual split parts.
        if any(
            part.category_id == value
            for account in self.accounts
            for entry in (account.scheduled_transactions() if scheduled else account.transactions())
            for part in entry.splits or (entry,)
        ):
            return value
        matches = [key for key, label in names.items() if label == value]
        if not matches:
            raise ValueError(f"Unknown YNAB category {value!r}.")
        if len(matches) > 1:
            raise ValueError(f"Ambiguous YNAB category {value!r}. Use a category ID from list_categories.")
        return matches[0]

    def _category_total(self, label: str | None, key: str | None) -> TransactionTotal:
        if key is None:
            return TransactionTotal(label)
        category = self._categories.get(key)
        return TransactionTotal(
            label, category_id=key, master_category=category.master_category if category else None
        )

    def _matching_transactions(
        self, account: str | None, payee: str | None, start: date | None, end: date | None,
        account_scope: Literal["all", "on_budget", "off_budget"],
        category: str | None, *, account_id: str | None, payee_id: str | None,
        cleared: bool | None, scheduled: bool = False,
    ) -> Iterator[_TransactionMatch]:
        if cleared is not None and not isinstance(cleared, bool):
            raise ValueError("Cleared must be a boolean or None.")
        if scheduled and cleared is not None:
            raise ValueError("Clearing status applies only to posted transactions.")
        if account_scope not in ("all", "on_budget", "off_budget"):
            raise ValueError("Unknown account scope.")
        if start and end and start > end:
            raise ValueError("Start date must be on or before end date.")
        accounts = self.accounts
        if account is not None or account_id is not None:
            accounts = (self.account(account, account_id=account_id),)
        selected_payee = None
        if payee is not None or payee_id is not None:
            selected_payee = self.payee(payee, payee_id=payee_id)
        for current in accounts:
            if account_scope == "on_budget" and current.on_budget is False:
                continue
            if account_scope == "off_budget" and current.on_budget is not False:
                continue
            entries = current.scheduled_transactions if scheduled else current.transactions
            for entry in entries(payee=selected_payee):
                if entry.date is None:
                    raise ValueError("Incomplete YNAB transaction.")
                if (start and entry.date < start) or (end and entry.date > end):
                    continue
                if cleared is not None and entry.is_cleared is not cleared:
                    continue
                allocations = defaultdict(Decimal)
                for part in entry._parts():
                    part_category = _category_key(part, current)
                    if category is None or category == part_category:
                        key = _AllocationKey(category=part_category, target_account_id=part.target_account_id)
                        allocations[key] += part.amount
                if allocations:
                    yield _TransactionMatch(account=current, transaction=entry, allocations=allocations)

    def budget_surplus_trend(
        self, start: date | None = None, end: date | None = None, *, average: bool = False,
    ) -> list[BudgetSurplus]:
        """Return monthly budget surplus or one row of monthly averages for the inclusive date range."""
        bounds = self._monthly_report_dates(start, end)
        if bounds is None:
            return []
        start, end = bounds
        income = defaultdict(Decimal)
        expenses = defaultdict(Decimal)
        net_transfers_out = defaultdict(Decimal)
        off_budget_ids = {account.id for account in self.accounts if account.on_budget is False}
        for match in self._matching_transactions(
            None, None, start, end, "on_budget", None,
            account_id=None, payee_id=None, cleared=None,
        ):
            payee = match.transaction.payee
            if payee and payee.name.casefold() == "starting balance":
                continue
            month = match.transaction.date.replace(day=1)
            for key, amount in match.allocations.items():
                if key.target_account_id is not None:
                    if key.target_account_id in off_budget_ids:
                        net_transfers_out[month] -= amount
                    continue
                category = SPECIAL_CATEGORIES.get(key.category)
                if category in (SpecialCategory.CURRENT_INCOME, SpecialCategory.DEFERRED_INCOME):
                    income[month] += amount
                elif category in (None, SpecialCategory.UNCATEGORIZED):
                    expenses[month] -= amount

        if average:
            months = (end.year - start.year) * 12 + end.month - start.month + 1
            return [BudgetSurplus._from_totals(
                start, end, sum(income.values(), Decimal(0)), sum(expenses.values(), Decimal(0)),
                sum(net_transfers_out.values(), Decimal(0)), months=months,
            )]

        rows = []
        for first, through in _monthly_periods(start, end):
            month = first.replace(day=1)
            rows.append(BudgetSurplus._from_totals(
                first, through, income[month], expenses[month], net_transfers_out[month],
            ))
        return rows

    def liquidity_buffer(
        self, *, account_ids: list[str] | None = None, months: int = 3, through: date | None = None,
    ) -> LiquidityBuffer:
        """Compare working balances through a date with net spending in preceding full months."""
        through = through or date.today()
        elapsed_months = (through.year - 1) * 12 + through.month - 1
        if type(months) is not int or not 1 <= months <= elapsed_months:
            raise ValueError("Months must be positive and within the supported date range.")
        expense_end = through.replace(day=1) - timedelta(days=1)
        year, month = divmod(elapsed_months - months, 12)
        expense_start = date(year + 1, month + 1, 1)

        if account_ids is None:
            accounts = [account for account in self.accounts if account.is_liquid]
        else:
            if len(set(account_ids)) != len(account_ids):
                raise ValueError("Duplicate account IDs.")
            accounts = [self.account(account_id=key) for key in account_ids]
        if not accounts:
            raise ValueError("No liquid accounts selected. Specify account_ids.")
        balance = sum((account.working_balance(through=through) for account in accounts), Decimal(0))

        expenses = Decimal(0)
        for match in self._matching_transactions(
            None, None, expense_start, expense_end, "on_budget", None,
            account_id=None, payee_id=None, cleared=None,
        ):
            for key, amount in match.allocations.items():
                if key.target_account_id is None and key.category not in SPECIAL_CATEGORIES:
                    expenses -= amount
        return LiquidityBuffer(
            through=through, account_ids=[account.id for account in accounts], balance=balance,
            expense_start=expense_start, expense_end=expense_end,
            average_monthly_expenses=expenses / months,
            months_covered=balance * months / expenses if expenses > 0 else None,
        )

    def net_worth(self, start: date | None = None, end: date | None = None) -> list[NetWorth]:
        """Return monthly net worth across all active accounts.

        The month of start selects the first row. Each balance includes prior history
        through month-end, with the final balance capped at the inclusive end date.
        """
        bounds = self._monthly_report_dates(start, end)
        if bounds is None:
            return []
        start, end = bounds
        rows = []
        for _, through in _monthly_periods(start, end):
            assets = liabilities = Decimal(0)
            for account in self.accounts:
                balance = account.working_balance(through=through)
                if balance < 0:
                    liabilities -= balance
                else:
                    assets += balance
            rows.append(NetWorth(through, assets, liabilities, assets - liabilities))
        return rows

    def net_worth_breakdown(
        self, start: date | None = None, end: date | None = None, *, aggregate: bool = False,
    ) -> list[NetWorthBreakdown]:
        """Explain monthly or period changes in net worth across all active accounts."""
        bounds = self._monthly_report_dates(start, end)
        if bounds is None:
            return []
        start, end = bounds
        opening = Decimal(0)
        if start > date.min:
            before = start - timedelta(days=1)
            opening = self.net_worth(before, before)[0].net_worth

        totals = defaultdict(lambda: defaultdict(Decimal))
        for match in self._matching_transactions(
            None, None, start, end, "all", None, account_id=None, payee_id=None, cleared=None,
        ):
            period = start if aggregate else match.transaction.date.replace(day=1)
            for key, amount in match.allocations.items():
                if key.target_account_id is not None:
                    continue
                totals[period][_breakdown_group(match, key)] += amount

        accounts = {account.id: account.name for account in self.accounts}
        rows = []
        balances = self.net_worth(end if aggregate else start, end)
        for balance in balances:
            period = start if aggregate else balance.through.replace(day=1)
            amounts = totals[period]
            income = amounts["income", None]
            expenses = -amounts["expense", None]
            off_budget = []
            starting_balances = []
            for (kind, account_id), effect in amounts.items():
                if not effect or account_id is None:
                    continue
                entry = AccountEffect(account_id, accounts[account_id], effect)
                if kind == "off_budget":
                    off_budget.append(entry)
                else:
                    starting_balances.append(entry)
            change = balance.net_worth - opening
            explained = income - expenses + sum(entry.effect for entry in off_budget + starting_balances)
            if explained != change:
                raise ValueError(f"Net worth breakdown does not reconcile through {balance.through}.")
            rows.append(NetWorthBreakdown(
                start=max(start, period), through=balance.through, opening_net_worth=opening,
                closing_net_worth=balance.net_worth, change=change, income=income, expenses=expenses,
                off_budget=off_budget, starting_balances=starting_balances,
            ))
            opening = balance.net_worth
        return rows

    def _monthly_report_dates(self, start: date | None, end: date | None) -> tuple[date, date] | None:
        """Default missing dates to the first and last months of posted history."""
        if start is not None and end is not None:
            if start > end:
                raise ValueError("Start date must be on or before end date.")
            return start, end

        history = self.posted_date_range()
        if history is None:
            return None
        first, last = history
        start = start or first.replace(day=1)
        if end is None:
            end = last.replace(day=monthrange(last.year, last.month)[1])
        return (start, end) if start <= end else None

    def posted_date_range(self) -> tuple[date, date] | None:
        """Return the earliest and latest dated posted entries across active accounts."""
        dates = [
            entry.date for account in self.accounts for entry in account.transactions()
            if entry.date is not None
        ]
        return (min(dates), max(dates)) if dates else None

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

    def account(self, name: str | None = None, *, account_id: str | None = None) -> Account:
        """Find a unique active account by exact name or ID."""
        return _lookup(self.accounts, "account", name, account_id)

    def payee(self, name: str | None = None, *, payee_id: str | None = None) -> Payee:
        """Find a unique active payee by exact name or ID."""
        return _lookup(self.payees, "payee", name, payee_id)


def _breakdown_group(match: _TransactionMatch, key: _AllocationKey) -> tuple[str, str | None]:
    """Classify a non-transfer allocation for the net worth breakdown."""
    payee = match.transaction.payee
    if payee and payee.name.casefold() == "starting balance":
        return "starting_balance", match.account.id
    if match.account.on_budget is False:
        return "off_budget", match.account.id
    category = SPECIAL_CATEGORIES.get(key.category)
    if category in (SpecialCategory.CURRENT_INCOME, SpecialCategory.DEFERRED_INCOME):
        return "income", None
    return "expense", None


def _monthly_periods(start: date, end: date) -> Iterator[tuple[date, date]]:
    """Yield inclusive calendar months clipped to the requested dates."""
    while True:
        through = min(end, start.replace(day=monthrange(start.year, start.month)[1]))
        yield start, through
        if through == end:
            return
        start = through + timedelta(days=1)


def _validate_offset(offset: int) -> None:
    if type(offset) is not int or offset < 0:
        raise ValueError("Offset must be a non-negative integer.")


def _page_end(offset: int, limit: int) -> int:
    _validate_offset(offset)
    if type(limit) is not int or not 1 <= limit <= 200:
        raise ValueError("Limit must be an integer from 1 to 200.")
    return offset + limit


def _lookup(items: tuple[_Entity, ...], kind: str, name: str | None, entity_id: str | None) -> _Entity:
    if (name is None) == (entity_id is None):
        raise ValueError(f"Provide exactly one of {kind} or {kind}_id.")
    if entity_id is not None:
        matches = [item for item in items if item.id == entity_id]
        if len(matches) != 1:
            raise ValueError(f"Expected exactly one active YNAB {kind} with ID {entity_id!r}.")
    else:
        matches = [item for item in items if item.name == name]
        if len(matches) != 1:
            raise ValueError(f"Expected exactly one active YNAB {kind} named {name!r}. Use {kind}_id for duplicates.")
    return matches[0]


def _category_key(part: Split, account: Account) -> str:
    if part.category_id is not None:
        return part.category_id
    if part.is_transfer:
        return SPECIAL_CATEGORY_IDS[SpecialCategory.TRANSFER]
    if account.on_budget is False:
        return SPECIAL_CATEGORY_IDS[SpecialCategory.OFF_BUDGET]
    return SPECIAL_CATEGORY_IDS[SpecialCategory.UNCATEGORIZED]
