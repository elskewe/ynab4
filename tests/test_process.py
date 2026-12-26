"""Test the YNAB process safety check independently of the real application."""

import subprocess
from unittest.mock import Mock

import pytest

from ynab4 import Budget, snapshot


@pytest.mark.parametrize(("output", "error"), [
    ('"YNAB 4.exe","123","Console","1","1,000 K"\n', ValueError),
    ('"ynab 4.EXE","123","Console","1","1,000 K"\n', ValueError),
    ("", None),
    (subprocess.CalledProcessError(1, "tasklist"), subprocess.CalledProcessError),
], ids=["running", "running-case-insensitive", "closed", "process-check-failed"])
def test_snapshot_checks_ynab_process(budget, monkeypatch, output, error):
    monkeypatch.setattr(snapshot.sys, "platform", "win32")
    tasklist = Mock()
    if isinstance(output, Exception):
        tasklist.side_effect = output
    else:
        tasklist.return_value.stdout = output
    monkeypatch.setattr(snapshot.subprocess, "run", tasklist)

    if error is None:
        assert len(Budget.open(budget, require_closed=True).accounts) == 1
    else:
        with pytest.raises(error) as exc_info:
            Budget.open(budget, require_closed=True)
        if error is ValueError:
            assert str(exc_info.value) == "Close YNAB 4 before reading the budget."
    tasklist.assert_called_once_with(
        ["tasklist", "/FI", "IMAGENAME eq YNAB 4.exe", "/FO", "CSV", "/NH"],
        check=True, capture_output=True, text=True,
    )


def test_default_read_skips_process_check(budget, monkeypatch):
    check = Mock()
    monkeypatch.setattr(snapshot, "ensure_ynab_closed", check)
    Budget.open(budget)
    check.assert_not_called()


def test_non_windows_read_skips_tasklist(budget, monkeypatch):
    monkeypatch.setattr(snapshot.sys, "platform", "linux")
    tasklist = Mock()
    monkeypatch.setattr(snapshot.subprocess, "run", tasklist)
    Budget.open(budget, require_closed=True)
    tasklist.assert_not_called()
