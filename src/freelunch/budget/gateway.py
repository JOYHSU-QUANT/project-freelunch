"""The only way to call a model: check the limits, reserve, send once, and settle."""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Literal

from freelunch.budget import limits
from freelunch.budget.prices import (
    APPROVED,
    CHEAPEST_CALL_MICRO_USD,
    reported_cost,
    worst_case,
)
from freelunch.clock import UtcClock
from freelunch.ledger import (
    BUSY_SECONDS,
    ClockBehindError,
    Kind,
    Ledger,
    LedgerBusyError,
    LedgerError,
    LedgerWriteError,
    MarkMismatchError,
    OpenCall,
    RejectedEntryError,
    UnrecordedCost,
    Writer,
    has_unrecorded_costs,
    open_ledger_for_model,
    save_unrecorded_cost,
)
from freelunch.llm import ModelClient, ModelRequest, NotSentError, Reply


class Reason(StrEnum):
    """Why a call was rejected. docs/architecture.md defines each one."""

    STEP_LIMIT = "step_limit"
    TIME_LIMIT = "time_limit"
    INVALID_REQUEST = "invalid_request"
    UNAPPROVED_MODEL = "unapproved_model"
    UNREADABLE_LEDGER = "unreadable_ledger"
    MARK_MISMATCH = "mark_mismatch"
    LEDGER_BUSY = "ledger_busy"
    CLOCK_BEHIND = "clock_behind"
    LEDGER_WRITE_FAILED = "ledger_write_failed"
    UNRECORDED_COST = "unrecorded_cost"
    STOPPED = "stopped"
    BLOCKED = "blocked"
    CALL_LIMIT = "call_limit"
    MONTH_LIMIT = "month_limit"
    DAY_LIMIT = "day_limit"


@dataclass(frozen=True)
class CallRequest:
    """A call the agent asks for. Any of the models may answer it."""

    models: tuple[str, ...]
    prompt: str
    max_output_tokens: int


@dataclass(frozen=True)
class Rejected:
    """Nothing was sent or charged."""

    reason: Reason
    detail: str


@dataclass(frozen=True)
class Allowance:
    """What is left of the month's and the day's limits, always enough for the cheapest call."""

    month_micro_usd: int
    day_micro_usd: int


@dataclass(frozen=True)
class Answered:
    """The model answered. `note` says why the cost is not the reported one, if it is not."""

    call_id: str
    cost_micro_usd: int
    note: str | None
    text: str
    model: str
    input_tokens: int
    output_tokens: int


@dataclass(frozen=True)
class Failed:
    """The model gave no answer. `note` is as for an answered call."""

    call_id: str
    cost_micro_usd: int
    note: str | None
    detail: str


@dataclass(frozen=True)
class SettlementFailed:
    """The cost of `call` is saved beside the ledger, and every further call is rejected."""

    call: Answered | Failed
    detail: str


type Outcome = Answered | Failed | Rejected | SettlementFailed

# What the caller checks before every reason that needs the ledger, such as its own time limit.
type Refusal = Callable[[], Rejected | None]


class UnsavedCostError(SystemExit):
    """A cost could be neither settled nor saved, so the process must end and show it."""


# The first match counts, so a more specific error comes before its parent.
_REASONS: tuple[tuple[type[LedgerError], Reason], ...] = (
    (MarkMismatchError, Reason.MARK_MISMATCH),
    (LedgerBusyError, Reason.LEDGER_BUSY),
    (ClockBehindError, Reason.CLOCK_BEHIND),
    (RejectedEntryError, Reason.LEDGER_WRITE_FAILED),
    (LedgerWriteError, Reason.LEDGER_WRITE_FAILED),
    (LedgerError, Reason.UNREADABLE_LEDGER),
)

_CONTROLS: tuple[tuple[Literal[Kind.STOP, Kind.BLOCK], Reason], ...] = (
    (Kind.STOP, Reason.STOPPED),
    (Kind.BLOCK, Reason.BLOCKED),
)


INTERRUPTED = "the run ended before this call was settled"  # The reason recovery stores.


def _ledger_rejection(error: LedgerError) -> Rejected:
    reason = next(reason for kind, reason in _REASONS if isinstance(error, kind))
    return Rejected(reason, str(error))


class Gateway:
    """Makes model calls within the limits, paid from one ledger.

    It opens and checks the ledger again for every call, so it never relies on an old reading.
    """

    def __init__(
        self,
        ledger: Path,
        clock: UtcClock,
        model: ModelClient,
        *,
        busy_seconds: float = BUSY_SECONDS,
        save: Callable[[Path, UnrecordedCost], None] = save_unrecorded_cost,
    ) -> None:
        self._path = ledger
        self._clock = clock
        self._model = model
        self._busy_seconds = busy_seconds
        self._save_cost = save
        self._settlement_failed = False

    def recover(self) -> list[OpenCall] | Rejected:
        """Settle the calls that an interrupted run left open, at their reservations.

        Returns them, because what became of them is unknown. Only the start of a run may do
        this, while it holds the run lock, so that none of them can still be in flight.
        """
        try:
            with self._open() as ledger, ledger.write() as writer:
                writer.check_ready()
                rejected = self._closed(ledger)
                if rejected:
                    return rejected
                calls = ledger.open_calls()
                for call in calls:
                    writer.settle(call.call_id, call.reserved_micro_usd, reason=INTERRUPTED)
        except LedgerError as error:
            return _ledger_rejection(error)
        return calls

    def allowance(self, refusal: Refusal = lambda: None) -> Allowance | Rejected:
        """What calls may still cost, or why even the cheapest one may not be made now."""
        rejected = refusal()
        if rejected:
            return rejected
        try:
            with self._open() as ledger, ledger.write() as writer:
                rejected = self._rejection(ledger, writer, CHEAPEST_CALL_MICRO_USD, refusal)
                if rejected:
                    return rejected
                spent = ledger.counted_for_limits(writer.now[:10])
        except LedgerError as error:
            return _ledger_rejection(error)
        return Allowance(
            limits.MONTH_MICRO_USD - spent.month_micro_usd,
            limits.DAY_MICRO_USD - spent.day_micro_usd,
        )

    def call(self, request: CallRequest, refusal: Refusal = lambda: None) -> Outcome:
        """Make one call. Asking again after a failure is a new call with its own cost."""
        checked = refusal() or _checked(request)
        if isinstance(checked, Rejected):
            return checked
        reserved = worst_case(checked.models, checked.prompt, checked.max_output_tokens)
        call_id = str(uuid.uuid4())
        try:
            ledger = self._open()
        except LedgerError as error:
            return _ledger_rejection(error)
        with ledger:
            try:
                with ledger.write() as writer:
                    rejected = self._rejection(ledger, writer, reserved, refusal)
                    if rejected is None:
                        writer.reserve(call_id, reserved)
            except LedgerError as error:
                return _ledger_rejection(error)
            if rejected:
                return rejected
            result = self._send(checked)
            [cost, note] = _cost(result, reserved)
            failure = self._settle(ledger, UnrecordedCost(call_id, cost, writer.now, note))
        # Only now, so nothing odd in the answer or error can prevent the settlement.
        call = _outcome(call_id, result, cost, note)
        return SettlementFailed(call, failure) if failure else call

    def _open(self) -> Ledger:
        return open_ledger_for_model(
            self._path,
            self._clock,
            real_provider=self._model.real_provider,
            busy_seconds=self._busy_seconds,
        )

    def _closed(self, ledger: Ledger) -> Rejected | None:
        """Why no call may be made now, whatever it costs."""
        if self._settlement_failed or has_unrecorded_costs(self._path):
            return Rejected(Reason.UNRECORDED_COST, "an earlier call's cost is not in the ledger")
        for control, reason in _CONTROLS:
            active = ledger.active(control)
            if active:
                return Rejected(reason, f"since {active[0].written_at}: {active[0].reason}")
        return None

    def _rejection(
        self, ledger: Ledger, writer: Writer, reserved: int, refusal: Refusal
    ) -> Rejected | None:
        """Why this call may not be made now, once the ledger is locked.

        Only a call above its own limit lets a run continue with a cheaper one, so whatever would
        reject every call is checked before that limit.
        """
        late = refusal()  # Again, because waiting for the lock takes time.
        if late:
            return late
        writer.check_ready()
        closed = self._closed(ledger)
        if closed:
            return closed
        spent = ledger.counted_for_limits(writer.now[:10])
        too_large = reserved > limits.CALL_MICRO_USD
        needed = CHEAPEST_CALL_MICRO_USD if too_large else reserved
        for reason, used, limit in (
            (Reason.MONTH_LIMIT, spent.month_micro_usd, limits.MONTH_MICRO_USD),
            (Reason.DAY_LIMIT, spent.day_micro_usd, limits.DAY_MICRO_USD),
        ):
            if used + needed > limit:
                return Rejected(
                    reason, f"{used} of {limit} micro-USD is used, and a call needs {needed}"
                )
        if too_large:
            return Rejected(
                Reason.CALL_LIMIT,
                f"the call could cost {reserved} micro-USD, above {limits.CALL_MICRO_USD}",
            )
        return None

    def _send(self, request: ModelRequest) -> Reply | Exception:
        try:
            reply = self._model.send(request)
            if not isinstance(reply, Reply):
                raise TypeError(f"the client returned {type(reply).__name__}, not a reply")
            return reply
        except Exception as error:  # noqa: BLE001 - whatever failed, the call may cost money
            return error

    def _settle(self, ledger: Ledger, cost: UnrecordedCost) -> str | None:
        """Write the settlement, or save its cost and return why it could not be written."""
        try:
            with ledger.write() as writer:
                writer.settle(cost.call_id, cost.micro_usd, reason=cost.reason)
        except BaseException as error:  # An interrupt must not lose the cost either.
            self._settlement_failed = True
            self._save(cost, error)
            if not isinstance(error, Exception):
                raise
            return _described(error)
        return None

    def _save(self, cost: UnrecordedCost, settlement_error: BaseException) -> None:
        [dollars, rest] = divmod(cost.micro_usd, 1_000_000)
        try:
            self._save_cost(self._path, cost)
        except BaseException as error:  # Even an interrupt must not hide the cost.
            raise UnsavedCostError(
                f"call {cost.call_id}, reserved at {cost.reserved_at}, cost"
                f" {dollars}.{rest:06} USD, which could not be settled"
                f" ({_described(settlement_error)}) or saved ({_described(error)});"
                " settle it with freelunch.admin settle before the next run"
            ) from error


def _checked(request: CallRequest) -> ModelRequest | Rejected:
    """What to send, or why it may not be.

    It takes each value once and only as a plain type, so what is checked, priced, and sent cannot
    differ.
    """
    [models, prompt, tokens] = request.models, request.prompt, request.max_output_tokens
    if type(tokens) is not int or tokens < 1:
        return Rejected(
            Reason.INVALID_REQUEST, "the maximum output tokens must be a whole number above zero"
        )
    if type(models) is not tuple or not models or any(type(model) is not str for model in models):
        return Rejected(Reason.INVALID_REQUEST, "the models must be a tuple of at least one name")
    if type(prompt) is not str or _is_broken(prompt):
        return Rejected(Reason.INVALID_REQUEST, "the prompt is not valid text")
    unapproved = [model for model in models if model not in APPROVED]
    if unapproved:
        return Rejected(Reason.UNAPPROVED_MODEL, f"not approved: {', '.join(unapproved)}")
    return ModelRequest(models, prompt, tokens, limits.CALL_TIMEOUT_SECONDS)


def _is_broken(text: str) -> bool:
    try:
        text.encode()
    except UnicodeEncodeError:
        return True
    return False


def _outcome(
    call_id: str, result: Reply | Exception, cost: int, note: str | None
) -> Answered | Failed:
    if isinstance(result, Exception):
        return Failed(call_id, cost, note, _described(result))
    return Answered(
        call_id,
        cost,
        note,
        result.text,
        result.model,
        result.input_tokens,
        result.output_tokens,
    )


def _described(error: BaseException) -> str:
    """The error with its type, because some errors have no message or fail to give it."""
    try:
        return f"{type(error).__name__}: {error}"
    except Exception:  # noqa: BLE001 - this must never replace the error or hide a cost
        return type(error).__name__


def _cost(result: Reply | Exception, reserved: int) -> tuple[int, str | None]:
    """What to settle a sent request at, and why if that is not the reported cost."""
    if isinstance(result, NotSentError):
        return 0, "the request was never sent"
    failure = "" if isinstance(result, Reply) else f" after {type(result).__name__}"
    try:
        reported = getattr(result, "cost_usd", None)  # Most errors have none.
        cost = reported_cost(reported)
        if cost is not None:
            return cost, None
        shown = f"{reported!r:.100}"
    except Exception:  # noqa: BLE001 - e.g. an integer too long to write out
        shown = "a value that cannot be shown"
    return reserved, f"no usable cost{failure}: {shown}"
