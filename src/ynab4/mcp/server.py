"""Read-only MCP access to one local YNAB 4 budget."""

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal

from ynab4 import (
    Budget, BudgetSurplus, CategoryBudget, CategoryInfo, LiquidityBuffer, NetWorth, NetWorthBreakdown,
    PayeePage, TransactionRow, TransactionTotal,
)


@dataclass(frozen=True)
class AccountInfo:
    account: str
    account_id: str
    on_budget: bool | None
    hidden: bool | None


@dataclass(frozen=True)
class AccountBalance:
    account: str
    account_id: str
    on_budget: bool | None
    cleared: Decimal
    working: Decimal


@dataclass(frozen=True)
class TotalListing:
    result: list[TransactionTotal]
    next_offset: int | None


@dataclass(frozen=True)
class TransactionListing:
    result: list[TransactionRow]
    next_offset: int | None


def create_server(path: str | Path):
    # Defer optional imports so ynab4.mcp and ynab4-mcp --help work without the SDK.
    from mcp.server.fastmcp import FastMCP
    from mcp.types import ToolAnnotations
    from pydantic import Field

    # FastMCP JSON-decodes strings for union types, turning the literal "null" into None.
    # Keep text filters typed as str and handle omitted or explicit null values at the boundary.
    text_filters = {"account", "account_id", "payee", "payee_id", "category", "search"}

    class StrictFastMCP(FastMCP):
        async def list_tools(self):
            tools = await super().list_tools()
            for tool in tools:
                tool.inputSchema["additionalProperties"] = False
                properties = tool.inputSchema["properties"]
                for key in text_filters.intersection(properties):
                    properties[key]["type"] = ["string", "null"]
            return tools

        async def call_tool(self, name, arguments):
            # FastMCP otherwise silently drops extra arguments before calling the tool.
            for tool in await self.list_tools():
                if tool.name == name:
                    unknown = arguments.keys() - tool.inputSchema.get("properties", {})
                    if unknown:
                        raise ValueError(f"Unknown arguments for {name}: {', '.join(sorted(unknown))}")
                    # Check the wire values before FastMCP decodes "null" or Pydantic accepts timestamps.
                    for key in ("start", "end", "through"):
                        value = arguments.get(key)
                        if value is not None and (
                            not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value)
                        ):
                            raise ValueError(f"{key} must be a YYYY-MM-DD date or null.")
                    if arguments.get("cleared") is not None and not isinstance(arguments["cleared"], bool):
                        raise ValueError("cleared must be true, false or null.")
                    arguments = {
                        key: value for key, value in arguments.items()
                        if key not in text_filters or value is not None
                    }
                    break
            return await super().call_tool(name, arguments)

    server = StrictFastMCP(
        "ynab4",
        instructions=(
            "Use list_accounts, list_categories and list_payees to find exact names and IDs. "
            "Use transactions without group_by for a complete total and list_transactions for individual entries. "
            "Use list_scheduled_transactions for saved schedules, earliest first. "
            "Listings default to 50 matches. "
            'To compare spending with monthly_budget, use account_scope="on_budget" and the same month. '
            "For filtered splits, amount covers the matching parts and transaction_amount covers the full entry."
        ),
    )
    read_only = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)

    @server.tool(annotations=read_only)
    def list_accounts() -> list[AccountInfo]:
        """List active accounts, including hidden accounts, without calculating balances.
        Use account_id or the unique account name in transaction and balance queries.
        The on_budget and hidden flags are null when absent from the snapshot.
        """
        return [
            AccountInfo(
                account=item.name,
                account_id=item.id,
                on_budget=item.on_budget,
                hidden=item.hidden,
            )
            for item in Budget.open(path).accounts
        ]

    @server.tool(annotations=read_only)
    def list_categories() -> list[CategoryInfo]:
        """List active spending categories and special transaction filters without a date range.
        Pass category_id as category in transaction queries, especially for duplicate names.
        Special filters such as Transfer have their own IDs even when a spending category shares the name.
        """
        return Budget.open(path).list_categories()

    @server.tool(annotations=read_only)
    def list_payees(
        search: str = Field(default=None),
        limit: Annotated[int, Field(ge=1, le=200, strict=True)] = 50,
        offset: Annotated[int, Field(ge=0, strict=True)] = 0,
    ) -> PayeePage:
        """List active payees, including those without posted transactions.
        Search by part of a name, ignoring case. Omit search to browse all payees.
        Rows are in result. Pass next_offset as offset with the same search to continue.
        A null next_offset means the last page. Limit results to 1-200 rows (default 50).
        Use the returned id as payee_id or the unique name as payee in transaction queries.
        """
        return Budget.open(path).list_payees(search=search, limit=limit, offset=offset)

    @server.tool(annotations=read_only)
    def transactions(
        account: str = Field(default=None),
        category: str = Field(default=None),
        payee: str = Field(default=None),
        account_id: str = Field(default=None),
        payee_id: str = Field(default=None),
        start: date | None = None,
        end: date | None = None,
        group_by: Literal["account", "category", "payee"] | None = None,
        account_scope: Literal["all", "on_budget", "off_budget"] = "all",
        cleared: bool | None = None,
        order: Literal["snapshot", "amount_asc", "amount_desc", "count_desc"] = "snapshot",
        limit: Annotated[int, Field(ge=1, le=200, strict=True)] = 50,
        offset: Annotated[int, Field(ge=0, strict=True)] = 0,
    ) -> TotalListing:
        """Count posted transactions and sum signed amounts. Use exact names and inclusive YYYY-MM-DD dates.
        Call list_accounts, list_categories and list_payees to discover filters.
        Use account_id or account, and payee_id or payee. Use IDs for duplicate names.
        The default account_scope "all" includes off-budget accounts.
        Use "on_budget" to match monthly_budget, including accounts with a missing flag.
        Use "off_budget" for accounts explicitly marked off-budget.
        Set cleared to true for cleared and reconciled entries or false for uncleared entries.
        Both filters exclude entries with missing status. Omit cleared to include all statuses.
        Group by account, category or payee, or omit grouping for one total.
        For groups, order by first appearance (snapshot), signed amount (amount_asc for most negative
        first, amount_desc for highest first), or transaction count (count_desc for busiest first).
        Rows are in result. Limit groups to 1-200 rows (default 50). Pass next_offset as offset with
        the same filters, grouping and order to continue. A null next_offset means the last page.
        Without grouping the total covers all matches and offset must be zero.
        Filter by a unique category name or ID. For removed categories, use the category_id from grouped totals.
        Groups use IDs. Category groups count only matching parts of splits.
        """
        rows = Budget.open(path).transaction_totals(
            account=account, category=category, payee=payee, start=start, end=end,
            account_id=account_id, payee_id=payee_id,
            group_by=group_by, account_scope=account_scope, cleared=cleared, order=order, limit=limit, offset=offset,
        )
        return TotalListing(result=rows, next_offset=rows.next_offset)

    @server.tool(annotations=read_only)
    def list_transactions(
        account: str = Field(default=None),
        category: str = Field(default=None),
        payee: str = Field(default=None),
        account_id: str = Field(default=None),
        payee_id: str = Field(default=None),
        start: date | None = None,
        end: date | None = None,
        account_scope: Literal["all", "on_budget", "off_budget"] = "all",
        cleared: bool | None = None,
        order: Literal["newest", "oldest"] = "newest",
        limit: Annotated[int, Field(ge=1, le=200, strict=True)] = 50,
        offset: Annotated[int, Field(ge=0, strict=True)] = 0,
    ) -> TransactionListing:
        """List posted transactions by date, newest first by default. Use the same filters as transactions.
        Call list_accounts, list_categories and list_payees to discover filters.
        Use account_id or account, and payee_id or payee. Use IDs for duplicate names.
        Use a unique category name or ID and inclusive YYYY-MM-DD dates.
        Set cleared to false for uncleared entries or true for cleared and reconciled entries.
        Omit cleared to include all statuses, including missing status.
        For removed categories, use the category_id from transactions grouped by category.
        The default account_scope includes off-budget accounts. Limit results to 1-200 rows (default 50).
        Rows are in result. Pass next_offset as offset with the same filters and order to continue.
        A null next_offset means the last page. Each call reads a fresh snapshot.
        Each row represents one purchase or other entry. With a category filter, amount and allocations
        cover only matching split parts. transaction_amount is the full signed amount.
        For transfers, target_account_id identifies the other account. Check each allocation for split targets.
        """
        rows = Budget.open(path).list_transactions(
            account=account, category=category, payee=payee, start=start, end=end,
            account_id=account_id, payee_id=payee_id,
            account_scope=account_scope, cleared=cleared, order=order, limit=limit, offset=offset,
        )
        return TransactionListing(result=rows, next_offset=rows.next_offset)

    @server.tool(annotations=read_only)
    def list_scheduled_transactions(
        account: str = Field(default=None),
        category: str = Field(default=None),
        payee: str = Field(default=None),
        account_id: str = Field(default=None),
        payee_id: str = Field(default=None),
        start: date | None = None,
        end: date | None = None,
        account_scope: Literal["all", "on_budget", "off_budget"] = "all",
        order: Literal["newest", "oldest"] = "oldest",
        limit: Annotated[int, Field(ge=1, le=200, strict=True)] = 50,
        offset: Annotated[int, Field(ge=0, strict=True)] = 0,
    ) -> TransactionListing:
        """List saved schedules once per entry, earliest date first. Frequency is the saved recurrence label.
        Use start and end (inclusive YYYY-MM-DD) for a date range. Set start to today for upcoming entries.
        Use the same account, payee, category and scope filters as list_transactions.
        For transfers, target_account_id identifies the other account. Check each allocation for split targets.
        Rows are in result. Pass next_offset as offset with the same filters and order to continue.
        A null next_offset means the last page. Limit results to 1-200 rows (default 50).
        """
        rows = Budget.open(path).list_transactions(
            account=account, category=category, payee=payee, start=start, end=end,
            account_id=account_id, payee_id=payee_id,
            account_scope=account_scope, order=order, limit=limit, offset=offset, scheduled=True,
        )
        return TransactionListing(result=rows, next_offset=rows.next_offset)

    @server.tool(annotations=read_only)
    def account_balances(
        account: str = Field(default=None), through: date | None = None, account_id: str = Field(default=None),
        reject_later_cleared: Annotated[bool, Field(strict=True)] = False,
    ) -> list[AccountBalance]:
        """Get cleared and working balances for one account or all active accounts.
        Use account_id or the unique account name from list_accounts.
        The optional through date (YYYY-MM-DD) is inclusive. Working balances include uncleared entries.
        For reconciliation, set reject_later_cleared to true and supply through.
        The call then fails if any selected account has a cleared or reconciled entry after that date.
        """
        if reject_later_cleared and through is None:
            raise ValueError("A through date is required when reject_later_cleared is true.")
        budget = Budget.open(path)
        accounts = budget.accounts
        if account is not None or account_id is not None:
            accounts = (budget.account(account, account_id=account_id),)
        return [
            AccountBalance(
                account=item.name,
                account_id=item.id,
                on_budget=item.on_budget,
                cleared=item.cleared_balance(through=through, reject_later_cleared=reject_later_cleared),
                working=item.working_balance(through=through),
            )
            for item in accounts
        ]

    @server.tool(annotations=read_only)
    def monthly_budget(month: Annotated[str, Field(pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$")]) -> list[CategoryBudget]:
        """Get budgeted, signed activity and available amounts per category for a YYYY-MM month.
        Each row includes the category ID and master category name. Available includes carryover.
        """
        return Budget.open(path).monthly_budget(date.fromisoformat(f"{month}-01"))

    @server.tool(annotations=read_only)
    def budget_surplus_trend(
        start: date | None = None, end: date | None = None, average: bool = False,
    ) -> list[BudgetSurplus]:
        """Get monthly income, expenses, net transfers out, surplus and surplus rate for posted on-budget transactions.
        Optional inclusive start and end dates (YYYY-MM-DD) default to the full posted history.
        Income counts on the transaction date, including income assigned to next month.
        Expenses include uncategorized spending and are net of refunds.
        Net transfers out equal transfers to off-budget accounts minus transfers back.
        Transfers between on-budget accounts and Starting Balance entries are excluded.
        Surplus equals income minus expenses and net transfers out.
        Surplus rate is surplus divided by income (0.25 means 25%), or null for nonpositive income.
        Set average to true for one row of monthly averages, counting partial and empty months.
        The rate then uses total surplus divided by total income for the period.
        """
        return Budget.open(path).budget_surplus_trend(start, end, average=average)

    @server.tool(annotations=read_only)
    def net_worth_breakdown(
        start: date | None = None, end: date | None = None, aggregate: bool = False,
    ) -> list[NetWorthBreakdown]:
        """Explain monthly net worth changes across all active accounts.
        Inclusive start and end dates (YYYY-MM-DD) default to the full posted history.
        Set aggregate to true for one row covering the entire range.
        Income minus expenses covers on-budget activity. Expenses include uncategorized spending net of refunds.
        Off-budget effects exclude transfers and starting balances.
        Add income minus expenses, off-budget effects and starting balances to get change.
        """
        return Budget.open(path).net_worth_breakdown(start, end, aggregate=aggregate)

    @server.tool(annotations=read_only)
    def net_worth(start: date | None = None, end: date | None = None) -> list[NetWorth]:
        """Get monthly assets, liabilities and net worth for the full posted transaction history.
        Optional start and end dates (YYYY-MM-DD) default to the first and last months with posted entries.
        The month of start selects the first row. Each row includes prior history through month-end.
        The final row uses the exact end date, inclusive.
        Uses working balances for all active accounts, including hidden and off-budget accounts.
        Assets sum positive balances. Liabilities are positive amounts owed. Net worth is assets minus liabilities.
        """
        return Budget.open(path).net_worth(start, end)

    @server.tool(annotations=read_only)
    def liquidity_buffer(
        account_ids: list[str] | None = None, months: Annotated[int, Field(gt=0)] = 3, through: date | None = None,
    ) -> LiquidityBuffer:
        """Get months of expenses covered by working balances through today or an inclusive YYYY-MM-DD date.
        Defaults to Checking, Savings and Cash account types.
        Supply account_ids to select the entire set of liquid accounts explicitly.
        Average categorized on-budget spending net of refunds over the preceding full calendar months.
        Transfers and income are excluded. Months covered is null for nonpositive average expenses.
        """
        return Budget.open(path).liquidity_buffer(account_ids=account_ids, months=months, through=through)

    return server
