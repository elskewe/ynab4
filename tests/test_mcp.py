"""Exercise the installed stdio server with a synthetic YNAB snapshot."""

import asyncio
import json
import os
import subprocess
import sys
import sysconfig
from pathlib import Path
from unittest.mock import patch

import pytest

from ynab4.mcp.cli import main


@pytest.fixture
def executable():
    name = "ynab4-mcp.exe" if os.name == "nt" else "ynab4-mcp"
    return Path(sysconfig.get_path("scripts")) / name


def test_missing_budget_path(executable, monkeypatch):
    monkeypatch.delenv("YNAB4_BUDGET", raising=False)
    result = subprocess.run([executable], capture_output=True, text=True, timeout=10)
    assert result.returncode == 2
    assert "YNAB4_BUDGET" in result.stderr
    assert not result.stdout


def test_invalid_budget_path(executable, tmp_path):
    result = subprocess.run([executable, tmp_path], capture_output=True, text=True, timeout=10)
    assert result.returncode == 2
    assert "Budget.ymeta" in result.stderr
    assert not result.stdout


def test_missing_sdk(budget, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["ynab4-mcp", str(budget)])
    missing = ModuleNotFoundError(name="mcp")
    with patch("ynab4.mcp.cli.create_server", side_effect=missing), pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 2
    assert "ynab4[mcp]" in capsys.readouterr().err


def test_unrelated_import_error_propagates(budget, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["ynab4-mcp", str(budget)])
    missing = ModuleNotFoundError(name="pydantic")
    with patch("ynab4.mcp.cli.create_server", side_effect=missing), pytest.raises(ModuleNotFoundError) as exc:
        main()
    assert exc.value.name == "pydantic"


@pytest.mark.parametrize("use_env", [False, True])
def test_stdio_queries(query_budget, use_env, executable):
    pytest.importorskip("mcp")
    from jsonschema import validate
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    # The SDK only inherits selected environment variables. Forward coverage.py's subprocess settings.
    env = {key: value for key, value in os.environ.items() if key.startswith("COVERAGE_")}
    env["YNAB4_BUDGET"] = str(query_budget) if use_env else "unused"
    params = StdioServerParameters(
        command=str(executable),
        args=[] if use_env else [str(query_budget)],
        env=env,
    )
    snapshot = query_budget / "data/device/Budget.yfull"
    data = json.loads(snapshot.read_text())
    data["transactions"][0]["categoryId"] = "old"
    data["transactions"][1]["subTransactions"][2]["targetAccountId"] = "b"
    data["transactions"].append({
        "entityType": "transaction", "date": "2026-12-01", "cleared": "Cleared",
        "accountId": "b", "targetAccountId": "a", "amount": 5.1,
    })
    data["payees"][1]["name"] = "null"
    snapshot.write_text(json.dumps(data))
    before = {p: p.read_bytes() for p in query_budget.rglob("*") if p.is_file()}

    async def check():
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            initialized = await session.initialize()
            assert initialized.instructions
            assert "list_transactions" in initialized.instructions
            assert 'account_scope="on_budget"' in initialized.instructions
            tools = (await session.list_tools()).tools
            assert {tool.name for tool in tools} == {
                "list_accounts", "list_categories", "list_payees", "transactions", "list_transactions",
                "account_balances", "monthly_budget", "list_scheduled_transactions", "net_worth",
                "liquidity_buffer", "budget_surplus_trend", "net_worth_breakdown",
            }
            assert all(tool.annotations.readOnlyHint for tool in tools)
            assert all(tool.inputSchema["additionalProperties"] is False for tool in tools)
            assert (await session.call_tool("unknown_tool", {})).isError
            for tool in tools:
                properties = tool.inputSchema["properties"]
                for key in ("account", "account_id", "payee", "payee_id", "category", "search"):
                    if key in properties:
                        validate(None, properties[key])
                        validate("null", properties[key])
                error = await session.call_tool(tool.name, {"unexpected": True})
                assert error.isError and "unexpected" in error.content[0].text

            async def query(name, **args):
                result = await session.call_tool(name, args)
                assert not result.isError, result.content
                return result.structuredContent["result"]

            assert await query("list_accounts") == [
                {"account": "Checking", "account_id": "a", "on_budget": None, "hidden": None},
                {"account": "Tracking", "account_id": "b", "on_budget": False, "hidden": None},
            ]
            assert await query("list_payees") == [
                {"id": "p", "name": "Shop"},
                {"id": "p2", "name": "null"},
            ]
            first_payee = await session.call_tool("list_payees", {"limit": 1})
            assert not first_payee.isError
            assert first_payee.structuredContent == {"result": [{"id": "p", "name": "Shop"}], "next_offset": 1}
            last_payee = await session.call_tool("list_payees", {"offset": 1})
            assert not last_payee.isError
            assert last_payee.structuredContent == {"result": [{"id": "p2", "name": "null"}], "next_offset": None}
            assert await query("list_payees", search="HOP") == [{"id": "p", "name": "Shop"}]
            assert await query("list_payees", search="null") == [{"id": "p2", "name": "null"}]
            assert (await session.call_tool("list_payees", {"limit": 201})).isError
            assert (await session.call_tool("list_payees", {"offset": -1})).isError
            assert await query("list_transactions", payee="null") == []
            assert (await query("transactions", payee="null"))[0]["count"] == 0
            assert await query("transactions", payee=None) == await query("transactions")
            assert await query("transactions", start=None, end=None) == await query("transactions")
            for name in ("transactions", "list_transactions"):
                assert await query(name, cleared=None) == await query(name)
                for invalid in ("null", "false", 0):
                    assert (await session.call_tool(name, {"cleared": invalid})).isError
            assert (await session.call_tool("list_scheduled_transactions", {"cleared": False})).isError
            for cleared, amount, count in [(True, "-22.35", 2), (False, "-2", 1)]:
                filters = {"account_id": "a", "cleared": cleared}
                total = (await query("transactions", **filters))[0]
                assert (total["amount"], total["count"]) == (amount, count)
                rows = await query("list_transactions", **filters)
                assert len(rows) == count and all(row["is_cleared"] is cleared for row in rows)
            assert await query("account_balances", through=None) == await query("account_balances")
            for name, filters in [
                ("transactions", {"start": "null"}),
                ("list_transactions", {"end": 0}),
                ("list_scheduled_transactions", {"start": "2027-01-15T00:00:00"}),
                ("account_balances", {"through": "null"}),
                ("transactions", {"end": "2026-02-30"}),
            ]:
                error = await session.call_tool(name, filters)
                assert error.isError, (name, filters)
            assert (await session.call_tool("account_balances", {"account_id": "null"})).isError
            assert (await session.call_tool("transactions", {"category": "null"})).isError
            scheduled = await query("list_scheduled_transactions")
            assert [row["date"] for row in scheduled] == ["2027-01-01", "2027-01-15"]
            assert scheduled[0]["target_account_id"] == "a"
            assert scheduled[0]["allocations"][0]["target_account_id"] == "a"
            assert scheduled[1]["frequency"] == "Monthly"
            assert await query("list_scheduled_transactions", payee="null") == scheduled[1:]
            assert await query("list_scheduled_transactions", offset=1) == scheduled[1:]
            payments = await query(
                "list_scheduled_transactions", account_id="a", payee_id="p2", category="food",
                start="2027-01-15", end="2027-01-15",
            )
            assert len(payments) == 1
            assert payments[0]["amount"] == "-20" and payments[0]["transaction_amount"] == "-30"
            historical = await query("transactions", group_by="category", end="2026-11-30")
            category_id = historical[0]["category_id"]
            assert category_id == "old"
            assert (await query("transactions", category=category_id))[0]["amount"] == "-10"
            assert (await query("list_transactions", category=category_id))[0]["date"] == "2026-11-30"
            assert (await session.call_tool("transactions", {"category": "typo"})).isError
            categories = await query("list_categories")
            assert categories[:2] == [
                {"category": "Food", "category_id": "food", "master_category": "Everyday"},
                {"category": "Books", "category_id": "books", "master_category": "Everyday"},
            ]
            assert {row["category"] for row in categories[2:]} == {
                "Income for this month", "Income for next month", "Transfer", "Off-budget", "Uncategorized",
            }
            assert await query(
                "transactions", account="Checking", category="Food", payee="Shop",
                start="2026-12-01", end="2026-12-01",
            ) == [
                {"group": None, "count": 1, "amount": "-7.25", "account_id": None, "payee_id": None,
                 "category_id": "food", "master_category": "Everyday"},
            ]
            assert await query(
                "transactions", account="Checking", start="2026-12-01", end="2026-12-31", group_by="category"
            ) == [
                {"group": "Food", "count": 2, "amount": "-9.25", "account_id": None, "payee_id": None,
                 "category_id": "food", "master_category": "Everyday"},
                {"group": "Books", "count": 1, "amount": "-5.1", "account_id": None, "payee_id": None,
                 "category_id": "books", "master_category": "Everyday"},
            ]
            assert await query(
                "list_transactions", account="Checking", category="Food", payee="Shop",
                start="2026-12-01", end="2026-12-01",
            ) == [
                {
                    "date": "2026-12-01", "account": "Checking", "payee": "Shop", "is_cleared": True,
                    "account_id": "a", "payee_id": "p", "frequency": None, "target_account_id": None,
                    "amount": "-7.25", "transaction_amount": "-12.35",
                    "allocations": [
                        {"category": "Food", "category_id": "food", "amount": "-7.25", "target_account_id": None},
                    ],
                },
            ]
            split = (await query("list_transactions", payee_id="p", category="books"))[0]
            assert split["target_account_id"] is None
            assert split["allocations"][0]["target_account_id"] == "b"
            assert (await query("transactions", account_id="b"))[0]["amount"] == "-94.9"
            assert (await query("transactions", payee_id="p"))[0]["count"] == 1
            accounts = await query("transactions", group_by="account")
            assert [row["account_id"] for row in accounts] == ["a", "b"]
            payees = await query("transactions", group_by="payee")
            assert [row["payee_id"] for row in payees] == [None, "p"]
            filters = {"group_by": "payee", "order": "amount_desc", "limit": 1}
            page = await session.call_tool("transactions", filters)
            assert not page.isError
            assert page.structuredContent == {"result": payees[1:], "next_offset": 1}
            assert json.loads(page.content[0].text) == page.structuredContent
            page = await session.call_tool("transactions", {**filters, "offset": 1})
            assert page.structuredContent == {"result": payees[:1], "next_offset": None}
            assert await query("transactions", limit=1) == await query("transactions")
            for args in [{"offset": 1}, {"limit": 201}, {"offset": -1}, {"order": "invalid"}]:
                assert (await session.call_tool("transactions", args)).isError
            assert await query("list_transactions", account_id="a", payee_id="p") == await query(
                "list_transactions", account="Checking", payee="Shop"
            )
            assert (await query("account_balances", account_id="b"))[0]["working"] == "-94.9"
            for name, filters in [
                ("transactions", {"account": "Checking", "account_id": "b"}),
                ("list_transactions", {"payee": "Shop", "payee_id": "p"}),
                ("account_balances", {"account_id": "missing"}),
                ("transactions", {"payee_id": "missing"}),
            ]:
                assert (await session.call_tool(name, filters)).isError
            oldest = await query("list_transactions", limit=1, order="oldest")
            assert len(oldest) == 1 and oldest[0]["date"] == "2026-11-30"
            first = await session.call_tool("list_transactions", {"account_id": "a", "limit": 2})
            assert not first.isError
            assert first.structuredContent["next_offset"] == 2
            last = await session.call_tool("list_transactions", {"account_id": "a", "limit": 2, "offset": 2})
            assert not last.isError
            assert last.structuredContent["next_offset"] is None
            assert first.structuredContent["result"] + last.structuredContent["result"] == await query(
                "list_transactions", account_id="a"
            )
            assert (await session.call_tool("list_transactions", {"limit": 201})).isError
            assert (await session.call_tool("list_transactions", {"offset": -1})).isError
            for scope, amount in [("all", "-109.25"), ("on_budget", "-9.25"), ("off_budget", "-100")]:
                rows = await query("transactions", category="Food", start="2026-12-01", account_scope=scope)
                assert rows[0]["amount"] == amount
            assert await query("account_balances", through="2026-12-01") == [
                {"account": "Checking", "account_id": "a", "on_budget": None, "cleared": "-22.35", "working": "-22.35"},
                {"account": "Tracking", "account_id": "b", "on_budget": False, "cleared": "-94.9", "working": "-94.9"},
            ]
            reconciled = await query("account_balances", through="2026-12-01", reject_later_cleared=True)
            assert reconciled == await query("account_balances", through="2026-12-01")
            cutoff = {"through": "2026-11-30", "reject_later_cleared": True}
            error = await session.call_tool("account_balances", {**cutoff, "account_id": "a"})
            assert error.isError and "future-dated cleared transaction" in error.content[0].text
            assert (await session.call_tool("account_balances", cutoff)).isError
            assert (await query("account_balances", through="2026-11-30", account_id="a"))[0]["cleared"] == "-10"
            assert (await session.call_tool("account_balances", {"reject_later_cleared": True})).isError
            assert await query("account_balances", account="Checking") == [
                {"account": "Checking", "account_id": "a", "on_budget": None, "cleared": "-22.35", "working": "-24.35"},
            ]
            buffer = await session.call_tool("liquidity_buffer", {"through": "2026-12-01", "months": 1})
            assert not buffer.isError, buffer.content
            assert buffer.structuredContent == {
                "through": "2026-12-01", "account_ids": ["a"], "balance": "-22.35",
                "expense_start": "2026-11-01", "expense_end": "2026-11-30",
                "average_monthly_expenses": "10", "months_covered": "-2.235",
            }
            assert await query("budget_surplus_trend", start="2026-12-01", end="2026-12-02") == [
                {"start": "2026-12-01", "through": "2026-12-02", "income": "0", "expenses": "9.25",
                 "net_transfers_out": "5.1", "surplus": "-14.35", "surplus_rate": None},
            ]
            assert await query("budget_surplus_trend", average=True) == [
                {"start": "2026-11-01", "through": "2026-12-31", "income": "0", "expenses": "9.625",
                 "net_transfers_out": "2.55", "surplus": "-12.175", "surplus_rate": None},
            ]
            breakdown, = await query("net_worth_breakdown", aggregate=True)
            assert breakdown["change"] == "-119.25"
            assert breakdown["income"] == "0"
            assert breakdown["expenses"] == "19.25"
            assert breakdown["starting_balances"] == []
            assert breakdown["off_budget"][0]["effect"] == "-100"
            history = await query("net_worth")
            assert [row["through"] for row in history] == ["2026-11-30", "2026-12-31"]
            assert await query("net_worth", start="2026-12-01") == history[1:]
            assert await query("net_worth", end="2026-11-30") == history[:1]
            assert await query("net_worth", start="2026-11-30", end="2026-12-01") == [
                {"through": "2026-11-30", "assets": "0", "liabilities": "10", "net_worth": "-10"},
                {"through": "2026-12-01", "assets": "0", "liabilities": "117.25", "net_worth": "-117.25"},
            ]
            assert await query("monthly_budget", month="2026-12") == [
                {
                    "category": "Food", "category_id": "food", "master_category": "Everyday",
                    "budgeted": "20", "activity": "-9.25", "available": "40.75",
                },
                {
                    "category": "Books", "category_id": "books", "master_category": "Everyday",
                    "budgeted": "10", "activity": "-5.1", "available": "-0.1",
                },
            ]
            assert (await query("monthly_budget", month="2027-01"))[1]["available"] == "0"
            assert (await session.call_tool("monthly_budget", {"month": "2026-13"})).isError
            assert (await session.call_tool("transactions", {"start": "2026-12-02", "end": "2026-12-01"})).isError

            data["masterCategories"][0]["subCategories"][0]["name"] = "Transfer"
            snapshot.write_text(json.dumps(data))
            try:
                categories = await query("list_categories")
                ids = [row["category_id"] for row in categories if row["category"] == "Transfer"]
                assert ids == ["food", "ynab4:transfer"]
                assert (await session.call_tool("transactions", {"category": "Transfer"})).isError
                assert (await query("transactions", category=ids[0]))[0]["count"] == 3
                assert (await query("transactions", category=ids[1]))[0]["count"] == 1
                scheduled = await query("list_scheduled_transactions", category=ids[1])
                assert len(scheduled) == 1 and scheduled[0]["allocations"][0]["category_id"] == ids[1]
            finally:
                snapshot.write_bytes(before[snapshot])

    asyncio.run(asyncio.wait_for(check(), timeout=20))
    assert {p: p.read_bytes() for p in query_budget.rglob("*") if p.is_file()} == before
