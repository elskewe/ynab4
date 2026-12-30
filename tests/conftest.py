"""Synthetic YNAB 4 files for the standalone reader tests."""

import json

import pytest


@pytest.fixture
def budget(tmp_path):
    """Create a budget with one device and a full snapshot."""
    path = tmp_path / "test.ynab4"
    data = path / "data"
    (data / "devices").mkdir(parents=True)
    (data / "device").mkdir()
    (path / "Budget.ymeta").write_text(json.dumps({"relativeDataFolderName": "data"}))
    (data / "devices" / "A.ydevice").write_text(json.dumps({
        "deviceGUID": "device", "hasFullKnowledge": True,
        "knowledge": "A-3", "knowledgeInFullBudgetFile": "A-3",
    }))
    (data / "device" / "Budget.yfull").write_text(json.dumps({
        "fileMetaData": {"currentKnowledge": "A-3"},
        "accounts": [{"accountName": "Checking", "accountType": "Checking", "entityId": "a"}],
        "payees": [{"name": "Shop", "entityId": "p"}],
        "scheduledTransactions": [],
        "transactions": [{
            "accountId": "a", "entityType": "transaction", "date": "2026-12-01",
            "cleared": "Cleared", "amount": -1.23,
        }],
    }))
    return path


@pytest.fixture
def query_budget(budget):
    snapshot = budget / "data/device/Budget.yfull"
    data = json.loads(snapshot.read_text())
    data["payees"].extend([
        {"entityId": "p2", "name": "Unused"},
        {"entityId": "p3", "name": "Deleted", "isTombstone": True},
    ])
    data["masterCategories"] = [{
        "type": "OUTFLOW",
        "name": "Everyday",
        "subCategories": [
            {"entityId": "food", "name": "Food"},
            {"entityId": "books", "name": "Books"},
            {"entityId": "old", "isTombstone": True},
        ],
    }]
    data["monthlyBudgets"] = [
        {"month": "2026-11-01", "monthlySubCategoryBudgets": [
            {"categoryId": "food", "budgeted": 30},
            {"categoryId": "books", "budgeted": -5, "overspendingHandling": "Confined"},
        ]},
        {"month": "2026-12-01", "monthlySubCategoryBudgets": [
            {"categoryId": "food", "budgeted": 20},
            {"categoryId": "books", "budgeted": 10},
            {"categoryId": "books", "budgeted": 90, "isTombstone": True},
        ]},
    ]
    data["accounts"].append({"entityId": "b", "accountName": "Tracking", "onBudget": False})
    entry = data["transactions"][0]
    data["transactions"] = [
        {**entry, "date": "2026-11-30", "categoryId": "food", "amount": -10},
        {**entry, "payeeId": "p", "amount": -12.35, "subTransactions": [
            {"categoryId": "food", "amount": -3.25},
            {"categoryId": "food", "amount": -4},
            {"categoryId": "books", "amount": -5.10},
            {"categoryId": "books", "amount": -9, "isTombstone": True},
        ]},
        {**entry, "date": "2026-12-02", "cleared": "Uncleared", "categoryId": "food", "amount": -2},
        {**entry, "accountId": "b", "categoryId": "food", "amount": -100},
        {**entry, "isTombstone": True},
    ]
    scheduled = {
        "entityType": "scheduledTransaction", "accountId": "a", "payeeId": "p2",
        "date": "2027-01-15", "amount": -30, "frequency": "Monthly",
        "subTransactions": [{"categoryId": "food", "amount": -20}, {"categoryId": "books", "amount": -10}],
    }
    data["scheduledTransactions"] = [
        scheduled,
        {**entry, "accountId": "b", "date": "2027-01-01", "amount": -10, "targetAccountId": "a"},
        {**scheduled, "isTombstone": True},
    ]
    snapshot.write_text(json.dumps(data))
    return budget
