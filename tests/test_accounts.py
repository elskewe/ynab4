"""Verify transaction selection and cleared balances independently of monthly close."""

import json
from datetime import date
from decimal import Decimal

import pytest

from ynab4 import Account, Budget, Payee, Transaction


def _open_budget(path, transactions, *, scheduled=None):
    """Replace the fixture's entries before opening the budget through the public API."""
    full = path / "data" / "device" / "Budget.yfull"
    snapshot = json.loads(full.read_text())
    snapshot["transactions"] = transactions
    snapshot["scheduledTransactions"] = scheduled or []
    full.write_text(json.dumps(snapshot))
    return Budget.open(path)


def test_budget_summary_counts_active_entries_only(budget, capsys):
    entry = {"accountId": "a", "date": "2026-12-01", "amount": 10}
    saved = _open_budget(budget, [entry, {**entry, "isTombstone": True}], scheduled=[entry])
    print(saved)
    assert capsys.readouterr().out == "Budget(accounts=1, payees=1, transactions=1, scheduled_transactions=1)\n"


def test_cleared_balance_counts_verified_split_once(budget):
    entry = {
        "accountId": "a", "entityType": "transaction", "date": "2026-12-01", "cleared": "Cleared",
        "amount": -10.25, "subTransactions": [{"amount": -2.25}, {"amount": -8}, {"isTombstone": True}],
    }
    account = _open_budget(budget, [entry]).account("Checking")
    assert account.cleared_balance() == Decimal("-10.25")


@pytest.mark.parametrize(("fields", "reason"), [
    ({"subTransactions": [{"amount": 5}]}, "split amounts do not sum"),
    ({"subTransactions": {}}, "invalid subTransactions"),
    ({"subTransactions": [None]}, "invalid split entry"),
    ({"subTransactions": [{"amount": "10"}]}, "invalid split amount"),
    ({"matchedTransactions": [{}]}, "matchedTransactions present"),
    ({"entityType": "unknown"}, "unexpected entityType"),
])
def test_balance_error_identifies_posted_entry_and_reason(budget, fields, reason):
    entry = {"accountId": "a", "entityType": "transaction", "date": "2026-12-01", "cleared": "Cleared", "amount": 10}
    account = _open_budget(budget, [entry, {**entry, **fields}]).account("Checking")
    with pytest.raises(ValueError, match=f"posted entry 2: {reason}"):
        account.cleared_balance()


def test_balances_use_signed_posted_amounts_and_inclusive_cutoff(budget):
    entry = {"accountId": "a", "entityType": "transaction", "date": "2026-12-01", "cleared": "Cleared"}
    transactions = [
        {**entry, "amount": -12.34, "cleared": "Reconciled"},
        {**entry, "amount": 2.45},
        {**entry, "amount": 50, "date": "2026-12-02"},
        {**entry, "amount": 100, "cleared": "Uncleared"},
        {**entry, "amount": 200, "accountId": "b"},
        {"accountId": "a", "isTombstone": True},
    ]
    account = _open_budget(budget, transactions, scheduled=[{**entry, "amount": 1000}]).account("Checking")
    assert account.cleared_balance() == Decimal("40.11")
    assert account.cleared_balance(through=date(2026, 12, 1)) == Decimal("-9.89")
    assert account.working_balance() == Decimal("140.11")
    assert account.working_balance(through=date(2026, 12, 1)) == Decimal("90.11")


@pytest.mark.parametrize("status", ["Cleared", "Reconciled"])
def test_reconciliation_rejects_later_cleared_entries_but_ignores_uncleared(budget, status):
    entry = {"accountId": "a", "entityType": "transaction", "date": "2026-12-02", "amount": 10}
    cutoff = date(2026, 12, 1)
    account = _open_budget(budget, [{**entry, "cleared": status}]).account("Checking")
    with pytest.raises(ValueError, match="future-dated cleared"):
        account.cleared_balance(through=cutoff, reject_later_cleared=True)
    account = _open_budget(budget, [{**entry, "cleared": "Uncleared"}]).account("Checking")
    assert account.cleared_balance(through=cutoff, reject_later_cleared=True) == 0


def test_reconciliation_requires_cutoff(budget):
    account = Budget.open(budget).account("Checking")
    with pytest.raises(ValueError, match="cutoff date"):
        account.cleared_balance(reject_later_cleared=True)


@pytest.mark.parametrize(("entry", "reason"), [
    ({"FITID": "import-1"}, "Incomplete transaction"),
    ({"date": "2026-12-01", "amount": 10}, "Missing clearing status"),
    ({"date": "2026-12-01", "amount": 1.001, "cleared": "Cleared"}, "fractions of a cent"),
])
def test_balances_reject_unusable_posted_entries(budget, entry, reason):
    record = {"accountId": "a", "entityType": "transaction", **entry}
    account = _open_budget(budget, [record]).account("Checking")
    with pytest.raises(ValueError, match=reason):
        account.cleared_balance()
    with pytest.raises(ValueError, match=reason):
        account.working_balance()


@pytest.mark.parametrize(("fields", "reason"), [
    ({"accountId": None}, "valid account ID"),
    ({"isTombstone": 1}, "deletion status"),
    ({"date": "2026-02-30"}, "transaction date"),
    ({"cleared": "Unknown"}, "clearing status"),
])
def test_open_rejects_invalid_transaction_fields(budget, fields, reason):
    entry = {"accountId": "a", "date": "2026-12-01", "amount": 10, **fields}
    with pytest.raises(ValueError, match=reason):
        _open_budget(budget, [entry])


def test_deleted_entry_without_account_is_skipped(budget):
    account = _open_budget(budget, [{"isTombstone": True}]).account("Checking")
    assert list(account.transactions(include_deleted=True)) == []


def test_transaction_filters_apply_to_account_payee_date_and_deletion(budget):
    entry = {"accountId": "a", "payeeId": "p", "date": "2026-12-01", "amount": -3.25}
    transactions = [
        entry,
        {**entry, "accountId": "b"},
        {**entry, "payeeId": "q"},
        {**entry, "date": "2026-12-02"},
        {**entry, "isTombstone": True},
    ]
    saved = _open_budget(budget, transactions, scheduled=[{**entry, "amount": -15}])
    account = saved.account("Checking")
    payee = saved.payee("Shop")
    matches = list(account.transactions(payee=payee, on=date(2026, 12, 1)))
    assert len(matches) == 1
    assert isinstance(matches[0], Transaction)
    assert matches[0].payee is payee
    assert matches[0].amount == Decimal("-3.25")
    assert next(account.scheduled_transactions(payee=payee)).amount == Decimal("-15")


def test_deleted_import_can_be_found_without_reading_missing_fields(budget):
    entry = {"accountId": "a", "FITID": "import-1", "isTombstone": True}
    account = _open_budget(budget, [entry]).account("Checking")
    assert list(account.transactions()) == []
    deleted = next(account.transactions(include_deleted=True))
    assert deleted.is_deleted
    assert deleted.fitid == "import-1"
    assert deleted.date is None
    assert deleted.amount is None


@pytest.mark.parametrize("value", [True, "1.25", float("inf"), float("nan")])
def test_transaction_amount_rejects_invalid_values(budget, value):
    with pytest.raises(ValueError, match="amount"):
        _open_budget(budget, [{"accountId": "a", "date": "2026-12-01", "amount": value}])


def test_record_factories_attach_only_the_accounts_transactions():
    payee = Payee.from_record({"entityId": "p", "name": "Shop"})
    entry = Transaction.from_record({"date": "2026-12-01", "amount": -1.23}, payee)
    account = Account.from_record(
        {"entityId": "a", "accountName": "Checking", "onBudget": True, "hidden": False},
        posted_by_account={"a": [entry], "b": [entry]},
    )
    assert account.name == "Checking"
    assert account.on_budget is True
    assert account.hidden is False
    assert list(account.transactions()) == [entry]
    assert entry.payee == Payee(id="p", name="Shop")
    assert list(account.scheduled_transactions()) == []


@pytest.mark.parametrize("factory", [Account.from_record, Payee.from_record])
def test_record_factories_require_an_entity_id(factory):
    with pytest.raises(ValueError, match="no valid ID"):
        factory({"entityId": ""})


def test_transaction_constructor_copies_parsed_values():
    record = {"date": "2026-12-01", "amount": -1.23, "cleared": "Reconciled", "FITID": "import-1"}
    entry = Transaction.from_record(record, payee=None)
    record.clear()
    assert entry.date == date(2026, 12, 1)
    assert entry.amount == Decimal("-1.23")
    assert entry.is_cleared is True
    assert entry.fitid == "import-1"
