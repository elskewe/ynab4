"""Command-line entry point for the YNAB 4 MCP server."""

import argparse
import os
from pathlib import Path

from ynab4.mcp import create_server


def main() -> None:
    parser = argparse.ArgumentParser(description="Serve a local YNAB 4 budget over MCP stdio.")
    parser.add_argument("budget", nargs="?", type=Path, help="directory containing Budget.ymeta (or YNAB4_BUDGET)")
    args = parser.parse_args()
    path = args.budget or os.environ.get("YNAB4_BUDGET")
    if not path:
        parser.error("Provide a budget directory or set YNAB4_BUDGET.")
    if not (Path(path) / "Budget.ymeta").is_file():
        parser.error("The budget directory must contain Budget.ymeta.")
    try:
        server = create_server(path)
    except ModuleNotFoundError as exc:
        if exc.name != "mcp":
            raise
        parser.error("Install ynab4[mcp] to run the MCP server.")
    server.run(transport="stdio")
