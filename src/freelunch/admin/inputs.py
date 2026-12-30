"""The command line, and the text and amounts a human types on it."""

import argparse
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

AMOUNT = re.compile(r"[0-9]+(\.[0-9]{1,6})?")
MONTH = re.compile(r"[0-9]{4}-(0[1-9]|1[0-2])")
NUMBER = re.compile(r"[1-9][0-9]{0,17}")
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


def month(text: str) -> str:
    if not MONTH.fullmatch(text):
        raise argparse.ArgumentTypeError(f"{text!r} is not a UTC month, e.g. 2026-12")
    return text


def months_through(first: str, last: str) -> list[str]:
    """Every month from the first through the last, which is none if the last is earlier."""
    [start, end] = [int(text[:4]) * 12 + int(text[5:]) - 1 for text in (first, last)]
    return [f"{number // 12:04}-{number % 12 + 1:02}" for number in range(start, end + 1)]


def number(text: str) -> int:
    """The number of an entry or a line."""
    if not NUMBER.fullmatch(text):
        raise argparse.ArgumentTypeError(f"{text!r} is not a number from 1, e.g. 12")
    return int(text)


def written_text(text: str) -> str:
    """A reason or another text to keep in the ledger."""
    if not text.strip():
        raise argparse.ArgumentTypeError("it cannot be blank")
    # On Linux, an argument can hold bytes that are not text. SQLite could not store them, and
    # a stop must not fail for that.
    return text.encode("utf-8", "backslashreplace").decode("utf-8")


@dataclass(frozen=True)
class ArchivedLine:
    """What a human knows about a damaged line of an archived unrecorded-cost file."""

    file: str
    number: int
    day: str
    micro_usd: int


def archived_line(text: str) -> ArchivedLine:
    parts = text.split(":")
    if len(parts) != 4:
        raise argparse.ArgumentTypeError(f"{text!r} is not FILE:LINE:YYYY-MM-DD:USD")
    [file, line, day, amount] = parts
    try:
        valid = date.fromisoformat(day).isoformat() == day
    except ValueError:
        valid = False
    if not valid:
        raise argparse.ArgumentTypeError(f"{day!r} is not a UTC day, e.g. 2026-12-24")
    return ArchivedLine(file, number(line), day, micro_usd(amount))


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
    add("backup", "Save a copy of the ledger beside it, even during a run. It has no options.")
    replace = add("replace", "Archive the ledger and install a new, empty one.")
    restore = add("restore", "Archive the ledger and install a copy of a backup or archived one.")
    restore.add_argument(
        "--source", help="the file name of the copy in the data folder, listed without this option"
    )
    for command in (replace, restore):
        command.add_argument("--reason", type=written_text, help="why, for the record")
        command.add_argument(
            "--mark", choices=["test"], help="the old ledger's mark, if it cannot be read"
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
    spending.add_argument(
        "--archived-line",
        action="append",
        default=[],
        type=archived_line,
        metavar="FILE:LINE:YYYY-MM-DD:USD",
        help="the UTC day and cost of the call in a damaged archived line; repeat it for each",
    )
    for name, text in {
        "stop": "Prevent new runs and model calls, at once and without a confirmation.",
        "resume": "End the stop.",
        "block": "Prevent model calls until a human lifts the block.",
        "lift": "End the block.",
    }.items():
        add(name, text).add_argument("--reason", type=written_text, help="why, for the record")

    def add_money(name: str, text: str, amount: str) -> argparse.ArgumentParser:
        command = add(name, text)
        command.add_argument("--amount-usd", type=micro_usd, help=amount)
        command.add_argument(
            "--reason", type=written_text, help="what it is, without personal data"
        )
        command.add_argument(
            "--conversion",
            type=written_text,
            help="for another currency: the amount, the payment date's rate, and its source",
        )
        return command

    def add_months(command: argparse.ArgumentParser, first: str, last: str) -> None:
        command.add_argument("--month", type=month, help=first)
        command.add_argument("--through", type=month, help=last)

    def add_original(command: argparse.ArgumentParser) -> None:
        command.add_argument(
            "--original", type=number, help="the number of the entry, listed without this option"
        )

    add_months(
        add_money(
            "other-cost",
            "Record a cost other than a model call, whoever paid it.",
            "the whole amount, with any conversion rounded up",
        ),
        "the UTC month it was paid, or the first month it covers",
        "the last month it covers, to spread it evenly",
    )
    add_money(
        "income",
        "Record money received. Leave out money from the owner, friends, or family, and pending"
        " payments.",
        "the amount before fees, with any conversion rounded down",
    ).add_argument("--month", type=month, help="the UTC month it was received")
    refund = add_money(
        "refund",
        "Record money returned for a cost or income, in the months of the original.",
        "the amount returned, with a conversion rounded down for a cost and up for income",
    )
    add_original(refund)
    add_months(
        refund,
        "the first month it is for, needed if the original counts in several",
        "the last month it is for, if there are several",
    )
    add_money(
        "credit-purchase",
        "Record a purchase of provider credit, which is not a cost.",
        "the credit bought, without the fee",
    )
    add_original(
        add_money(
            "correct",
            "Correct the amount of a settlement, other cost, income, or refund.",
            "the correct whole amount, not the difference, with any conversion rounded as for the"
            " original",
        )
    )
    add(
        "repair",
        "Settle the calls in the unrecorded-cost file, then remove the file. It has no options.",
    )
    settle = add(
        "settle",
        "Settle an open call, or correct a settled one, at a cost that you state.",
    )
    settle.add_argument("--call", help="the call ID, listed without this option if it is open")
    settle.add_argument("--amount-usd", type=micro_usd, help="the correct whole cost of the call")
    settle.add_argument(
        "--reason", type=written_text, help="how you know the cost, without personal data"
    )
    settle.add_argument(
        "--line", type=number, help="the line of the unrecorded-cost file this handles, if any"
    )
    settle.set_defaults(conversion=None)
    return top
