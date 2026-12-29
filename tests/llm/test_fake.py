"""The fake model gives the outcomes a test or demo asks for."""

from decimal import Decimal

import pytest

from freelunch.llm import FakeModel, ModelRequest, ModelTimeoutError, Reply

REQUEST = ModelRequest(("fake/small", "fake/large"), "two words", 3, 120)


def test_an_ordinary_reply_comes_from_the_first_model_and_costs_its_tokens() -> None:
    assert FakeModel().send(REQUEST) == Reply(
        text="This is a",
        model="fake/small",
        input_tokens=2,
        output_tokens=3,
        cost_usd=Decimal("0.000017"),
    )


def test_given_outcomes_come_in_order_before_ordinary_replies() -> None:
    given = Reply("given", "fake/large", 1, 1, None)
    model = FakeModel([ModelTimeoutError("too slow"), given])
    with pytest.raises(ModelTimeoutError, match="too slow"):
        model.send(REQUEST)
    assert model.send(REQUEST) is given
    assert model.send(REQUEST).text == "This is a"
    assert model.requests == [REQUEST] * 3


def test_it_is_not_a_real_provider() -> None:
    assert not FakeModel().real_provider
