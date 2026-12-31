"""Natural relative demand changes use the same limits and evidence as percentages."""

import pytest

from app.specialists.interpretation import parse_demand
from app.specialists.supervisor_contracts import Question
from tests.platform.test_inventory_specialist import candidate as candidate
from tests.platform.test_supervisor import ctx, run
from tests.platform.test_supervisor import setup as setup
from tests.platform.test_supervisor_portfolio import memory as memory

PROMOTION = "If demand jumped by a quarter for a promotion, what would that do to our stock cover?"
ITEM = {"client_id": "client-1", "sku_id": "sku-001", "location_id": "location-2"}


@pytest.mark.parametrize(
    "message,change",
    [
        (PROMOTION, 0.25),
        ("What if demand dropped by one quarter?", -0.25),
        ("What if demand went up by half?", 0.5),
        ("How long will stock last if demand fell by a half?", -0.5),
        ("If demand rose by three-quarters, will we run out?", 0.75),
    ],
)
def test_fraction_drives_the_selected_items_stock_cover(setup, message, change):
    supervisor, _ = setup
    response = run(supervisor, Question(message=message, **ITEM))
    assert response.status == "success" and response.plan == ["inventory"]
    assert response.selection == ITEM and response.routing == "local_rules"
    metrics = response.results["inventory"].metrics
    assert metrics["what_if_demand_change"].value == change
    units = metrics["forecast_14_days"].value * (1 + change)
    assert metrics["what_if_14_days"].value == pytest.approx(units)
    days = round(14 * metrics["on_hand"].value / units, 4)
    assert metrics["what_if_days_cover"].value == days
    assert f"Stock would cover {days} days" in response.answer
    assert response.sources["inventory/assumption"].record_ids == [f"request:{response.request_id}"]


def test_fraction_needs_an_unambiguous_scope(setup):
    supervisor, _ = setup
    for missing in ITEM:
        selected = {key: value for key, value in ITEM.items() if key != missing}
        answer = run(supervisor, Question(message=PROMOTION, **selected))
        assert answer.status == "clarification" and missing in answer.answer
        assert not answer.steps and not answer.results


def test_ambiguous_fractions_do_not_execute_or_replace_the_selection(memory):
    supervisor, _, _ = memory
    run(supervisor, Question(message="Projects for client-1"))
    prior = supervisor.conversation.read(ctx())
    for message in (
        "What if demand changes by a quarter?",
        "What if demand jumps for a quarter?",
        "What if demand falls to a quarter?",
        "What if demand rises by half a percent?",
        "What if demand rises by a quarter of our stock?",
        "What if demand rises by a quarter or by half?",
        "What if demand rises by a quarter or 20%?",
        "What if demand drops by three quarters?",
        "What if demand rises by a quarter for 30 days?",
        "What if demand rises by half at an unknown store?",
    ):
        answer = run(supervisor, Question(message=message, **ITEM))
        assert answer.status == "clarification" and not answer.steps, message
        assert supervisor.conversation.read(ctx()) == prior


def test_fraction_without_demand_does_not_create_a_scenario():
    message = "What if sales jump by a quarter?"
    assert parse_demand(message) == (None, message)
