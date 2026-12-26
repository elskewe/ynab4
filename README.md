# ynab4

[![Coverage](https://codecov.io/gh/elskewe/ynab4/branch/master/graph/badge.svg)](https://codecov.io/gh/elskewe/ynab4)

Read saved budgets from the YNAB 4 desktop application using Python 3.11 or later.
The reader uses only the standard library and opens budget files read-only.

## Getting started

Install from PyPI with `uv pip install ynab4`.

```python
from datetime import date

from ynab4 import Budget

budget = Budget.open("My Budget.ynab4")
print(budget)
checking = budget.account("Checking")
print(checking.cleared_balance(through=date(2026, 12, 31)))
print(checking.working_balance(through=date(2026, 12, 31)))

for transaction in checking.transactions():
    print(transaction.date, transaction.amount)
```

Pass the budget directory containing `Budget.ymeta`.
Each call to `Budget.open` reads one saved snapshot.
Use `budget.accounts` and `budget.payees` to browse active records, or `budget.account(name)` and `budget.payee(name)` to look up a unique name.
Missing or ambiguous names raise `ValueError`.

## Public API

Import `Budget`, `Account`, `Payee`, `Transaction`, `Split`, `TransactionRow`, `CategoryAllocation`, `TransactionTotal`, `CategoryInfo`, `CategoryBudget`, `SpecialCategory` and `ensure_ynab_closed` from `ynab4`.
The supported API covers these exports and the methods and attributes documented here.
Use `Budget.open()` to read a budget. The low-level `ynab4.snapshot.read_snapshot()` function and record factories are internal.

## Transactions

```python
shop = budget.payee("Shop")
for transaction in checking.transactions(payee=shop, on=date(2026, 12, 1)):
    print(transaction.payee.name, transaction.amount)

for payment in checking.scheduled_transactions():
    print(payment.date, payment.amount)
```

Both methods yield `Transaction` objects and accept the same filters.
The reader parses amounts, dates and clearing status once when opening the budget.
Invalid values raise `ValueError` during that read.
Amounts are signed `Decimal` values and dates are `datetime.date` objects.
A transaction's `payee` is an active `Payee` or `None` if the reference is missing or unresolved.
For posted entries, `is_cleared` is true for cleared and reconciled transactions.
Use `include_deleted=True` to inspect deleted entries.
For records containing only an import ID, `fitid` is available and `date` and `amount` are `None`.

## Transaction totals and monthly budgets

```python
totals = budget.transaction_totals(
    account="Checking", start=date(2026, 12, 1), end=date(2026, 12, 31), group_by="category"
)
for total in totals:
    print(total.group, total.count, total.amount)

for row in budget.monthly_budget(date(2026, 12, 1)):
    print(row.category, row.budgeted, row.activity, row.available)
```

`transaction_totals()` returns a list of `TransactionTotal` rows for posted entries.
All filters are optional. Use exact names for `account`, `category` and `payee`, or pass a category ID.
The default `account_scope="all"` includes on-budget and off-budget accounts.
Use `account_scope="on_budget"` to match the accounts used by `monthly_budget()`, including accounts with a missing budget flag.
Use `account_scope="off_budget"` for accounts explicitly marked off-budget.
When combined with `account`, both filters must match.
If multiple categories share a name, use the ID from `list_categories()` or `monthly_budget()`.
Ambiguous names raise `ValueError`.
Category groups use IDs, so categories with the same name have separate totals.
Category groups, category-filtered totals and monthly budget rows include `category_id` and `master_category`.
These fields are `None` when the corresponding information is unavailable.
Use `SpecialCategory` for income, transfers and entries without a spending category.
For example, `budget.transaction_totals(category=SpecialCategory.OFF_BUDGET)` selects uncategorized entries from off-budget accounts without a transfer target.
Transfers with a spending category use that category.
Both date boundaries are inclusive. Group by `account`, `category` or `payee`, or omit `group_by` for one total.
For splits, each group counts the parent once and sums only the matching parts.
`Transaction.category_id` stores the parent category ID. Each active `Split` in `Transaction.splits` has a `category_id` and an `amount`.
The `is_transfer` flag on a transaction or split identifies entries with a target account.
`Transaction.allocations()` combines amounts by category ID.

`budget.list_transactions()` uses the same filters as `transaction_totals()` and returns one `TransactionRow` per matching posted entry.
The default is the 50 newest matches. Set `order="oldest"` for ascending dates and `limit` to an integer from 1 to 200.
Each row includes the date, account, payee, clearing status and signed amounts.
`transaction_amount` covers the entire entry.
`amount` sums the matching parts, which `allocations` lists by category ID and name.
For example, filtering a 12.35 purchase split between 7.25 for food and 5.10 for books by food returns `amount=-7.25` and `transaction_amount=-12.35`.

`Budget.categories` maps active spending category IDs to names.
`budget.list_categories()` returns `CategoryInfo` rows with category names, IDs and master category names, plus special transaction filters.
Use the category label for special filters without an ID.
`monthly_budget()` returns one `CategoryBudget` per category for the calendar month containing the given date.
Activity sums signed posted amounts from on-budget accounts. Available adds activity and budgeted amounts to the previous balance.
Positive balances carry forward. Negative balances carry forward when YNAB marks overspending as `Confined`.

## Account balances

`Account.cleared_balance()` sums cleared and reconciled entries.
`Account.working_balance()` also includes uncleared entries.
Both return signed `Decimal` amounts and exclude deleted and scheduled entries.
Without a cutoff, the sum includes all posted dates.
The optional `through` date is inclusive.
For reconciliation, use `checking.cleared_balance(through=date(2026, 12, 31), reject_later_cleared=True)`.
This raises `ValueError` if a cleared or reconciled entry is dated January 1 or later.
By default, the calculation ignores entries after the cutoff.
The option requires `through` and ignores later uncleared entries.
The calculation requires whole cents and counts verified splits once.
When YNAB matches an imported entry to a manual entry, the balance counts the parent once using its date, amount and clearing status.
Unsupported matches and inconsistent splits raise `ValueError`.

## Reading while YNAB is open

By default the reader checks the saved files even if YNAB is running.
It selects a full snapshot that includes the versions of all other full snapshots and checks locally visible device and diff versions.
It raises `ValueError` for conflicting snapshots, newer changes in `.ydiff` files, or changes detected in the file list or modification times during a read.
The reader does not apply diffs.
Edits still in memory or awaiting cloud synchronization may be missing.
For current balances, synchronize and close YNAB before reading.

On Windows, `Budget.open(path, require_closed=True)` calls `ensure_ynab_closed()` before reading.
You can also call `ensure_ynab_closed()` directly. It uses `tasklist` and raises `ValueError` if `YNAB 4.exe` is running.
On other platforms, close the application yourself.
File access errors and process check failures propagate to the caller.

## MCP server

Install the optional MCP extra and run the server over stdio.

```sh
uv pip install "ynab4[mcp]"
ynab4-mcp "My Budget.ynab4"
```

In your MCP client, set the command to `ynab4-mcp` and pass the absolute path to the directory containing `Budget.ymeta` as its sole argument.
You can also set `YNAB4_BUDGET` in the server environment. The argument takes precedence.
Each call reads the latest consistent saved snapshot. The server only reads budget files.

| Tool | Inputs | Result |
| --- | --- | --- |
| `list_accounts` | None | Active account names, IDs, budget status and visibility, including hidden accounts |
| `list_categories` | None | Active spending categories with IDs and master names, plus special transaction filters |
| `list_payees` | None | Active payee names and IDs, including payees without posted activity |
| `transactions` | Optional `account`, `account_scope`, `category`, `payee`, `start`, `end`, `group_by` | Posted transaction counts and signed totals, optionally grouped by account, category or payee |
| `list_transactions` | Same filters as `transactions`, plus `order` and `limit` | Individual posted entries with matching category allocations, ordered by date |
| `account_balances` | Optional `account` and `through` | Budget status, cleared and working balances for one or all active accounts |
| `monthly_budget` | Required `month` in `YYYY-MM` format | Budgeted, activity and available amounts per spending category |

Call `list_accounts` to discover the exact names to use in the `account` filter.
Use the `name` from `list_payees` for the `payee` filter and the `category_id` from `list_categories` for the `category` filter.
The `on_budget` and `hidden` flags are `null` when absent from the snapshot.
Use inclusive `YYYY-MM-DD` dates and exact names. Category filters also accept IDs.
The structured response contains a `result` array with monetary amounts encoded as decimal strings.

## Development

Install from this directory with `uv pip install .`.
Run `uv run --locked pytest` against synthetic budgets and `uv build` to create the wheel and source distribution.
Run `uv run --locked --extra mcp pytest` to include the stdio integration tests.
