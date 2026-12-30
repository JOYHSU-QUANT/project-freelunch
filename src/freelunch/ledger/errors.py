"""Every way a ledger operation can fail. None of them ever means zero spending."""


class LedgerError(Exception):
    """Any ledger failure."""


class InvalidLedgerNameError(LedgerError):
    """The name or file name breaks the naming rules."""


class LedgerExistsError(LedgerError):
    """Creating the ledger would overwrite a file."""


class UnreadableLedgerError(LedgerError):
    """The file cannot be trusted, so nothing in it counts and no call may run."""


class MissingLedgerError(UnreadableLedgerError):
    """There is no file at the ledger's path."""


class InterruptedWriteError(UnreadableLedgerError):
    """A write was cut off, and opening the ledger for writing undoes it."""


class MarkMismatchError(LedgerError):
    """A fake model needs a test ledger, and a real provider needs a live one."""


class LedgerBusyError(LedgerError):
    """Another connection held the ledger for longer than the wait allows."""


class RejectedEntryError(LedgerError):
    """The entry breaks a ledger rule. Nothing in its transaction was written."""


class LedgerWriteError(LedgerError):
    """The write failed for another reason, such as a full disk. Nothing was written."""


class ClockBehindError(RejectedEntryError):
    """The clock gives an earlier time than the latest entry, so nothing can be written yet."""
