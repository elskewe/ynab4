# Python API reference

## Public API

I aim to keep the Python API stable, but minor releases in the 0.x series may introduce breaking changes.
The [changelog](../CHANGELOG.md) will list any breaking changes.

Import `Budget`, `Account`, `Payee`, `PayeePage`, `Transaction`, `Split`, `TransactionRow`, `TransactionPage`, `CategoryAllocation`, `TransactionTotal`, `TransactionTotalPage`, `CategoryInfo`, `CategoryBudget`, `SpecialCategory` and `ensure_ynab_closed` from `ynab4`.
The supported API covers these exports and the methods and attributes documented here.
Use `Budget.open()` to read a budget.
The low-level `ynab4.snapshot.read_snapshot()` function and record factories are internal.

## Transactions

```python
from datetime import date

from ynab4 import Budget

budget = Budget.open("My Budget.ynab4")
checking = budget.account("Checking")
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

Use `budget.list_payees(search="shop")` to find active payees whose names contain the search text, ignoring case.
The returned `PayeePage` contains payees in `result` in snapshot order.
The default limit is 50 and the maximum is 200.
Pass `next_offset` as `offset` with the same search to continue.
A value of `None` marks the last page.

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

`transaction_totals()` returns a `TransactionTotalPage`, a list of `TransactionTotal` rows for posted entries.
All filters are optional.
Use a unique exact name for `account` or `payee`, or use `account_id` or `payee_id` instead.
Supply only one filter per account or payee.
Use `category` with a unique category name or ID.
For a removed category, use the ID returned by `transaction_totals(group_by="category")` or a transaction's allocations.
The ID remains valid if a posted entry or split references it, even outside the requested date range.
The same lookups are available through `budget.account(account_id="a")` and `budget.payee(payee_id="p")`.
The default `account_scope="all"` includes on-budget and off-budget accounts.
Use `account_scope="on_budget"` to match the accounts used by `monthly_budget()`, including accounts with a missing budget flag.
Use `account_scope="off_budget"` for accounts explicitly marked off-budget.
When combined with `account`, both filters must match.
For posted transactions, use `cleared=True` to select cleared and reconciled entries or `cleared=False` to select uncleared entries.
Both filters exclude entries with missing clearing status.
Omit `cleared` or pass `None` to include all statuses.
If multiple categories share a name, use the ID from `list_categories()` or `monthly_budget()`.
Ambiguous names raise `ValueError`.
Category groups use IDs, so categories with the same name have separate totals.
Category groups, category-filtered totals and monthly budget rows include `category_id` and `master_category`.
These fields are `None` when the corresponding information is unavailable.
Use `SpecialCategory` for income, transfers and entries without a spending category.
For example, `budget.transaction_totals(category=SpecialCategory.OFF_BUDGET)` selects uncategorized entries from off-budget accounts without a transfer target.
Transfers with a spending category use that category.
Both date boundaries are inclusive.
Group by `account`, `category` or `payee`, or omit `group_by` for one total.
Python returns all groups by default.
Set `limit` to 1–200 to page through groups and pass `page.next_offset` as `offset` with the same query until it is `None`.
The default `order="snapshot"` follows first appearance.
Use `amount_asc` for the most negative signed totals first, `amount_desc` for the highest first or `count_desc` for the most entries first.
Ties retain first appearance.
Without grouping, the total includes all matches and `offset` must be zero.
Account and payee groups use IDs and include the display name in `group` and the ID in `account_id` or `payee_id`.
Entries without a resolved payee share a group with both fields set to `None`.
For splits, each group counts the parent once and sums only the matching parts.
`Transaction.category_id` stores the parent category ID.
Each active `Split` in `Transaction.splits` has a `category_id` and an `amount`.
The `is_transfer` flag on a transaction or split identifies entries with a target account.
The `target_account_id` field identifies the other account on that entry.
On an incoming transfer it identifies the source.
`Transaction.allocations()` combines amounts by category ID.

`budget.list_transactions()` uses the same filters as `transaction_totals()` and returns one `TransactionRow` per matching posted entry.
The default is the 50 newest matches.
Set `order="oldest"` for ascending dates and `limit` to an integer from 1 to 200.
Set `offset` to the number of ordered matches to skip.
The default is zero.
The returned `TransactionPage` is a list of rows with a `next_offset` attribute.
Pass `page.next_offset` as `offset` with the same filters and order until `next_offset` is `None`.
Entries on the same day retain their snapshot order.
Each row includes the date, account and payee names and IDs, clearing status and signed amounts.
`transaction_amount` covers the entire entry.
`amount` sums the matching parts, which `allocations` lists by category and target account.
Each allocation includes `target_account_id` when a transfer target exists.
A split can have multiple targets even when the parent has none.
For example, filtering a 12.35 purchase split between 7.25 for food and 5.10 for books by food returns `amount=-7.25` and `transaction_amount=-12.35`.

Use `budget.list_transactions(scheduled=True, order="oldest")` to list saved schedules in date order.
The same pagination and filters apply except for `cleared`, which is only available for posted entries.
Each schedule appears once on its saved date.
The `frequency` field holds the saved recurrence label when available.
It is `None` for posted transactions.

`Budget.categories` maps active spending category IDs to names.
`budget.list_categories()` returns `CategoryInfo` rows with category names, IDs and master category names, plus special transaction filters.
Use `ynab4:transfer`, `ynab4:off-budget` or `ynab4:uncategorized` as the `category` filter when a spending category shares the same name.
These IDs appear in category listings, totals and allocations.
The corresponding `SpecialCategory` members also select these filters when names overlap.
`monthly_budget()` returns one `CategoryBudget` per category for the calendar month containing the given date.
Activity sums signed posted amounts from on-budget accounts.
Available adds activity and budgeted amounts to the previous balance.
Positive balances carry forward.
Negative balances carry forward when YNAB marks overspending as `Confined`.

`Budget.posted_date_range()` returns the earliest and latest dated posted transactions across active accounts as a pair of dates.
It returns `None` if there are no dated posted transactions.

## Budget surplus

`Budget.budget_surplus_trend(start, end)` returns one `BudgetSurplus` row per calendar month, including months with no activity.
Both dates are inclusive. Omit either date to use the start of the first or the end of the last month of posted history.
Each row gives the dates covered by `start` and `through`.

The report uses posted transactions on budget, including uncleared entries.
Income counts on the transaction date, including income assigned to next month.
Expenses include uncategorized spending and deduct refunds.
`net_transfers_out` is the amount transferred to off-budget accounts minus transfers back into the budget.
Categorized transfers count only under `net_transfers_out`.
The report excludes transfers between on-budget accounts and entries with the payee `Starting Balance`.
Split transactions count each allocation separately.

`surplus` equals `income - expenses - net_transfers_out`.
A negative surplus is a deficit.
`surplus_rate` is surplus divided by income, or `None` if income is zero or negative.
For example, income of 100, expenses of 60 and a transfer of 40 to an off-budget account leave zero surplus.

Use `budget.budget_surplus_trend(start, end, average=True)` for a single row of monthly averages across the selected period.
Each calendar month counts once, including partial months and months with no activity.
The surplus rate uses total surplus divided by total income across the period.

## Net worth

`Budget.net_worth(start, end)` returns one `NetWorth` row per calendar month in the inclusive date range.
Both dates are optional. `budget.net_worth()` covers every month from the first through the last dated posted transaction.
Omitting just `start` or `end` uses the corresponding boundary of that history.
If the budget has no dated posted transactions, an open-ended query returns an empty list.

The month of `start` determines the first row.
The day of `start` matters only when checking that `start` is on or before `end`.
Each balance includes all earlier posted transactions, including those before `start`.
The cutoff is the last day of each month, except for the final row, which uses the exact `end` date inclusively.
For example, `budget.net_worth(date(2026, 11, 15), date(2026, 12, 15))` returns balances through November 30 and December 15.

The report uses working balances for all active accounts, including hidden and off-budget accounts.
The `assets` field sums positive balances.
The `liabilities` field sums the absolute values of negative balances.
All three amounts are `Decimal` values.
The `net_worth` field equals assets minus liabilities.

### Net worth breakdown

`budget.net_worth_breakdown(start, end)` returns one `NetWorthBreakdown` per month across all active accounts.
Both dates are inclusive and default to the full posted history.
Use `aggregate=True` for a single breakdown of the selected period.

`income_minus_expenses` subtracts on-budget spending net of refunds from on-budget income.
Expenses include uncategorized spending.
Each entry in `off_budget` shows an account's net change excluding transfers and starting balances.
`starting_balances` lists entries with the payee `Starting Balance` by account.
Transfers between accounts cancel out.

Add `income_minus_expenses` and the effects in `off_budget` and `starting_balances` to get `change`.
This equals `closing_net_worth` minus `opening_net_worth`.
Each `AccountEffect` gives the account ID, name and signed effect.
The report matches the payee name `Starting Balance` ignoring case.
Use `transaction_totals` or `list_transactions` with the account ID and date range to inspect individual contributions.

## Liquidity buffer

`budget.liquidity_buffer(through=date(2027, 1, 15), months=3)` compares working balances through January 15 with average monthly expenses from October through December, including months with zero spending.
The default balance date is today and the default period is three complete calendar months.
The report includes `through`, `account_ids`, `balance`, `expense_start`, `expense_end`, `average_monthly_expenses` and `months_covered`.

`Account.is_liquid` identifies Checking, Savings and Cash accounts by their saved account type.
Pass `account_ids=["a", "c"]` to replace the selection. An empty selection raises `ValueError`.
Expenses include categorized spending across all on-budget accounts, net of refunds, excluding transfers and income.
`months_covered` is `None` when average expenses are zero or negative.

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
You can also call `ensure_ynab_closed()` directly.
It uses `tasklist` and raises `ValueError` if `YNAB 4.exe` is running.
On other platforms, close the application yourself.
File access errors and process check failures propagate to the caller.
