"""A daily projection does not establish customer orders or intraday demand."""

from app.live_demo.store import APPAREL_LEDGER, connect, set_state, state
from tests.live_demo.test_live_demo import client as client
from tests.live_demo.test_live_demo import demo as demo


def test_projected_grain_suppresses_assigned_orders_and_elapsed_times(client, demo):
    api, headers = client
    baseline = api.get("/api/demo/summary", headers=headers("ADMIN")).json()
    with connect(demo, write=True) as db:
        config = state(db, "config")
        set_state(db, "config", {**config, "version": APPAREL_LEDGER})
    projected = api.get("/api/demo/summary", headers=headers("ADMIN")).json()
    assert projected["grain"] == "store_sku_day"
    assert projected["totals"]["units"] == baseline["totals"]["units"]
    assert projected["totals"]["orders"] is None
    assert projected["today"]["units"] is None
    assert projected["yesterday_elapsed"]["units"] is None
