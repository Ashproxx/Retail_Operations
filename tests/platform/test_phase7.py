"""Run dashboards and download formats against an isolated synthetic snapshot."""

import csv
import io

import pytest
from openpyxl import load_workbook
from pypdf import PdfReader

from app.api.schemas import Role
from app.specialists.dashboard_exports import spreadsheet
from tests.platform.phase6_lab import http_lab

URL = "/api/specialists/dashboard"
SALES = dict(section="sales", client_id="client-1", start="2026-11-24", end="2026-11-30")
STOCK = dict(section="inventory", client_id="client-1", location_id="location-2", sku_id="sku-001")


@pytest.fixture(scope="module")
def workspace():
    with http_lab() as (api, tokens, _):

        def post(body, fmt="json", role=Role.ADMIN, revision=None):
            headers = {"Authorization": "Bearer " + tokens[role]}
            if revision:
                headers["If-Match"] = f'"{revision}"'
            return api.post(URL + "?format=" + fmt, headers=headers, json=body)

        yield api, post


def test_sales_previous_equals_an_independent_period_and_missing_stays_unknown(workspace):
    api, post = workspace
    assert api.post(URL, json=SALES).status_code == 401
    report = post(SALES).json()
    prior = post(dict(SALES, start="2026-11-17", end="2026-11-23")).json()
    assert len(report["rows"]) == 7
    for row, old in zip(report["rows"], prior["rows"], strict=True):
        for key in ("day", "units", "returns", "revenue_paise"):
            assert row["prior_" + key] == old[key]
    assert report["metrics"][0]["previous"] == prior["metrics"][0]["value"]
    assert report["metrics"][0]["value"] == sum(r["revenue_paise"] for r in report["rows"])
    missing = post(dict(SALES, location_id="location-3", sku_id="sku-001")).json()
    assert all(r["units"] is None for r in missing["rows"])
    assert missing["metrics"][0]["value"] is None
    assert missing["metrics"][-1]["value"] == 0


@pytest.mark.parametrize(
    "query",
    [
        dict(SALES, location_id="location-2", sku_id="sku-001"),
        STOCK,
        dict(section="workforce", company=True, department="2"),
        dict(section="projects", client_id="client-1", project_id="project-1"),
        dict(section="clients", client_id="client-1", project_id="project-1"),
    ],
)
def test_each_export_matches_filtered_server_results_and_omits_private_text(workspace, query):
    api, post = workspace
    response = post(query)
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    report = response.json()
    assert report["rows"] and report["filters"] == query
    if query["section"] == "workforce":
        # Nine assignments of 32 weekly hours in this department on 1 December.
        assert report["rows"][0]["assigned_capacity_hours"] == 288 / 5
    headers = list(report["columns"].values())
    expected = [[r[k] for k in report["columns"]] for r in report["rows"]]
    for fmt in ("csv", "xlsx", "pdf"):
        response = post(query, fmt, revision=report["revision"])
        assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
        assert response.headers["content-disposition"].endswith("." + fmt + '"')
        if fmt == "csv":
            rows = list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))
            assert rows[rows.index(headers) + 1 :] == [
                ["" if v is None else str(v) for v in row] for row in expected
            ]
            text = str(rows)
        elif fmt == "xlsx":
            sheet = load_workbook(io.BytesIO(response.content)).active
            rows = [list(r) for r in sheet.values]
            assert rows[-len(expected) :] == expected
            text = str(rows)
        else:
            text = " ".join(page.extract_text() for page in PdfReader(io.BytesIO(response.content)).pages)
            assert str(report["metrics"][0]["value"]) in text
            for row in expected:
                assert all(str(v) in text for v in row if v is not None)
        assert "SYNTHETIC" in text and "2026-12-01" in text
        for denied in ("employee-", "salary", "email", "subject", "private_cipher", "@"):
            assert denied not in text.lower()
        event = api.app.state.runtime.audit.read()[-1]["event"]
        assert event["tools_called"] == [f"dashboard.{query['section']}.{fmt}"]
        assert event["final_status"] == "success"


@pytest.mark.parametrize("fmt", ["json", "pdf", "csv", "xlsx"])
def test_direct_downloads_enforce_role_client_store_and_sku(workspace, fmt):
    api, post = workspace
    for query, role in [
        (STOCK, Role.SUPPORT_AGENT),
        (dict(STOCK, location_id="location-3"), Role.STORE_MANAGER),
        (dict(STOCK, client_id="client-2"), Role.STORE_MANAGER),
        (dict(SALES, sku_id="sku-192"), Role.STORE_MANAGER),
        (dict(section="workforce", company=True), Role.HR_ADMIN),
        (dict(section="clients", client_id="client-2"), Role.SUPPORT_AGENT),
        (dict(section="projects", client_id="client-1", project_id="project-9"), Role.MANAGEMENT),
    ]:
        response = post(query, fmt, role)
        assert response.status_code == 403 and "content-disposition" not in response.headers
        assert api.app.state.runtime.audit.read()[-1]["event"]["final_status"] == "denied"
    assert post(dict(STOCK, fields=["salary"]), fmt).status_code == 422


def test_export_of_changed_filter_requires_refresh_and_scope_is_checked_first(workspace):
    _, post = workspace
    revision = post(STOCK).json()["revision"]
    other = dict(STOCK, location_id="location-3")
    assert post(other, "csv", Role.STORE_MANAGER, revision).status_code == 403
    response = post(other, "csv", revision=revision)
    assert response.status_code == 412
    assert "content-disposition" not in response.headers


def test_department_totals_and_limited_store(workspace):
    _, post = workspace
    company = dict(section="workforce", company=True)
    whole = post(company).json()
    parts = [post(dict(company, department=str(i))).json() for i in range(1, 5)]
    assert len(whole["rows"]) == 7
    for i, m in enumerate(whole["metrics"]):
        assert sum(part["metrics"][i]["value"] for part in parts) == pytest.approx(m["value"])
    store = post(dict(section="inventory", client_id="client-1"), role=Role.STORE_MANAGER).json()
    assert {r["location"] for r in store["rows"]} == {"North multibrand store"}
    assert store["metrics"][0]["value"] == sum(r["on_hand"] for r in store["rows"])
    assert post(dict(section="workforce", client_id="client-1", department="1")).status_code == 422
    assert post(dict(SALES, end="2026-12-01")).status_code == 422
    assert post(dict(SALES, start="2026-01-01")).status_code == 422
    assert post(dict(SALES, start="2026-12-02")).status_code == 422
    assert post(dict(STOCK, start="2026-10-13")).status_code == 422
    assert post(STOCK, "html").status_code == 422


def test_safe_spreadsheet_cells_and_error_routes(workspace):
    api, _ = workspace
    for cell in ("+cmd", "=1+2", " @SUM(1)", "\t-6"):
        assert spreadsheet(cell) == "'" + cell
    assert spreadsheet(-7) == -7

    @api.app.get("/broken-for-test")
    def fail():
        raise RuntimeError("never print this")

    for path, status in (("/broken-for-test", 500), ("/gone-for-test", 404)):
        page = api.get(path, headers={"accept": "text/html"})
        assert page.status_code == status and "Return to workspace" in page.text
        assert page.headers["x-request-id"] in page.text and "never print" not in page.text
        assert api.get(path).headers["content-type"].startswith("application/json")
    assert (
        api.get("/api/missing", headers={"accept": "text/html"})
        .headers["content-type"]
        .startswith("application/json")
    )
