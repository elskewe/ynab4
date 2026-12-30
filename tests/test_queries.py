"""Synthetic category and transaction queries."""

import json
from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from ynab4 import AccountEffect, Budget, BudgetSurplus, CategoryBudget, NetWorth, SpecialCategory, TransactionTotal


def test_budget_surplus_trend(query_budget):
    snapshot = query_budget / "data/device/Budget.yfull"
    data = json.loads(snapshot.read_text())
    data["payees"].append({"entityId": "opening", "name": "Starting Balance"})
    entry = data["transactions"][0]
    income = {**entry, "categoryId": "Category/__ImmediateIncome__"}
    data["transactions"].extend([
        {**income, "payeeId": "opening", "amount": 500},
        {**income, "amount": 25},
        {**income, "date": "2026-12-01", "categoryId": "Category/__DeferredIncome__", "amount": 15},
        {**entry, "date": "2026-12-01", "amount": 2.35},
        {**entry, "date": "2026-12-01", "amount": -50, "targetAccountId": "c"},
        {**income, "date": "2027-02-01", "amount": -5},
    ])
    data["accounts"].append({"entityId": "c", "accountName": "Savings", "onBudget": True})
    snapshot.write_text(json.dumps(data))
    saved = Budget.open(query_budget)
    history = saved.budget_surplus_trend()
    assert history == [
        BudgetSurplus(date(2026, 11, 1), date(2026, 11, 30), 25, 10, 0, 15, Decimal("0.6")),
        BudgetSurplus(date(2026, 12, 1), date(2026, 12, 31), 15, 12, 0, 3, Decimal("0.2")),
        BudgetSurplus(date(2027, 1, 1), date(2027, 1, 31), 0, 0, 0, 0, None),
        BudgetSurplus(date(2027, 2, 1), date(2027, 2, 28), -5, 0, 0, -5, None),
    ]
    day = date(2026, 12, 1)
    assert saved.budget_surplus_trend(day, day) == [BudgetSurplus(day, day, 15, 10, 0, 5, Decimal(5) / 15)]
    assert saved.budget_surplus_trend(average=True) == [
        BudgetSurplus(date(2026, 11, 1), date(2027, 2, 28), Decimal("8.75"), Decimal("5.5"),
                      0, Decimal("3.25"), Decimal(13) / 35),
    ]
    with pytest.raises(ValueError):
        saved.budget_surplus_trend(day, date(2026, 11, 30))


def test_budget_surplus_ignores_reserved_category_ids(query_budget):
    snapshot = query_budget / "data/device/Budget.yfull"
    data = json.loads(snapshot.read_text())
    entry = data["transactions"][0]
    data["transactions"] = [
        {**entry, "categoryId": "ynab4:transfer"},
        {**entry, "categoryId": "ynab4:off-budget"},
    ]
    snapshot.write_text(json.dumps(data))
    report, = Budget.open(query_budget).budget_surplus_trend()
    assert report.expenses == report.net_transfers_out == report.surplus == 0


def test_budget_surplus_mortgage_payments(query_budget):
    snapshot = query_budget / "data/device/Budget.yfull"
    data = json.loads(snapshot.read_text())
    data["accounts"][1].update(accountName="Mortgage", accountType="Mortgage")
    entry = data["transactions"][0]
    income = {**entry, "categoryId": "Category/__ImmediateIncome__", "amount": 100}
    data["transactions"] = [
        income,
        {**entry, "amount": -50, "targetAccountId": "b"},
        {**entry, "amount": -50, "categoryId": None},
        {**income, "date": "2026-12-01"},
        {**entry, "date": "2026-12-01", "amount": -50, "subTransactions": [
            {"amount": -40, "categoryId": "mortgage", "targetAccountId": "b"},
            {"amount": -10, "categoryId": "interest"},
        ]},
        {**entry, "date": "2026-12-01", "amount": -75},
        {**entry, "date": "2026-12-01", "accountId": "b", "amount": 40, "targetAccountId": "a"},
    ]
    snapshot.write_text(json.dumps(data))
    saved = Budget.open(query_budget)
    with pytest.raises(ValueError, match="does not reconcile"):
        saved.net_worth_breakdown()
    assert saved.budget_surplus_trend() == [
        BudgetSurplus(date(2026, 11, 1), date(2026, 11, 30), 100, 50, 50, 0, 0),
        BudgetSurplus(date(2026, 12, 1), date(2026, 12, 31), 100, 85, 40, -25, Decimal("-0.25")),
    ]
    assert saved.budget_surplus_trend(average=True) == [
        BudgetSurplus(date(2026, 11, 1), date(2026, 12, 31), 100, Decimal("67.5"), 45,
                      Decimal("-12.5"), Decimal("-0.125")),
    ]


def test_negative_surplus_rate(query_budget):
    snapshot = query_budget / "data/device/Budget.yfull"
    data = json.loads(snapshot.read_text())
    data["transactions"].append({
        **data["transactions"][0], "categoryId": "Category/__ImmediateIncome__", "amount": 8,
    })
    snapshot.write_text(json.dumps(data))
    saved = Budget.open(query_budget)
    assert saved.budget_surplus_trend()[0].surplus_rate == Decimal("-0.25")
    assert saved.budget_surplus_trend(average=True)[0].surplus_rate == Decimal("-2.04375")


def test_liquidity_buffer(query_budget):
    snapshot = query_budget / "data/device/Budget.yfull"
    data = json.loads(snapshot.read_text())
    data["accounts"].extend([
        {"entityId": "c", "accountName": "Reserve", "accountType": "Savings"},
        {"entityId": "d", "accountName": "Wallet", "accountType": "Cash"},
        {"entityId": "e", "accountName": "Card", "accountType": "CreditCard"},
    ])
    entry = data["transactions"][0]
    data["transactions"].extend([
        {**entry, "accountId": "c", "amount": 100, "categoryId": "Category/__ImmediateIncome__"},
        {**entry, "accountId": "d", "amount": 20, "categoryId": "Category/__DeferredIncome__"},
        {**entry, "accountId": "e", "amount": -10},
        {**entry, "amount": 4.35},
        {**entry, "amount": -15, "targetAccountId": "b"},
        {**entry, "date": "2027-01-02", "amount": -50},
    ])
    snapshot.write_text(json.dumps(data))
    saved = Budget.open(query_budget)
    report = saved.liquidity_buffer(through=date(2027, 1, 1))
    assert report.account_ids == ["a", "c", "d"]
    assert report.balance == 85
    assert report.expense_start == date(2026, 10, 1)
    assert report.expense_end == date(2026, 12, 31)
    assert report.average_monthly_expenses == 10
    assert report.months_covered == Decimal("8.5")
    assert saved.liquidity_buffer(through=report.through, account_ids=["c"]).months_covered == 10
    assert saved.liquidity_buffer(through=date(2026, 11, 30)).months_covered is None
    for ids in ([], ["a", "a"], ["missing"]):
        with pytest.raises(ValueError):
            saved.liquidity_buffer(account_ids=ids)
    for months in (0, True, 13):
        with pytest.raises(ValueError, match="Months must be positive"):
            saved.liquidity_buffer(through=date(2, 1, 1), months=months)


def test_net_worth_breakdown_with_adjustments(query_budget):
    snapshot = query_budget / "data/device/Budget.yfull"
    data = json.loads(snapshot.read_text())
    data["accounts"][1]["accountName"] = "Comdirect Depot"
    data["accounts"].append({"entityId": "c", "accountName": "Second depot", "onBudget": False})
    data["payees"].append({"entityId": "adjustment", "name": "Balance Adjustment"})
    entry = data["transactions"][0]
    income = {**entry, "categoryId": "Category/__ImmediateIncome__"}
    december = {**entry, "date": "2026-12-01"}
    data["transactions"] = [
        {**income, "amount": 80000},
        {**income, "date": "2026-12-01", "amount": 4000},
        {**december, "amount": -3200},
        {**december, "amount": -500, "targetAccountId": "b"},
        {**december, "accountId": "b", "amount": 500, "targetAccountId": "a"},
        {**december, "accountId": "b", "amount": 650, "categoryId": None},
        {**december, "accountId": "c", "amount": -150, "categoryId": "Category/__ImmediateIncome__"},
        {**december, "amount": 50, "payeeId": "adjustment"},
    ]
    snapshot.write_text(json.dumps(data))
    saved = Budget.open(query_budget)
    november, report = saved.net_worth_breakdown()
    assert report.opening_net_worth == november.closing_net_worth == 80000
    assert report.closing_net_worth == 81350
    assert report.income == 4000 and report.expenses == 3150
    assert report.income_minus_expenses == 850
    assert replace(report, income=4100).income_minus_expenses == 950
    with pytest.raises(TypeError):
        replace(report, income_minus_expenses=0)
    assert report.off_budget == [
        AccountEffect("b", "Comdirect Depot", 650),
        AccountEffect("c", "Second depot", -150),
    ]
    assert report.starting_balances == []
    assert report.change == 1350
    combined, = saved.net_worth_breakdown(aggregate=True)
    assert combined.change == 81350 and combined.income_minus_expenses == 80850


def test_net_worth_breakdown(query_budget):
    snapshot = query_budget / "data/device/Budget.yfull"
    data = json.loads(snapshot.read_text())
    data["accounts"][1]["accountName"] = "Roth IRA"
    data["payees"].extend([
        {"entityId": "opening", "name": "Starting Balance"},
        {"entityId": "adjustment", "name": "Reconciliation Balance Adjustment"},
    ])
    entry = data["transactions"][0]
    income = {**entry, "categoryId": "Category/__ImmediateIncome__"}
    data["transactions"].extend([
        {**income, "payeeId": "opening", "amount": 500},
        {**income, "date": "2026-12-01", "payeeId": "p", "amount": 200},
        {**income, "date": "2026-12-02", "payeeId": "p", "amount": 50,
         "categoryId": "Category/__DeferredIncome__"},
        {**entry, "date": "2026-12-02", "amount": -1000, "targetAccountId": "b"},
        {**entry, "date": "2026-12-02", "amount": 1000, "accountId": "b", "targetAccountId": "a"},
        {**entry, "date": "2026-12-02", "accountId": "b", "amount": 30, "payeeId": "adjustment"},
    ])
    snapshot.write_text(json.dumps(data))
    saved = Budget.open(query_budget)
    history = saved.net_worth_breakdown()
    assert history[0].starting_balances == [AccountEffect("a", "Checking", 500)]
    december = history[1]
    assert december.opening_net_worth == 490
    assert december.closing_net_worth == saved.net_worth()[-1].net_worth
    assert december.income == 250
    assert december.expenses == Decimal("14.35")
    assert december.off_budget == [AccountEffect("b", "Roth IRA", -70)]
    assert december.starting_balances == []
    assert december.change == Decimal("165.65")
    day = date(2026, 12, 2)
    partial, empty = saved.net_worth_breakdown(day, date(2027, 1, 1))
    assert partial.start == day
    assert partial.change == 78
    assert empty.change == 0 and empty.off_budget == []


def test_off_budget_effects_group_by_account(query_budget):
    snapshot = query_budget / "data/device/Budget.yfull"
    data = json.loads(snapshot.read_text())
    data["accounts"].append({"entityId": "c", "accountName": "Depot", "onBudget": False})
    entry = {**data["transactions"][0], "payeeId": "p", "categoryId": "Category/__ImmediateIncome__"}
    data["transactions"] = [
        {**entry, "amount": 200},
        {**entry, "accountId": "b", "amount": -100},
        {**entry, "accountId": "b", "amount": 123, "categoryId": None},
        {**entry, "accountId": "c", "amount": -50},
    ]
    snapshot.write_text(json.dumps(data))
    report, = Budget.open(query_budget).net_worth_breakdown(aggregate=True)
    assert report.income == 200
    assert report.off_budget == [
        AccountEffect("b", "Tracking", 23),
        AccountEffect("c", "Depot", -50),
    ]
    assert report.change == 173


def test_net_worth_split_transfer(query_budget):
    snapshot = query_budget / "data/device/Budget.yfull"
    data = json.loads(snapshot.read_text())
    entry = data["transactions"][0]
    data["transactions"] = [
        {**entry, "amount": -50, "subTransactions": [
            {"amount": -40, "targetAccountId": "b", "categoryId": "food"},
            {"amount": -10},
        ]},
        {**entry, "accountId": "b", "amount": 40, "targetAccountId": "a"},
        {**entry, "date": "2026-12-01", "categoryId": None, "amount": -15},
    ]
    snapshot.write_text(json.dumps(data))
    saved = Budget.open(query_budget)
    november, december = saved.net_worth_breakdown()
    assert november.expenses == 10
    assert december.expenses == 15
    combined, = saved.net_worth_breakdown(aggregate=True)
    assert combined.start == november.start and combined.through == december.through
    assert combined.expenses == 25
    assert combined.change == -25


def test_net_worth_default_dates(query_budget):
    saved = Budget.open(query_budget)
    assert saved.posted_date_range() == (date(2026, 11, 30), date(2026, 12, 2))
    november, december = date(2026, 11, 30), date(2026, 12, 31)
    history = saved.net_worth()
    assert [row.through for row in history] == [november, december]
    assert saved.net_worth(start=december) == history[1:]
    assert saved.net_worth(end=november) == history[:1]
    assert saved.net_worth(start=date(2027, 1, 1)) == []


def test_net_worth_empty_budget(budget):
    snapshot = budget / "data/device/Budget.yfull"
    data = json.loads(snapshot.read_text())
    data["transactions"] = []
    snapshot.write_text(json.dumps(data))
    saved = Budget.open(budget)
    assert saved.posted_date_range() is None
    assert saved.net_worth() == []
    assert saved.budget_surplus_trend() == []
    assert saved.net_worth_breakdown() == []
    first, = saved.net_worth_breakdown(date.min, date.min)
    assert first.opening_net_worth == first.closing_net_worth == first.change == 0


def test_net_worth(query_budget):
    snapshot = query_budget / "data/device/Budget.yfull"
    data = json.loads(snapshot.read_text())
    data["accounts"][0]["hidden"] = True
    data["transactions"].append({
        "accountId": "a", "entityType": "transaction", "date": "2026-11-01", "amount": 200, "cleared": "Cleared",
    })
    data["transactions"].append({**data["transactions"][-1], "date": "2027-01-16"})
    snapshot.write_text(json.dumps(data))
    saved = Budget.open(query_budget)
    start, end = date(2026, 12, 15), date(2027, 1, 15)
    assert saved.net_worth(start, end) == [
        NetWorth(date(2026, 12, 31), Decimal("175.65"), Decimal(100), Decimal("75.65")),
        NetWorth(end, Decimal("175.65"), Decimal(100), Decimal("75.65")),
    ]
    with pytest.raises(ValueError, match="Start date"):
        saved.net_worth(end, start)


def test_payee_search_and_pagination(query_budget):
    snapshot = query_budget / "data/device/Budget.yfull"
    data = json.loads(snapshot.read_text())
    data["payees"].extend({"entityId": str(i), "name": f"Shop {i}"} for i in range(500))
    snapshot.write_text(json.dumps(data))
    saved = Budget.open(query_budget)
    first = saved.list_payees()
    assert len(first.result) == first.next_offset == 50
    assert first.result == list(saved.payees[:50])
    matches = saved.list_payees(search="HOP", limit=200)
    assert matches.next_offset == 200
    assert matches.result[0].name == "Shop" and matches.result[-1].name == "Shop 198"
    last = saved.list_payees(search="hop", offset=400, limit=200)
    assert len(last.result) == 101 and last.next_offset is None
    assert saved.list_payees(search="deleted").result == []
    assert saved.list_payees(offset=600).next_offset is None
    with pytest.raises(ValueError, match="Limit"):
        saved.list_payees(limit=201)
    with pytest.raises(ValueError, match="Offset"):
        saved.list_payees(offset=-1)


def test_transaction_totals(query_budget):
    saved = Budget.open(query_budget)
    day = date(2026, 12, 1)
    assert saved.transaction_totals(
        account="Checking", category="Food", payee="Shop", start=day, end=day
    ) == [TransactionTotal(None, 1, Decimal("-7.25"), "food", "Everyday")]
    assert saved.transaction_totals(account="Checking", group_by="category") == [
        TransactionTotal("Food", 3, Decimal("-19.25"), "food", "Everyday"),
        TransactionTotal("Books", 1, Decimal("-5.10"), "books", "Everyday"),
    ]
    assert saved.transaction_totals(group_by="account") == [
        TransactionTotal("Checking", 3, Decimal("-24.35"), account_id="a"),
        TransactionTotal("Tracking", 1, Decimal("-100"), account_id="b"),
    ]
    assert saved.transaction_totals(group_by="payee") == [
        TransactionTotal(None, 3, Decimal("-112")),
        TransactionTotal("Shop", 1, Decimal("-12.35"), payee_id="p"),
    ]
    assert saved.transaction_totals(start=date(2027, 1, 1)) == [TransactionTotal(None)]
    assert saved.transaction_totals(category="books") == [
        TransactionTotal(None, 1, Decimal("-5.10"), "books", "Everyday"),
    ]
    with pytest.raises(ValueError, match="Start date"):
        saved.transaction_totals(start=date(2026, 12, 2), end=day)
    with pytest.raises(ValueError, match="Unknown transaction grouping"):
        saved.transaction_totals(group_by="date")


def test_clearing_status_filters(query_budget):
    snapshot = query_budget / "data/device/Budget.yfull"
    data = json.loads(snapshot.read_text())
    data["transactions"][0]["cleared"] = "Reconciled"
    del data["transactions"][3]["cleared"]
    snapshot.write_text(json.dumps(data))
    saved = Budget.open(query_budget)
    assert saved.transaction_totals()[0].count == 4
    assert saved.transaction_totals(cleared=True) == [TransactionTotal(None, 2, Decimal("-22.35"))]
    assert saved.transaction_totals(cleared=False) == [TransactionTotal(None, 1, -2)]
    assert saved.transaction_totals(cleared=False, group_by="account") == [
        TransactionTotal("Checking", 1, -2, account_id="a"),
    ]
    assert [row.amount for row in saved.list_transactions(cleared=True, category="food")] == [
        Decimal("-7.25"), Decimal("-10"),
    ]
    assert [row.amount for row in saved.list_transactions(cleared=False)] == [Decimal("-2")]
    with pytest.raises(ValueError, match="boolean"):
        saved.transaction_totals(cleared=0)
    with pytest.raises(ValueError, match="posted"):
        saved.list_transactions(scheduled=True, cleared=False)


def test_grouped_totals_keep_ties_in_snapshot_order(budget):
    snapshot = budget / "data/device/Budget.yfull"
    data = json.loads(snapshot.read_text())
    entry = data["transactions"][0]
    data["payees"] = [{"entityId": str(i), "name": f"Shop {i}"} for i in range(501)]
    data["transactions"] = [{**entry, "payeeId": payee["entityId"]} for payee in data["payees"]]
    snapshot.write_text(json.dumps(data))
    saved = Budget.open(budget)
    filters = {"group_by": "payee", "order": "count_desc"}
    assert len(saved.transaction_totals(**filters)) == 501
    page = saved.transaction_totals(**filters, offset=400, limit=100)
    assert [row.payee_id for row in page] == [str(i) for i in range(400, 500)]
    assert page.next_offset == 500
    assert saved.transaction_totals(limit=1)[0].count == 501


def test_grouped_total_pages(query_budget):
    saved = Budget.open(query_budget)
    filters = {"group_by": "account", "order": "amount_asc"}
    first = saved.transaction_totals(**filters, limit=1)
    assert first[0].account_id == "b" and first.next_offset == 1
    last = saved.transaction_totals(**filters, offset=first.next_offset, limit=1)
    assert last[0].account_id == "a" and last.next_offset is None
    assert first + last == saved.transaction_totals(**filters)
    assert saved.transaction_totals(**filters, offset=2) == []
    assert saved.transaction_totals(group_by="account", order="amount_desc")[0].account_id == "a"
    assert saved.transaction_totals(group_by="account", order="count_desc")[0].account_id == "a"
    assert saved.transaction_totals(limit=1) == [TransactionTotal(None, 4, Decimal("-124.35"))]
    with pytest.raises(ValueError, match="group_by"):
        saved.transaction_totals(offset=1)
    with pytest.raises(ValueError, match="total order"):
        saved.transaction_totals(group_by="account", order="invalid")
    with pytest.raises(ValueError, match="Limit"):
        saved.transaction_totals(group_by="account", limit=201)
    with pytest.raises(ValueError, match="Offset"):
        saved.transaction_totals(group_by="account", offset=-1)


def test_list_transactions(query_budget):
    saved = Budget.open(query_budget)
    rows = saved.list_transactions()
    assert [row.amount for row in rows] == [Decimal("-2"), Decimal("-12.35"), Decimal("-100"), Decimal("-10")]
    assert saved.list_transactions(limit=1) == rows[:1]
    assert saved.list_transactions(order="oldest", limit=1) == rows[-1:]
    assert rows[0].is_cleared is False
    assert rows[0].payee is None
    assert [(part.category_id, part.amount) for part in rows[1].allocations] == [
        ("food", Decimal("-7.25")), ("books", Decimal("-5.10")),
    ]
    filters = {"category": "food", "account_scope": "on_budget", "start": date(2026, 12, 1)}
    matched = saved.list_transactions(**filters)
    total = saved.transaction_totals(**filters)[0]
    assert len(matched) == total.count
    assert sum(row.amount for row in matched) == total.amount
    assert matched[1].transaction_amount == Decimal("-12.35")
    assert matched[1].allocations == rows[1].allocations[:1]
    assert saved.list_transactions(category="Books", start=date(2026, 12, 2)) == []
    for limit in (0, 201, True):
        with pytest.raises(ValueError, match="Limit"):
            saved.list_transactions(limit=limit)
    with pytest.raises(ValueError, match="Unknown transaction order"):
        saved.list_transactions(order="invalid")


@pytest.mark.parametrize("order", ["newest", "oldest"])
def test_transaction_pages_preserve_same_day_order(budget, order):
    snapshot = budget / "data/device/Budget.yfull"
    data = json.loads(snapshot.read_text())
    entry = data["transactions"][0]
    data["transactions"] = [{**entry, "amount": amount} for amount in range(204)]
    snapshot.write_text(json.dumps(data))
    saved = Budget.open(budget)
    first = saved.list_transactions(limit=200, order=order)
    assert isinstance(first, list)
    assert first.next_offset == 200
    last = saved.list_transactions(limit=4, offset=first.next_offset, order=order)
    assert last.next_offset is None
    assert [row.amount for row in first + last] == list(range(204))
    assert saved.list_transactions(offset=200, order=order) == last
    assert saved.list_transactions(offset=205) == []


def test_transaction_page_rejects_invalid_offsets(query_budget):
    saved = Budget.open(query_budget)
    for offset in (-1, True, 1.5):
        with pytest.raises(ValueError, match="Offset"):
            saved.list_transactions(offset=offset)


def test_scheduled_transactions(query_budget):
    saved = Budget.open(query_budget)
    rows = saved.list_transactions(scheduled=True, order="oldest", limit=1)
    assert rows[0].account_id == "b" and rows[0].allocations[0].category == "Transfer"
    assert rows[0].target_account_id == rows[0].allocations[0].target_account_id == "a"
    assert rows.next_offset == 1
    last = saved.list_transactions(scheduled=True, order="oldest", offset=rows.next_offset)
    assert last.next_offset is None
    assert last[0].frequency == "Monthly"
    assert last[0].date == date(2027, 1, 15)
    assert last[0].payee_id == "p2"
    assert last[0].amount == -30
    assert saved.list_transactions(scheduled=True, account_scope="on_budget") == last
    assert saved.list_transactions(scheduled=True, end=date(2027, 1, 1)) == rows
    assert saved.list_transactions(start=date(2027, 1, 1)) == []
    assert saved.transaction_totals(start=date(2027, 1, 1)) == [TransactionTotal(None)]


def test_discovered_categories_are_valid_filters(query_budget):
    saved = Budget.open(query_budget)
    for row in saved.list_categories():
        category = row.category_id
        assert category
        assert saved.transaction_totals(category=category)[0].count == len(saved.list_transactions(category=category))


def test_special_category_name_collision(query_budget):
    snapshot = query_budget / "data/device/Budget.yfull"
    data = json.loads(snapshot.read_text())
    data["masterCategories"][0]["subCategories"][0]["name"] = "Transfer"
    data["transactions"].append({**data["transactions"][0], "categoryId": None, "targetAccountId": "b"})
    snapshot.write_text(json.dumps(data))
    saved = Budget.open(query_budget)
    with pytest.raises(ValueError, match="Ambiguous YNAB category"):
        saved.transaction_totals(category="Transfer")
    groups = saved.transaction_totals(group_by="category")
    assert [row.category_id for row in groups if row.group == "Transfer"] == ["food", "ynab4:transfer"]
    assert saved.transaction_totals(category="food")[0].count == 4
    transfers = saved.transaction_totals(category="ynab4:transfer")
    assert transfers == [TransactionTotal(None, 1, -10, "ynab4:transfer")]
    assert saved.transaction_totals(category=SpecialCategory.TRANSFER) == transfers
    assert saved.list_transactions(category="ynab4:transfer")[0].allocations[0].category_id == "ynab4:transfer"


def test_transaction_account_scope(query_budget):
    saved = Budget.open(query_budget)
    assert saved.transaction_totals(account_scope="on_budget", group_by="account") == [
        TransactionTotal("Checking", 3, Decimal("-24.35"), account_id="a"),
    ]
    assert saved.transaction_totals(account_scope="off_budget", group_by="account") == [
        TransactionTotal("Tracking", 1, -100, account_id="b"),
    ]
    assert saved.transaction_totals(account="Tracking", account_scope="on_budget") == [TransactionTotal(None)]
    with pytest.raises(ValueError, match="Unknown account scope"):
        saved.transaction_totals(account_scope="invalid")


def test_duplicate_account_and_payee_names(query_budget):
    snapshot = query_budget / "data/device/Budget.yfull"
    data = json.loads(snapshot.read_text())
    data["accounts"][1]["accountName"] = "Checking"
    data["payees"][1]["name"] = "Shop"
    data["transactions"][3]["payeeId"] = "p2"
    snapshot.write_text(json.dumps(data))
    saved = Budget.open(query_budget)
    assert saved.transaction_totals(group_by="account") == [
        TransactionTotal("Checking", 3, Decimal("-24.35"), account_id="a"),
        TransactionTotal("Checking", 1, -100, account_id="b"),
    ]
    assert saved.transaction_totals(group_by="payee") == [
        TransactionTotal(None, 2, -12),
        TransactionTotal("Shop", 1, Decimal("-12.35"), payee_id="p"),
        TransactionTotal("Shop", 1, -100, payee_id="p2"),
    ]
    assert saved.transaction_totals(account_id="b", payee_id="p2") == [TransactionTotal(None, 1, -100)]
    rows = saved.list_transactions(account_id="b", payee_id="p2")
    assert len(rows) == 1 and (rows[0].account_id, rows[0].payee_id) == ("b", "p2")
    with pytest.raises(ValueError, match="Use account_id"):
        saved.transaction_totals(account="Checking")
    with pytest.raises(ValueError, match="exactly one of account or account_id"):
        saved.account("Checking", account_id="a")
    with pytest.raises(ValueError, match="Use payee_id"):
        saved.list_transactions(payee="Shop")


def test_duplicate_category_names(query_budget):
    snapshot = query_budget / "data/device/Budget.yfull"
    data = json.loads(snapshot.read_text())
    data["masterCategories"].append({
        "name": "Travel", "type": "OUTFLOW",
        "subCategories": [{"entityId": "travel-food", "name": "Food"}],
    })
    data["transactions"][1]["subTransactions"][2]["categoryId"] = "travel-food"
    snapshot.write_text(json.dumps(data))
    saved = Budget.open(query_budget)
    with pytest.raises(ValueError, match="Ambiguous YNAB category"):
        saved.transaction_totals(category="Food")
    assert saved.transaction_totals(account="Checking", group_by="category") == [
        TransactionTotal("Food", 3, Decimal("-19.25"), "food", "Everyday"),
        TransactionTotal("Food", 1, Decimal("-5.10"), "travel-food", "Travel"),
    ]
    row = saved.monthly_budget(date(2026, 12, 1))[-1]
    assert row == CategoryBudget("Food", 0, Decimal("-5.10"), Decimal("-5.10"), "travel-food", "Travel")
    assert saved.transaction_totals(category=row.category_id) == [
        TransactionTotal(None, 1, Decimal("-5.10"), "travel-food", "Travel"),
    ]


def test_monthly_budget(query_budget):
    saved = Budget.open(query_budget)
    assert saved.monthly_budget(date(2026, 11, 1)) == [
        CategoryBudget("Food", 30, -10, 20, "food", "Everyday"),
        CategoryBudget("Books", -5, 0, -5, "books", "Everyday"),
    ]
    assert saved.monthly_budget(date(2026, 12, 15)) == [
        CategoryBudget("Food", 20, Decimal("-9.25"), Decimal("30.75"), "food", "Everyday"),
        CategoryBudget("Books", 10, Decimal("-5.10"), Decimal("-0.10"), "books", "Everyday"),
    ]
    assert saved.monthly_budget(date(2027, 2, 1)) == [
        CategoryBudget("Food", 0, 0, Decimal("30.75"), "food", "Everyday"),
        CategoryBudget("Books", 0, 0, 0, "books", "Everyday"),
    ]


def test_queries_without_category_data(budget):
    saved = Budget.open(budget)
    assert saved.monthly_budget(date(2026, 12, 1)) == []
    assert saved.transaction_totals() == [TransactionTotal(None, 1, Decimal("-1.23"))]
    with pytest.raises(ValueError, match="Unknown YNAB category"):
        saved.transaction_totals(category="Food")


def test_income_categories_group_and_filter_by_name_or_id(budget):
    snapshot = budget / "data/device/Budget.yfull"
    data = json.loads(snapshot.read_text())
    entry = data["transactions"][0]
    data["transactions"] = [
        {**entry, "categoryId": "Category/__ImmediateIncome__", "amount": 100},
        {**entry, "categoryId": "Category/__DeferredIncome__", "amount": 50},
    ]
    snapshot.write_text(json.dumps(data))
    saved = Budget.open(budget)
    assert saved.transaction_totals(group_by="category") == [
        TransactionTotal("Income for this month", 1, 100, "Category/__ImmediateIncome__"),
        TransactionTotal("Income for next month", 1, 50, "Category/__DeferredIncome__"),
    ]
    assert saved.transaction_totals(category="Income for this month") == [
        TransactionTotal(None, 1, 100, "Category/__ImmediateIncome__"),
    ]
    assert saved.transaction_totals(category="Category/__DeferredIncome__") == [
        TransactionTotal(None, 1, 50, "Category/__DeferredIncome__"),
    ]
    assert saved.monthly_budget(date(2026, 12, 1)) == []


def test_split_transfer_is_separate_from_uncategorized_spending(query_budget):
    snapshot = query_budget / "data/device/Budget.yfull"
    data = json.loads(snapshot.read_text())
    entry = data["transactions"][0]
    data["accounts"].append({"entityId": "c", "accountName": "Savings", "onBudget": True})
    data["transactions"] = [
        {**entry, "date": "2026-12-01", "categoryId": "Category/__Split__", "amount": -30,
         "subTransactions": [
             {"amount": -10, "categoryId": "food"},
             {"amount": -15, "targetAccountId": "c", "transferTransactionId": "destination"},
             {"amount": -5, "targetAccountId": "b", "transferTransactionId": "tracking"},
         ]},
        {**entry, "date": "2026-12-01", "accountId": "c", "categoryId": None,
         "amount": 15, "targetAccountId": "a", "transferTransactionId": "part"},
        {**entry, "date": "2026-12-01", "accountId": "b", "categoryId": None,
         "amount": 5, "targetAccountId": "a", "transferTransactionId": "tracking-part"},
        {**entry, "date": "2026-12-01", "categoryId": None, "amount": -2},
    ]
    snapshot.write_text(json.dumps(data))
    saved = Budget.open(query_budget)
    assert saved.transaction_totals(group_by="category") == [
        TransactionTotal("Food", 1, -10, "food", "Everyday"),
        TransactionTotal("Transfer", 3, 0, "ynab4:transfer"),
        TransactionTotal("Uncategorized", 1, -2, "ynab4:uncategorized"),
    ]
    assert saved.transaction_totals(account="Checking", category="Transfer") == [
        TransactionTotal(None, 1, -20, "ynab4:transfer"),
    ]
    source = next(saved.account("Checking").transactions())
    assert [part.target_account_id for part in source.splits] == [None, "c", "b"]
    assert source.splits[1].is_transfer
    destination = next(saved.account("Savings").transactions())
    assert destination.is_transfer and destination.target_account_id == "a"
    rows = saved.list_transactions(account="Checking", category="Transfer")
    assert len(rows) == 1 and rows[0].amount == -20 and rows[0].transaction_amount == -30
    assert [(part.target_account_id, part.amount) for part in rows[0].allocations] == [("c", -15), ("b", -5)]
    assert saved.list_transactions(account="Savings")[0].target_account_id == "a"
    assert saved.transaction_totals(category="Uncategorized") == [TransactionTotal(None, 1, -2, "ynab4:uncategorized")]
    assert saved.transaction_totals(category="food") == [TransactionTotal(None, 1, -10, "food", "Everyday")]
    assert saved.monthly_budget(date(2026, 12, 1))[0] == CategoryBudget("Food", 20, -10, 40, "food", "Everyday")


def test_off_budget_entries_without_categories_are_not_uncategorized(query_budget):
    snapshot = query_budget / "data/device/Budget.yfull"
    data = json.loads(snapshot.read_text())
    entry = data["transactions"][0]
    data["transactions"] = [
        {**entry, "categoryId": None, "amount": -2},
        {**entry, "categoryId": None, "accountId": "b", "amount": 100},
    ]
    snapshot.write_text(json.dumps(data))
    saved = Budget.open(query_budget)
    assert saved.transaction_totals(group_by="category") == [
        TransactionTotal("Uncategorized", 1, -2, "ynab4:uncategorized"),
        TransactionTotal("Off-budget", 1, 100, "ynab4:off-budget"),
    ]
    assert saved.transaction_totals(category=SpecialCategory.OFF_BUDGET) == [
        TransactionTotal(None, 1, 100, "ynab4:off-budget"),
    ]
    assert saved.transaction_totals() == [TransactionTotal(None, 2, 98)]


@pytest.mark.parametrize(("changes", "error"), [
    ({"month": "invalid"}, "budget month"),
    ({"monthlySubCategoryBudgets": [{"budgeted": 10}]}, "budget category ID"),
    ({"monthlySubCategoryBudgets": [{"categoryId": "food", "budgeted": True}]}, "budgeted amount"),
])
def test_invalid_monthly_budget(query_budget, changes, error):
    snapshot = query_budget / "data/device/Budget.yfull"
    data = json.loads(snapshot.read_text())
    data["monthlyBudgets"][0].update(changes)
    snapshot.write_text(json.dumps(data))
    with pytest.raises(ValueError, match=error):
        Budget.open(query_budget)


def test_historical_category_ids_in_posted_entries_and_splits(query_budget):
    snapshot = query_budget / "data/device/Budget.yfull"
    data = json.loads(snapshot.read_text())
    data["transactions"][0]["categoryId"] = "old"
    data["transactions"][1]["subTransactions"][2]["categoryId"] = "old"
    data["transactions"][-1]["categoryId"] = "deleted-only"
    snapshot.write_text(json.dumps(data))
    saved = Budget.open(query_budget)
    assert TransactionTotal("old", 2, Decimal("-15.10"), "old") in saved.transaction_totals(group_by="category")
    assert saved.transaction_totals(category="old") == [TransactionTotal(None, 2, Decimal("-15.10"), "old")]
    rows = saved.list_transactions(category="old", start=date(2026, 12, 1))
    assert len(rows) == 1 and rows[0].amount == Decimal("-5.10")
    assert rows[0].allocations[0].category_id == "old"
    assert saved.list_transactions(category="old", account="Tracking") == []
    with pytest.raises(ValueError, match="Unknown YNAB category"):
        saved.transaction_totals(category="deleted-only")


def test_monthly_budget_ignores_removed_categories(query_budget):
    snapshot = query_budget / "data/device/Budget.yfull"
    data = json.loads(snapshot.read_text())
    data["masterCategories"].append({"type": "OUTFLOW", "subCategories": []})
    data["monthlyBudgets"][0]["monthlySubCategoryBudgets"].append({"categoryId": "old", "budgeted": 10})
    data["transactions"][0]["categoryId"] = "old"
    snapshot.write_text(json.dumps(data))
    assert Budget.open(query_budget).monthly_budget(date(2026, 11, 1)) == [
        CategoryBudget("Food", 30, 0, 30, "food", "Everyday"),
        CategoryBudget("Books", -5, 0, -5, "books", "Everyday"),
    ]


def test_queries_reject_incomplete_entries(budget):
    snapshot = budget / "data/device/Budget.yfull"
    data = json.loads(snapshot.read_text())
    data["transactions"] = [{"accountId": "a", "FITID": "import-1"}]
    snapshot.write_text(json.dumps(data))
    saved = Budget.open(budget)
    with pytest.raises(ValueError, match="Incomplete"):
        saved.transaction_totals()
    with pytest.raises(ValueError, match="Incomplete"):
        saved.monthly_budget(date(2026, 12, 1))
    with pytest.raises(ValueError, match="Incomplete"):
        next(saved.account("Checking").transactions()).allocations()


def test_queries_reject_inconsistent_splits(budget):
    snapshot = budget / "data/device/Budget.yfull"
    data = json.loads(snapshot.read_text())
    data["transactions"][0]["subTransactions"] = [{"amount": -1}]
    snapshot.write_text(json.dumps(data))
    saved = Budget.open(budget)
    with pytest.raises(ValueError, match="split amounts do not sum"):
        saved.transaction_totals()
