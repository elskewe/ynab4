# Changelog

This file records notable changes to ynab4.
It follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- Use `Budget.net_worth_breakdown()` or the MCP `net_worth_breakdown` tool to explain net worth changes by month or across a selected period.
  The breakdown shows income minus expenses, each off-budget account's contribution and starting balances.
- Use `Budget.budget_surplus_trend()` or the MCP `budget_surplus_trend` tool to track monthly income, expenses, net transfers out of the budget, surplus and surplus rate.
  Both count income when received and exclude transfers between on-budget accounts and starting balances.
  Set `average` to return one row of monthly averages for the selected period.
- Use `Budget.liquidity_buffer()` or the MCP `liquidity_buffer` tool to see how many months of expenses your cash covers.
  Both compare today's Checking, Savings and Cash working balances with average monthly spending over the last three (by default) complete calendar months.
- Read the saved account type with `Account.account_type`.
  Use `Account.is_liquid` to check whether an account is a liquid asset.

## [0.2.0] - 2026-12-29

### Added

- Get monthly assets, liabilities and net worth with `Budget.net_worth()` or the MCP `net_worth` tool.
  Both cover the full posted transaction history by default and accept optional start and end dates.
- Use `Budget.posted_date_range()` to find the first and last posted transaction dates across active accounts.

## [0.1.0] - 2026-12-26

### Added

- Read saved YNAB 4 budgets with `Budget.open()` on Python 3.11 or later.
  The library uses only the standard library and opens budgets read-only.
- Look up accounts, categories and payees.
  Search payees by name and page through the results.
- Review posted and scheduled transactions, including transfers and category splits.
  Filter posted entries by date, account, category, payee or clearing status.
- Group transaction counts and totals by account, category or payee.
  Check monthly budgeted, spent and available amounts by category.
- Calculate cleared and working balances as of a given date and check for later cleared entries during reconciliation.
- Install `ynab4[mcp]` to query saved budgets through the `ynab4-mcp` stdio server.
  Each tool reads a fresh snapshot.

[unreleased]: https://github.com/elskewe/ynab4/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/elskewe/ynab4/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/elskewe/ynab4/tree/v0.1.0
