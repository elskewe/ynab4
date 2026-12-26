"""Verify saved snapshot selection and synchronization checks."""

import json
from decimal import Decimal

import pytest

from ynab4 import Budget
from ynab4 import snapshot as reader


def test_read_saved_budget(budget):
    snapshot = Budget.open(str(budget))
    account = snapshot.account("Checking")
    assert snapshot.payee("Shop").id == "p"
    assert next(account.transactions()).amount == Decimal("-1.23")
    assert account.cleared_balance() == Decimal("-1.23")


@pytest.mark.parametrize(("key", "lookup", "name"), [
    ("accounts", "account", "Checking"),
    ("payees", "payee", "Shop"),
])
def test_lookups_require_unique_active_names(budget, key, lookup, name):
    full = budget / "data" / "device" / "Budget.yfull"
    snapshot = json.loads(full.read_text())
    duplicate = {**snapshot[key][0], "entityId": "duplicate"}
    snapshot[key].append({**duplicate, "isTombstone": True})
    full.write_text(json.dumps(snapshot))
    find = getattr(Budget.open(budget), lookup)
    assert find(name).name == name
    with pytest.raises(ValueError, match="exactly one"):
        find("Missing")
    snapshot[key].append(duplicate)
    full.write_text(json.dumps(snapshot))
    with pytest.raises(ValueError, match="exactly one"):
        getattr(Budget.open(budget), lookup)(name)


@pytest.mark.parametrize(("file", "changes", "reason"), [
    ("Budget.ymeta", {"relativeDataFolderName": ".."}, "invalid YNAB data folder"),
    ("data/devices/A.ydevice", {"deviceGUID": ".."}, "invalid YNAB device ID"),
    ("data/devices/A.ydevice", {"hasFullKnowledge": False}, "no device has a full"),
    ("data/devices/A.ydevice", {"knowledge": "A-3,A-4"}, "duplicate device"),
    ("data/devices/A.ydevice", {"knowledge": "invalid"}, "unrecognized YNAB synchronization"),
    ("data/device/Budget.yfull", {"fileMetaData": None}, "missing YNAB snapshot metadata"),
    ("data/device/Budget.yfull", {"fileMetaData": {"currentKnowledge": "A-2"}}, "does not match"),
    ("data/device/Budget.yfull", {"accounts": [None]}, "list of accounts"),
    ("data/device/Budget.yfull", {"payees": [{"entityId": "p", "name": None}]}, "Invalid YNAB name"),
])
def test_open_rejects_invalid_snapshot_data(budget, file, changes, reason):
    path = budget / file
    data = json.loads(path.read_text())
    path.write_text(json.dumps({**data, **changes}))
    with pytest.raises(ValueError, match=reason):
        Budget.open(budget)


def test_open_requires_metadata_object(budget):
    (budget / "Budget.ymeta").write_text("[]")
    with pytest.raises(ValueError, match="expected a JSON object"):
        Budget.open(budget)


def test_open_requires_device_files(budget):
    (budget / "data" / "devices" / "A.ydevice").unlink()
    with pytest.raises(ValueError, match="no YNAB devices found"):
        Budget.open(budget)


def test_rejects_newer_device_or_diff_knowledge(budget):
    device_file = budget / "data" / "devices" / "A.ydevice"
    device = json.loads(device_file.read_text())
    device["knowledge"] = "A-4"
    device_file.write_text(json.dumps(device))
    with pytest.raises(ValueError, match="not present"):
        Budget.open(budget)
    device["knowledge"] = "A-3"
    device_file.write_text(json.dumps(device))
    diff = budget / "data" / "device" / "A-3_A-4.ydiff"
    diff.write_text(json.dumps({"endVersion": "A-4"}))
    with pytest.raises(ValueError, match="not present"):
        Budget.open(budget)


def test_selects_full_snapshot_containing_other_devices_changes(budget):
    data = budget / "data"
    snapshot = json.loads((data / "device" / "Budget.yfull").read_text())
    snapshot["fileMetaData"]["currentKnowledge"] = "A-4"
    snapshot["transactions"][0]["amount"] = 120
    (data / "device2").mkdir()
    (data / "device2" / "Budget.yfull").write_text(json.dumps(snapshot))
    (data / "devices" / "B.ydevice").write_text(json.dumps({
        "deviceGUID": "device2", "hasFullKnowledge": True,
        "knowledge": "A-4", "knowledgeInFullBudgetFile": "A-4",
    }))
    assert Budget.open(budget).account("Checking").cleared_balance() == 120


def test_rejects_incomparable_full_snapshots(budget):
    data = budget / "data"
    first = data / "devices" / "A.ydevice"
    device = json.loads(first.read_text())
    device["knowledge"] = device["knowledgeInFullBudgetFile"] = "A-3,B-1"
    first.write_text(json.dumps(device))
    (data / "devices" / "B.ydevice").write_text(json.dumps({
        "deviceGUID": "device2", "hasFullKnowledge": True,
        "knowledge": "A-2,B-2", "knowledgeInFullBudgetFile": "A-2,B-2",
    }))
    with pytest.raises(ValueError, match="synchronize"):
        Budget.open(budget)


def test_rejects_diff_created_during_read(budget, monkeypatch):
    read_json = reader._read_json

    def add_diff(path):
        result = read_json(path)
        if path.name == "Budget.yfull":
            (path.parent / "new.ydiff").write_text(json.dumps({"endVersion": "A-4"}))
        return result

    monkeypatch.setattr(reader, "_read_json", add_diff)
    with pytest.raises(ValueError, match="changed during the read"):
        Budget.open(budget)
