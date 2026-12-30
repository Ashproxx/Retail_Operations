"""Store and SKU scope must be resolved separately before a demand simulation."""

import pytest

from app.api.schemas import Role
from app.specialists.interpretation import across_stores, requires_store
from app.specialists.supervisor_contracts import Question
from tests.platform.test_inventory_specialist import candidate as candidate
from tests.platform.test_supervisor import ctx, run
from tests.platform.test_supervisor import setup as setup
from tests.platform.test_supervisor_portfolio import memory as memory

SINGLE = "Can this store cover a rise in demand of 12.5% for all SKUs?"
MULTIPLE = SINGLE.replace("this store", "all stores")


def check_projection(answer, locations, risk, count):
    assert answer.status == "success" and answer.plan == ["inventory"]
    result = answer.results["inventory"]
    assert result.metrics["what_if_demand_change"].value == 0.125
    assert result.metrics["eligible_skus"].value == result.metrics["evaluated_skus"].value == count
    assert result.metrics["at_risk_skus"].value == risk
    assert {row.fields["location_id"] for row in result.rows} == locations
    assert f"{risk} of {count} evaluated SKUs" in answer.answer


def test_all_skus_does_not_mean_all_stores(setup):
    supervisor, events = setup
    missing = run(supervisor, Question(message=SINGLE, client_id="client-1"))
    assert missing.status == "clarification" and "location" in missing.answer.lower()
    assert not missing.steps and not missing.results and not missing.sources
    assert len(events) == 1 and events[0].tools_called == ["supervisor.read"]
    selected = run(supervisor, Question(message=SINGLE, client_id="client-1", location_id="location-2"))
    check_projection(selected, {"location-2"}, 15, 32)
    assert "location-3" not in selected.model_dump_json()
    multiple = run(supervisor, Question(message=MULTIPLE, client_id="client-1"))
    check_projection(multiple, {"location-2", "location-3"}, 39, 64)


@pytest.mark.parametrize(
    "phrase", ["this location", "the selected store", "my store", "our current location"]
)
def test_single_store_phrasing_requires_a_selection(setup, phrase):
    supervisor, _ = setup
    message = SINGLE.replace("this store", phrase).replace("all SKUs", "every product")
    assert requires_store(message) and not across_stores(message)
    missing = run(supervisor, Question(message=message, client_id="client-1"))
    assert missing.status == "clarification" and not missing.steps
    selected = run(supervisor, Question(message=message, client_id="client-1", location_id="location-2"))
    check_projection(selected, {"location-2"}, 15, 32)


def test_plain_inventory_cannot_widen_a_single_location_request(setup):
    supervisor, _ = setup
    question = Question(message="Show inventory at this location.", client_id="client-1")
    missing = run(supervisor, question)
    assert missing.status == "clarification" and not missing.steps
    selected = run(supervisor, question.model_copy(update={"location_id": "location-2"}))
    assert selected.status == "success"
    assert selected.results["inventory"].metrics["included_locations"].value == 1
    assert not requires_store("Show inventory by location.")
    assert not requires_store("What if demand increases for all SKUs?")


def test_plain_inventory_follow_up_uses_only_an_unambiguous_prior_location(memory):
    supervisor, _, _ = memory
    named = run(supervisor, Question(message="Show inventory for client-1 at North multibrand store"))
    assert named.status == "success" and named.selection["location_id"] == "location-2"
    question = Question(message="Show inventory at this location.")
    selected = run(supervisor, question)
    assert selected.follow_up_used and selected.selection == named.selection
    assert selected.results["inventory"].metrics["included_locations"].value == 1
    multiple = run(supervisor, Question(message="Show inventory across all locations."))
    assert multiple.follow_up_used and multiple.selection == {"client_id": "client-1"}
    assert multiple.results["inventory"].metrics["included_locations"].value == 3
    missing = run(supervisor, question)
    assert missing.status == "clarification" and not missing.steps


@pytest.mark.parametrize("name", ["store 2", "location-2", "North multibrand store"])
def test_explicit_store_ids_and_authorized_names_select_one_store(setup, name):
    supervisor, _ = setup
    question = Question(message=SINGLE.replace("this store", name), client_id="client-1")
    check_projection(run(supervisor, question), {"location-2"}, 15, 32)


def test_scope_conflicts_and_unknown_stores_do_not_change_memory(memory):
    supervisor, _, _ = memory
    run(supervisor, Question(message="Inventory for client-1 at location-2"))
    prior = supervisor.conversation.read(ctx())
    for message in (
        MULTIPLE,
        SINGLE.replace("this store", "this location and all stores"),
        SINGLE.replace("this store", "an unknown store"),
        SINGLE.replace("this store", "store 3"),
        SINGLE.replace("this store", "store 9"),
    ):
        answer = run(supervisor, Question(message=message, client_id="client-1", location_id="location-2"))
        assert answer.status == "clarification" and not answer.steps and not answer.results
        assert supervisor.conversation.read(ctx()) == prior


def test_only_explicit_multi_store_follow_up_releases_the_previous_location(memory):
    supervisor, _, _ = memory
    run(supervisor, Question(message="Stock for client-1 sku-001 at location-2"))
    selected = run(supervisor, Question(message=SINGLE))
    assert selected.follow_up_used and selected.selection == {
        "client_id": "client-1",
        "location_id": "location-2",
    }
    check_projection(selected, {"location-2"}, 15, 32)
    multiple = run(supervisor, Question(message=MULTIPLE.replace("all stores", "every location")))
    assert multiple.follow_up_used and multiple.selection == {"client_id": "client-1"}
    check_projection(multiple, {"location-2", "location-3"}, 39, 64)
    ambiguous = run(supervisor, Question(message=SINGLE))
    assert ambiguous.status == "clarification" and not ambiguous.steps


def test_multi_store_requests_remain_limited_to_authorized_stores(setup):
    supervisor, _ = setup
    manager = ctx(Role.STORE_MANAGER)
    message = "Which SKUs will run short across all stores if demand rises by 12.5%?"
    assert across_stores(message) and not requires_store(message)
    allowed = run(supervisor, Question(message=message, client_id="client-1"), manager)
    check_projection(allowed, {"location-2"}, 15, 32)
    assert "location-3" not in allowed.model_dump_json()
    denied = run(
        supervisor, Question(message=SINGLE.replace("this store", "store 3"), client_id="client-1"), manager
    )
    assert denied.status == "denied" and not denied.results and not denied.sources


def test_store_portfolio_excludes_the_warehouse_and_never_reuses_it(memory):
    supervisor, _, _ = memory
    initial = run(supervisor, Question(message="Inventory for client-1 at location-1"))
    assert initial.status == "success"
    missing = run(supervisor, Question(message=SINGLE))
    assert missing.status == "clarification" and not missing.steps
    portfolio = run(supervisor, Question(message="Show inventory across all stores."))
    assert portfolio.status == "success"
    assert set(portfolio.sources["inventory/locations"].record_ids) == {"location-2", "location-3"}


def test_selector_only_item_and_store_switch(memory):
    supervisor, _, _ = memory
    run(supervisor, Question(message="Stock for client-1 sku-001 at location-2"))
    selected = run(supervisor, Question(message="What about sku-004 at store 3?"))
    assert selected.status == "success" and selected.follow_up_used
    assert selected.selection == {"client_id": "client-1", "sku_id": "sku-004", "location_id": "location-3"}


def test_individual_product_never_becomes_a_store_portfolio(memory):
    supervisor, _, _ = memory
    ask = Question(
        message="Show stock for this particular product", client_id="client-1", location_id="location-2"
    )
    missing = run(supervisor, ask)
    assert missing.status == "clarification" and "sku_id" in missing.answer and not missing.steps
    selected = run(supervisor, ask.model_copy(update={"sku_id": "sku-001"}))
    assert selected.status == "success" and "on_hand:" in selected.answer
