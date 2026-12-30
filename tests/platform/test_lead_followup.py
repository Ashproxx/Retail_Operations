"""Lead-time choices and missing selectors in the real supervisor conversation."""

import pytest

from app.api.schemas import Role
from app.specialists.interpretation import Topic
from app.specialists.supervisor_contracts import Question
from tests.platform.test_inventory_specialist import candidate as candidate
from tests.platform.test_supervisor import ctx, run
from tests.platform.test_supervisor import setup as setup
from tests.platform.test_supervisor_portfolio import memory as memory


@pytest.mark.parametrize(
    "reply",
    [
        "Project task completion lead time for project-1",
        "Project task completion for POS rollout",
    ],
)
def test_project_choice_uses_the_supervisors_wording(memory, reply):
    supervisor, _, _ = memory
    first = run(supervisor, Question(message="Lead time for client-1?"))
    assert first.status == "clarification" and not first.steps
    assert "project task completion lead time" in first.answer
    answer = run(supervisor, Question(message=reply))
    assert answer.status == "success" and answer.plan == ["projects"] and answer.follow_up_used
    assert answer.selection == {"client_id": "client-1", "project_id": "project-1"}
    assert answer.view.topic == Topic.PROJECT_LEAD and "opening to closure" in answer.answer
    assert "mean_lead_days:" in answer.answer


def test_project_short_choice_then_project_id_retains_measure(memory):
    supervisor, _, _ = memory
    run(supervisor, Question(message="What is the lead time for client-1?"))
    missing = run(supervisor, Question(message="Project task completion"))
    assert missing.status == "clarification" and not missing.steps
    assert "project_id" in missing.answer and "sku_id" not in missing.answer
    answer = run(supervisor, Question(message="For project-1 please"))
    assert answer.status == "success" and answer.follow_up_used
    assert answer.view.topic == Topic.PROJECT_LEAD and "opening to closure" in answer.answer


@pytest.mark.parametrize(
    "reply",
    [
        "sku-001 at location-2",
        "sku-001 in store 2",
        "Tees style 1 · S · Black at North multibrand store",
    ],
)
def test_supplier_choice_then_item_and_location_retains_measure(memory, reply):
    supervisor, _, _ = memory
    first = run(supervisor, Question(message="What is the lead time for client-1?"))
    assert first.status == "clarification" and "supplier delivery lead time" in first.answer
    missing = run(supervisor, Question(message="Supplier delivery lead time"))
    assert missing.status == "clarification" and not missing.steps
    assert "sku_id" in missing.answer and "location_id" in missing.answer
    answer = run(supervisor, Question(message=reply))
    assert answer.status == "success" and answer.plan == ["inventory"] and answer.follow_up_used
    assert answer.selection == {"client_id": "client-1", "sku_id": "sku-001", "location_id": "location-2"}
    assert answer.view.topic == Topic.SUPPLIER_LEAD and "supplier delivery time" in answer.answer
    assert "lead_time_used:" in answer.answer


def test_selector_reply_can_answer_choice_and_supply_missing_client(memory):
    supervisor, _, _ = memory
    first = run(supervisor, Question(message="What is the lead time?"))
    assert first.status == "clarification" and not first.steps
    answer = run(supervisor, Question(message="sku-001 at location-2 for client-1"))
    assert answer.status == "success" and answer.follow_up_used
    assert answer.view.topic == Topic.SUPPLIER_LEAD and "supplier delivery time" in answer.answer


def test_location_reply_uses_only_authorized_scope(memory):
    supervisor, _, _ = memory
    manager = ctx(Role.STORE_MANAGER)
    first = run(supervisor, Question(message="Supplier delivery lead time for client-1 sku-001"), manager)
    assert first.status == "clarification" and "location_id" in first.answer and not first.steps
    prior = supervisor.conversation.read(manager)
    denied = run(supervisor, Question(message="At location-3"), manager)
    assert denied.status == "denied" and not denied.sources and not denied.results
    assert supervisor.conversation.read(manager) == prior
    allowed = run(supervisor, Question(message="At location-2"), manager)
    assert allowed.status == "success" and allowed.view.topic == Topic.SUPPLIER_LEAD
    assert "supplier delivery time" in allowed.answer


def test_supply_client_after_scoped_supplier_request(memory):
    supervisor, _, _ = memory
    first = run(supervisor, Question(message="Supplier delivery lead time for sku-001 at location-2"))
    assert first.status == "clarification" and "client_id" in first.answer
    answer = run(supervisor, Question(message="client-1"))
    assert answer.status == "success" and answer.follow_up_used
    assert answer.view.topic == Topic.SUPPLIER_LEAD and "lead_time_used:" in answer.answer
    assert answer.selection == {"client_id": "client-1", "sku_id": "sku-001", "location_id": "location-2"}
