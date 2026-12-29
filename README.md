# ynab4

[![Coverage](https://codecov.io/gh/elskewe/ynab4/branch/master/graph/badge.svg)](https://codecov.io/gh/elskewe/ynab4)

Read saved budgets from the YNAB 4 desktop application in Python or through an MCP client.
Both options read local files without changing your budget.

Use the budget folder containing `Budget.ymeta`. For the latest balances, sync and close YNAB before reading. Changes still in memory or awaiting sync may be missing.

## Python

I aim to keep the Python API stable, but minor releases in the 0.x series may introduce breaking changes.
The [changelog](CHANGELOG.md) will list any breaking changes.

Install with `uv pip install ynab4`. The library requires Python 3.11 or later and uses only the standard library.

```python
from ynab4 import Budget

budget = Budget.open("My Budget.ynab4")
for account in budget.accounts:
    print(account.name, account.cleared_balance(), account.working_balance())

for transaction in budget.list_transactions(limit=5):
    payee = transaction.payee or "No payee"
    print(transaction.date, payee, transaction.amount)
```

See the [Python API reference](docs/python.md) for scheduled payments, transaction filters, monthly budgets and reconciliation.

## MCP server

Install the optional server with `uv pip install "ynab4[mcp]"`. In your MCP client, configure a stdio server with these settings.

- **Command** `ynab4-mcp` or the full path to the installed executable
- **Argument** The absolute path to your budget folder

You can also set `YNAB4_BUDGET` in the server environment. The command-line argument takes precedence. Each tool reads a fresh snapshot of the saved budget.

| Tool | What you can do |
| --- | --- |
| `list_accounts` | Find accounts and see which are hidden or off-budget. |
| `list_categories` | Browse spending categories and their parent groups. |
| `list_payees` | Find payees, including those with no posted transactions. |
| `account_balances` | Check cleared and working balances, including past balances. |
| `net_worth` | Get monthly assets, liabilities and net worth across all active accounts. Defaults to full history. Optionally set `start` and `end` as YYYY-MM-DD dates. |
| `list_transactions` | Review individual purchases, payments and category splits. |
| `list_scheduled_transactions` | Review scheduled payments and their saved dates. |
| `transactions` | Compare transaction counts and totals by account, category or payee. |
| `monthly_budget` | See how much you budgeted, spent and have available in each category. |

## Development

Run `uv run --locked pytest` for the library tests or `uv run --locked --extra mcp pytest` to include MCP integration tests. Both use synthetic budgets. Build the package with `uv build`.

See the [changelog](CHANGELOG.md) for release notes and the [release guide](docs/releasing.md) for PyPI setup and publishing.
