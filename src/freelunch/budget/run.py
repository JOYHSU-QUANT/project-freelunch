"""The steps and calls of one run, within its own limits. See docs/architecture.md."""

from freelunch.budget import limits
from freelunch.budget.gateway import Allowance, CallRequest, Gateway, Outcome, Reason, Rejected
from freelunch.clock import MonotonicClock


class Run:
    """All that the agent gets of `budget`. Each run needs a new one, which counts from zero."""

    def __init__(self, gateway: Gateway, clock: MonotonicClock) -> None:
        self._gateway = gateway
        self._clock = clock
        self._start = clock.seconds()
        self._steps = 0
        self._may_call = False

    def begin_step(self) -> Allowance | Rejected:
        """Begin the next step, which may make one call, or say why the run must end."""
        self._may_call = False
        if self._steps >= limits.STEPS_PER_RUN:
            return Rejected(Reason.STEP_LIMIT, f"the run has used its {self._steps} steps")
        allowance = self._gateway.allowance(self._step_is_late)
        if isinstance(allowance, Allowance):
            self._steps += 1
            self._may_call = True
        return allowance

    def call(self, request: CallRequest) -> Outcome:
        """Make the call of this step. A rejected one uses it up too."""
        if not self._may_call:
            return Rejected(Reason.STEP_LIMIT, "a call needs a step that has not made one yet")
        self._may_call = False
        return self._gateway.call(request, self._call_is_late)

    def _step_is_late(self) -> Rejected | None:
        if self._seconds_left() > 0:
            return None
        return Rejected(Reason.TIME_LIMIT, f"the run has used its {limits.RUN_SECONDS} seconds")

    def _call_is_late(self) -> Rejected | None:
        left = self._seconds_left()
        if left >= limits.CALL_TIMEOUT_SECONDS:
            return None
        return Rejected(
            Reason.TIME_LIMIT,
            f"a call can take {limits.CALL_TIMEOUT_SECONDS} seconds,"
            f" and {max(0, int(left))} are left",
        )

    def _seconds_left(self) -> float:
        return limits.RUN_SECONDS - (self._clock.seconds() - self._start)
