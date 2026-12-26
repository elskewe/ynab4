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
        "accounts": [{"accountName": "Checking", "entityId": "a"}],
        "payees": [{"name": "Shop", "entityId": "p"}],
        "scheduledTransactions": [],
        "transactions": [{
            "accountId": "a", "entityType": "transaction", "date": "2026-12-01",
            "cleared": "Cleared", "amount": -1.23,
        }],
    }))
    return path
