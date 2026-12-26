"""Access accounts and payees in a consistent local YNAB 4 snapshot."""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Self

from ynab4._records import active_records, records
from ynab4.accounts import Account
from ynab4.snapshot import read_snapshot
from ynab4.transactions import Payee, Transaction


@dataclass(frozen=True)
class Budget:
    """The active accounts and payees from one saved budget."""

    accounts: tuple[Account, ...] = field(repr=False)
    payees: tuple[Payee, ...] = field(repr=False)

    def __repr__(self) -> str:
        """Summarize active records for the Python prompt and print()."""
        posted = sum(1 for account in self.accounts for _ in account.transactions())
        scheduled = sum(1 for account in self.accounts for _ in account.scheduled_transactions())
        return (
            f"Budget(accounts={len(self.accounts)}, payees={len(self.payees)}, "
            f"transactions={posted}, scheduled_transactions={scheduled})"
        )

    @classmethod
    def open(cls, path: str | Path, *, require_closed: bool = False) -> Self:
        """Read a .ynab4 directory, optionally checking for a running YNAB 4 process on Windows."""
        snapshot = read_snapshot(path, require_closed=require_closed)
        payees = tuple(Payee.from_record(record) for record in active_records(snapshot, "payees"))
        payees_by_id = {payee.id: payee for payee in payees}
        posted = Transaction._by_account(records(snapshot, "transactions"), payees_by_id)
        scheduled = Transaction._by_account(records(snapshot, "scheduledTransactions"), payees_by_id)
        accounts = tuple(
            Account.from_record(record, posted_by_account=posted, scheduled_by_account=scheduled)
            for record in active_records(snapshot, "accounts")
        )
        return cls(accounts=accounts, payees=payees)

    def account(self, name: str) -> Account:
        """Find the unique active account with this name."""
        matches = [account for account in self.accounts if account.name == name]
        if len(matches) != 1:
            raise ValueError(f"Expected exactly one active YNAB account named {name!r}.")
        return matches[0]

    def payee(self, name: str) -> Payee:
        """Find the unique active payee with this name."""
        matches = [payee for payee in self.payees if payee.name == name]
        if len(matches) != 1:
            raise ValueError(f"Expected exactly one active YNAB payee named {name!r}.")
        return matches[0]
