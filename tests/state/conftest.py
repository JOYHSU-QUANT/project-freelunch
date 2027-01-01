"""Reading what a run recorded."""

from pathlib import Path

from freelunch.state import Record, open_run_log
from tests.conftest import ControlledClock


def records_of(ledger: Path) -> list[Record]:
    """Every record of every run on a ledger, read as a later run would."""
    with open_run_log(ledger, ControlledClock()) as log:
        return log.records()
