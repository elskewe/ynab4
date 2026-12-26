"""Verify transaction selection and cleared balances independently of monthly close."""

import json
from datetime import date
from decimal import Decimal

import pytest

from ynab4 import Account, Budget, Payee, Transaction


def _open_budget(path, transactions, *, scheduled=None, accounts=None):
    """Replace the fixture's entries before opening the budget through the public API."""
    full = path / "data" / "device" / "Budget.yfull"
    snapshot = json.loads(full.read_text())
    if accounts is not None:
        snapshot["accounts"] = accounts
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


@pytest.mark.parametrize("before_deletion", [True, False])
def test_split_transfer_counts_each_account_once(budget, before_deletion):
    accounts = [{"accountName": "Checking", "entityId": "a"}, {"accountName": "Savings", "entityId": "b"}]
    entry = {"entityType": "transaction", "date": "2026-12-26", "cleared": "Uncleared"}
    parts = [
        {"entityType": "subTransaction", "parentTransactionId": "split", "amount": -10},
        {"entityType": "subTransaction", "parentTransactionId": "split", "amount": -15,
         "entityId": "part", "targetAccountId": "b", "transferTransactionId": "part_T_0"},
    ]
    # YNAB omitted the removed part from the next full snapshot.
    if before_deletion:
        parts.append({"entityType": "subTransaction", "parentTransactionId": "split", "amount": -5})
    total = -30 if before_deletion else -25
    source = {**entry, "accountId": "a", "entityId": "split", "amount": total, "subTransactions": parts}
    destination = {
        **entry, "accountId": "b", "entityId": "part_T_0", "amount": 15,
        "targetAccountId": "a", "transferTransactionId": "part",
    }
    saved = _open_budget(budget, [source, destination], accounts=accounts)
    assert saved.account("Checking").working_balance() == total
    assert saved.account("Savings").working_balance() == 15
    assert saved.account("Checking").cleared_balance() == saved.account("Savings").cleared_balance() == 0


@pytest.fixture
def matched_import():
    entry = {"accountId": "a", "entityType": "transaction", "date": "2026-12-22",
             "amount": -12.35, "cleared": "Uncleared", "accepted": True}
    imported = {"source": "Imported", "FITID": "import-1", "cleared": "Cleared", "accepted": False}
    nested = {
        "entityType": "matchedTransaction", "parentTransactionIdIfMatched": "Transaction/import-1",
        "accountId": "a", "amount": -12.35,
    }
    matched = {
        **entry, **imported, "entityId": "Transaction/import-1",
        "matchedTransactions": [
            {**nested, **imported, "entityId": "bank", "date": "2026-12-23"},
            {**nested, "entityId": "manual", "date": entry["date"], "cleared": "Uncleared", "accepted": True},
        ],
    }
    return [{**entry, "isTombstone": True}, matched]


def test_import_matches_manual_transaction_on_original_date(budget, matched_import):
    account = _open_budget(budget, matched_import).account("Checking")
    assert len(list(account.transactions())) == 1
    assert account.working_balance(through=date(2026, 12, 21)) == 0
    assert account.working_balance(through=date(2026, 12, 22)) == Decimal("-12.35")
    assert account.cleared_balance(through=date(2026, 12, 22)) == Decimal("-12.35")
    assert account.working_balance() == Decimal("-12.35")


@pytest.mark.parametrize("changes", [
    {"amount": -15}, {"amount": "invalid"}, {"accountId": "b"}, {"entityId": "manual"},
    {"entityId": None}, {"entityType": "transaction"}, {"isTombstone": True},
    {"parentTransactionIdIfMatched": "other"}, {"date": "invalid"}, {"cleared": None},
    {"source": "Manual"},
])
def test_balance_rejects_malformed_match(budget, matched_import, changes):
    matched_import[1]["matchedTransactions"][0].update(changes)
    account = _open_budget(budget, matched_import).account("Checking")
    with pytest.raises(ValueError, match="invalid matchedTransactions"):
        account.working_balance()


@pytest.mark.parametrize(("parent_id", "matches"), [
    ("parent", {}), ("parent", [None]), ("parent", [None, None]), (None, [{}, {}]),
])
def test_balance_rejects_invalid_match_list(budget, parent_id, matches):
    entry = {
        "accountId": "a", "entityId": parent_id, "entityType": "transaction",
        "date": "2026-12-22", "cleared": "Cleared", "amount": -12.35, "matchedTransactions": matches,
    }
    account = _open_budget(budget, [entry]).account("Checking")
    with pytest.raises(ValueError, match="invalid matchedTransactions"):
        account.cleared_balance()


@pytest.mark.parametrize(("fields", "reason"), [
    ({"subTransactions": [{"amount": 5}]}, "split amounts do not sum"),
    ({"subTransactions": {}}, "invalid subTransactions"),
    ({"subTransactions": [None]}, "invalid split entry"),
    ({"subTransactions": [{"amount": "10"}]}, "invalid split amount"),
    ({"matchedTransactions": [{}]}, "invalid matchedTransactions"),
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
    ({"targetAccountId": []}, "transfer target account ID"),
])
def test_open_rejects_invalid_transaction_fields(budget, fields, reason):
    entry = {"accountId": "a", "date": "2026-12-01", "amount": 10, **fields}
    with pytest.raises(ValueError, match=reason):
        _open_budget(budget, [entry])


def test_open_rejects_invalid_schedule_frequency(budget):
    entry = {
        "accountId": "a", "entityType": "scheduledTransaction", "date": "2026-12-01",
        "amount": 10, "frequency": 1,
    }
    with pytest.raises(ValueError, match="schedule frequency"):
        _open_budget(budget, [], scheduled=[entry])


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
