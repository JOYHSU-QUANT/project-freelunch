"""The command line, and the text and amounts a human types on it."""

import argparse
import re
from decimal import Decimal

AMOUNT = re.compile(r"[0-9]+(\.[0-9]{1,6})?")
MAX_USD = 1_000_000
MICRO_USD = 1_000_000  # In one US dollar.


def micro_usd(text: str) -> int:
    if not AMOUNT.fullmatch(text):
        raise argparse.ArgumentTypeError(
            f"{text!r} is not an amount in USD: use digits with at most 6 decimals, e.g. 12.34"
        )
    amount = Decimal(text)
    if amount > MAX_USD:
        raise argparse.ArgumentTypeError(f"{text} is above the maximum of {MAX_USD}")
    return int(amount * MICRO_USD)


def usd(micro_usd: int) -> str:
    return f"{Decimal(micro_usd) / MICRO_USD:.6f}"


def reason(text: str) -> str:
    if not text.strip():
        raise argparse.ArgumentTypeError("a reason cannot be blank")
    # On Linux, an argument can hold bytes that are not text. SQLite could not store them, and
    # a stop must not fail for that.
    return text.encode("utf-8", "backslashreplace").decode("utf-8")


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(
        prog="python -m freelunch.admin",
        description="Run it from the repo root. Without its options, a command only shows what it"
        " would use. The exit status is 0 only if the command wrote what it was asked to.",
        allow_abbrev=False,
    )
    commands = top.add_subparsers(dest="command", required=True)

    def add(name: str, text: str) -> argparse.ArgumentParser:
        command = commands.add_parser(name, help=text, description=text, allow_abbrev=False)
        command.add_argument("ledger", help="ledger name, e.g. main for data/main.db")
        return command

    add("create", "Create a ledger, which starts stopped and blocked.").add_argument(
        "--mark", choices=["test"], help="what the ledger is for, which can never change"
    )
    spending = add(
        "opening-spend",
        "Record this month's spending that the ledger lacks. A test ledger has no provider, so"
        " its totals are normally 0.",
    )
    spending.add_argument(
        "--month-total-usd", type=micro_usd, help="the provider's total for this UTC month"
    )
    spending.add_argument(
        "--day-total-usd", type=micro_usd, help="the provider's total for this UTC day"
    )
    for name, text in {
        "stop": "Prevent new runs and model calls, at once and without a confirmation.",
        "resume": "End the stop.",
        "block": "Prevent model calls until a human lifts the block.",
        "lift": "End the block.",
    }.items():
        add(name, text).add_argument("--reason", type=reason, help="why, for the record")
    return top
