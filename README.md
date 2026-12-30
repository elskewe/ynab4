# ynab4

[![PyPI version](https://img.shields.io/pypi/v/ynab4)](https://pypi.org/project/ynab4/)
[![Python versions](https://img.shields.io/pypi/pyversions/ynab4)](https://pypi.org/project/ynab4/)
[![Tests](https://github.com/elskewe/ynab4/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/elskewe/ynab4/actions/workflows/tests.yml)
[![Coverage](https://codecov.io/gh/elskewe/ynab4/branch/main/graph/badge.svg)](https://codecov.io/gh/elskewe/ynab4)

Read saved budgets from the YNAB 4 desktop application in Python or through an MCP client.
Both options read local files without changing your budget.

Use the budget folder containing `Budget.ymeta`.
For the latest balances, sync and close YNAB before reading.
Changes still in memory or awaiting sync may be missing.

## Python

I aim to keep the Python API stable, but minor releases in the 0.x series may introduce breaking changes.
The [changelog](CHANGELOG.md) will list any breaking changes.

The library requires Python 3.11 or later and uses only the standard library.
Run `python -m pip install ynab4` to install the library.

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

We recommend `uvx` for MCP setup, but it's optional.

1. Install [uv](https://docs.astral.sh/uv/getting-started/installation/).
2. Find your budget folder and copy its full path.
   Choose the folder that contains `Budget.ymeta`.
   It usually is called something like `BudgetName~458DEA32.ynab4`
3. In your app's MCP settings, add a local server named `ynab4`.
   Select **stdio** if asked for the connection type.
   Enter `uvx` as the command and add these four arguments in order, one per field.
   Replace the last argument with your folder path, keeping it together even if it contains spaces.

   ```text
   --from
   ynab4[mcp]
   ynab4-mcp
   C:\Users\<name>\Documents\BudgetName~458DEA32.ynab4
   ```

   If your app uses a JSON configuration file with an `mcpServers` section, use this example.
   Double each backslash in Windows paths.
   On macOS, use a path like `/Users/<name>/Documents/BudgetName~458DEA32.ynab4`.
   On Linux, use a path like `/home/<name>/Documents/BudgetName~458DEA32.ynab4`.

   ```json
   {
     "mcpServers": {
       "ynab4": {
         "command": "uvx",
         "args": ["--from", "ynab4[mcp]", "ynab4-mcp", "C:\\Users\\Alex\\Documents\\My Budget.ynab4"]
       }
     }
   }
   ```

4. Save the settings, restart the app and ask “Which accounts are in my YNAB 4 budget?”
   If the app can't find `uvx`, run `where.exe uvx` on Windows or `which uvx` on macOS or Linux and use the full executable path as the command.

To install the server without `uvx`, run `python -m pip install "ynab4[mcp]"` or `uv tool install "ynab4[mcp]"`.
In step 3, use `ynab4-mcp` as the command and the full budget folder path as its only argument.
If your app can't find `ynab4-mcp`, use the full path to the executable as the command.

You can also set `YNAB4_BUDGET` in the server environment.
The command-line argument takes precedence.
Each tool reads a fresh snapshot of the saved budget.

| Tool | What you can do |
| --- | --- |
| `list_accounts` | Find accounts and see which are hidden or off-budget. |
| `list_categories` | Browse spending categories and their parent groups. |
| `list_payees` | Find payees, including those with no posted transactions. |
| `account_balances` | Check cleared and working balances, including past balances. |
| `net_worth` | Get monthly assets, liabilities and net worth across all active accounts. Defaults to full history. Optionally set `start` and `end` as YYYY-MM-DD dates. |
| `net_worth_breakdown` | Explain changes in net worth through on-budget income and expenses, off-budget account changes and starting balances. Set `aggregate: true` for one row covering the selected period. |
| `budget_surplus_trend` | Get monthly income, expenses, net transfers out of the budget, surplus and surplus rate. Set inclusive `start` and `end` dates or use `average: true` for one row of monthly averages. |
| `liquidity_buffer` | Get months of expenses covered by Checking, Savings and Cash balances. Override `account_ids`, the number of preceding full `months` (default 3), or the balance date `through` (default today). |
| `list_transactions` | Review individual purchases, payments and category splits. |
| `list_scheduled_transactions` | Review scheduled payments and their saved dates. |
| `transactions` | Compare transaction counts and totals by account, category or payee. |
| `monthly_budget` | See how much you budgeted, spent and have available in each category. |

## Development

### Run the MCP server from a local checkout

Follow the [MCP setup](#mcp-server) with `uvx` as the command and use these arguments in step 3.
Replace the first path with the absolute path to the checkout folder containing `pyproject.toml`.
Keep `[mcp]` attached to that path in the same argument. Replace the last path with your budget folder.

```text
--refresh-package
ynab4
--from
C:\Users\Alex\Projects\ynab4[mcp]
ynab4-mcp
C:\Users\Alex\Documents\My Budget.ynab4
```

In JSON, use this server entry under `mcpServers`.

```json
{
  "ynab4-dev": {
    "command": "uvx",
    "args": [
      "--refresh-package", "ynab4",
      "--from", "C:\\Users\\Alex\\Projects\\ynab4[mcp]",
      "ynab4-mcp", "C:\\Users\\Alex\\Documents\\My Budget.ynab4"
    ]
  }
}
```

After editing the source, restart the server or your app. `--refresh-package ynab4` tells `uvx` to rebuild from the checkout on startup.

### Tests and builds

Run `uv run --locked pytest` for the library tests or `uv run --locked --extra mcp pytest` to include MCP integration tests.
Both use synthetic budgets.
Build the package with `uv build`.

See the [changelog](CHANGELOG.md) for release notes and the [release guide](docs/releasing.md) for PyPI setup and publishing.
