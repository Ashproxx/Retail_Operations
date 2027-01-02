"""Fixed-seed fictional consulting/apparel data with observable planted scenarios."""

import calendar
import hashlib
import json
import math
import random
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, timedelta

SOURCE = "SYNTHETIC"
VERSION = "apparel-consulting-v1"
CATEGORIES = ("Tees", "Jeans", "Jackets", "Ethnic wear")
SKILLS = ("Java", "SQL", "Data engineering", "QA", "Project management", "Python")


@dataclass(frozen=True)
class Config:
    as_of: date
    seed: int = 2026
    months: int = 18
    operations_evidence: bool = False
    sales_anchor: date | None = None
    operations_anchor: date | None = None
    finalized_anchor: date | None = None

    def __post_init__(self):
        if self.finalized_anchor is not None and not date(2020, 1, 1) <= self.finalized_anchor <= self.as_of:
            raise ValueError("Finalized records cannot start after the observation date.")
        if (
            self.operations_anchor is not None
            and not date(2020, 1, 1) <= self.operations_anchor <= self.as_of
        ):
            raise ValueError("Operations anchor must be on or before the observation date.")
        if not 12 <= self.months <= 24 or not 0 <= self.seed <= 2**32 - 1:
            raise ValueError("Use 12–24 months and an unsigned 32-bit seed.")
        if not date(2020, 1, 1) <= self.as_of <= date(2100, 12, 31):
            raise ValueError("Use an as-of date between 2020 and 2100.")
        if self.sales_anchor is not None and not date(2020, 1, 1) <= self.sales_anchor <= self.as_of:
            raise ValueError("Sales anchor must be on or before the observation date.")

    @property
    def finalized_origin(self) -> date:
        """Older publications pinned ticket dates before they pinned staff and delivery records."""
        return self.finalized_anchor or self.operations_anchor or self.as_of

    @property
    def start(self) -> date:
        anchor = self.sales_anchor or self.as_of
        index = anchor.year * 12 + anchor.month - 1 - self.months
        year, month = divmod(index, 12)
        return date(year, month + 1, min(anchor.day, calendar.monthrange(year, month + 1)[1]))

    def manifest(self) -> dict:
        return {
            "version": VERSION,
            "source": SOURCE,
            "seed": self.seed,
            "months": self.months,
            "start": self.start.isoformat(),
            "as_of": self.as_of.isoformat(),
            "currency": "INR",
            "sales_end_exclusive": True,
            **({"operations_evidence": True, "client_documents": 1} if self.operations_evidence else {}),
            **({"sales_anchor": self.sales_anchor.isoformat()} if self.sales_anchor else {}),
            **({"operations_anchor": self.operations_anchor.isoformat()} if self.operations_anchor else {}),
            **(
                {"finalized_anchor": self.finalized_origin.isoformat()}
                if self.finalized_anchor or self.operations_anchor
                else {}
            ),
            "locations": "One shared synthetic warehouse and two multibrand stores",
            "limitations": [
                "No real people, clients or retail source files",
                "Planted scenarios are not empirical findings",
                "Demand and unmet demand are simulator variables, not observed real-world lost sales",
                "Historical candidate only; not attached to the active daily worker",
            ],
        }


def canonical(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()


def promotion_day(day: date) -> bool:
    return day.day in (10, 11, 12) and day.month in (1, 6, 11)


class World:
    def __init__(self, config: Config):
        self.config = config
        self.rng = random.Random(config.seed)
        self.records: list[dict] = []
        self.links: list[dict] = []
        self.skus: list[dict] = []
        self._structure()
        if config.operations_evidence:
            from app.data_gen.client_evidence import add_client_evidence
            from app.data_gen.operations_evidence import add_operations_evidence

            add_operations_evidence(self)
            add_client_evidence(self)

    def add(self, key: str, kind: str, data: dict, client: str | None = None) -> dict:
        row = {
            "id": key,
            "run_id": VERSION,
            "kind": kind,
            "client_id": client,
            "source": SOURCE,
            "data": data,
        }
        self.records.append(row)
        return row

    def link(self, source: str, target: str, relation: str) -> None:
        self.links.append({"from_id": source, "to_id": target, "relation": relation})

    def _structure(self) -> None:
        cfg, rng = self.config, self.rng
        # Existing identifiers represent dated events, even after the reporting window moves.
        event_date = cfg.operations_anchor or cfg.as_of
        for i, name in enumerate(("Aster Thread", "Juniper Wardrobe", "Cobalt Loom"), 1):
            self.add(
                f"client-{i}",
                "client",
                {
                    "name": name + " (fictional)",
                    "industry": "Apparel retail",
                    "sla_hours": 48 if i == 1 else 72,
                },
            )
        for i, name in enumerate(
            ("Shared fulfilment warehouse", "North multibrand store", "South multibrand store"), 1
        ):
            self.add(f"location-{i}", "location", {"name": name, "type": "warehouse" if i == 1 else "store"})
        for i in range(1, 7):
            self.add(
                f"supplier-{i}",
                "supplier",
                {
                    "name": f"Fictional textile supplier {i}",
                    "quoted_lead_days": 5 + i,
                    "performance_basis": "linked delivery observations",
                },
            )
            for n in range(24):
                delay = 12 if i == 1 and n >= 20 else rng.choice([-1, 0, 0, 1, i])
                placed = cfg.finalized_origin - timedelta(days=(24 - n) * 20 + 30)
                lead = 5 + i + delay
                key = f"delivery-{i}-{n:02}"
                self.add(
                    key,
                    "delivery",
                    {
                        "supplier_id": f"supplier-{i}",
                        "ordered_on": placed.isoformat(),
                        "due_on": (placed + timedelta(days=5 + i)).isoformat(),
                        "received_on": (placed + timedelta(days=lead)).isoformat(),
                        "units": 200,
                        "defect_units": rng.randint(0, 2 * i),
                        "actual_lead_days": lead,
                    },
                )
                self.link(key, f"supplier-{i}", "supplier")
        for n in range(192):
            category = CATEGORIES[n // 48]
            client = f"client-{n % 3 + 1}"
            supplier = f"supplier-{n % 6 + 1}" if n not in (0, 1) else "supplier-1"
            cost = (250 + (n // 48) * 550 + rng.randint(0, 150)) * 100
            sku = self.add(
                f"sku-{n + 1:03}",
                "sku",
                {
                    "name": f"{category} style {(n % 48) // 12 + 1}",
                    "category": category,
                    "size": ("S", "M", "L", "XL")[(n % 12) // 3],
                    "color": ("Black", "Silver", "Navy")[n % 3],
                    "cost_cents": cost,
                    "price_cents": int(cost * 1.8),
                    "supplier_id": supplier,
                    "quoted_lead_days": 6 if n < 2 else 6 + n % 6,
                    "home_location": f"location-{2 + n % 2}",
                },
                client,
            )
            self.skus.append(sku)
            self.link(sku["id"], supplier, "supplier")
        for i in range(1, 49):
            self.add(
                f"employee-{i:03}",
                "employee",
                {
                    "display_name": f"Synthetic consultant {i:03}",
                    "email": f"consultant{i:03}@example.test",
                    "skills": [SKILLS[(i - 1) % 6], SKILLS[i % 6]],
                    "capacity_hours_week": 40,
                    "salary_cents_month": (45000 + i * 1300) * 100,
                    "manager_id": None if i <= 4 else f"employee-{(i - 1) % 4 + 1:03}",
                    "onboarding": {"equipment": True, "security_training": i < 45, "client_access": i < 47},
                    "leave_allowance_days": 24,
                },
            )
            if i > 4:
                self.link(f"employee-{i:03}", f"employee-{(i - 1) % 4 + 1:03}", "manager")
            for n in range(3):
                start = event_date - timedelta(days=90 - n * 30 - i % 12)
                key = f"leave-{i:03}-{n}"
                self.add(
                    key,
                    "leave",
                    {
                        "employee_id": f"employee-{i:03}",
                        "start": start.isoformat(),
                        "end": (start + timedelta(days=1)).isoformat(),
                        "status": "approved",
                        "type": "annual",
                    },
                )
                self.link(key, f"employee-{i:03}", "employee")
            for n in range(30):
                day = cfg.as_of - timedelta(days=30 - n)
                # Preserve the initial IDs while advancing the key with the business date.
                position = (day - cfg.finalized_origin).days + 30
                attendance_id = f"attendance-{i:03}-{position:02}"
                self.add(
                    attendance_id,
                    "attendance",
                    {
                        "employee_id": f"employee-{i:03}",
                        "date": day.isoformat(),
                        "hours": 0 if day.weekday() >= 5 else 8,
                    },
                )
                self.link(attendance_id, f"employee-{i:03}", "employee")
        for i in (5, 6):
            key = f"leave-scenario-{i}"
            self.add(
                key,
                "leave",
                {
                    "employee_id": f"employee-{i:03}",
                    "start": (event_date - timedelta(days=3)).isoformat(),
                    "end": (event_date + timedelta(days=5)).isoformat(),
                    "status": "approved",
                    "type": "annual",
                },
            )
            self.link(key, f"employee-{i:03}", "employee")
        for i in range(1, 9):
            client = f"client-{(i - 1) % 3 + 1}"
            self.add(
                f"project-{i}",
                "project",
                {
                    "name": ("POS rollout", "Inventory migration", "E-commerce revamp", "Reporting upgrade")[
                        (i - 1) % 4
                    ],
                    "start": (event_date - timedelta(days=150)).isoformat(),
                    "end": (event_date + timedelta(days=60)).isoformat(),
                    "budget_cents": (2500000 + i * 100000) * 100,
                    "required_skills": ["SQL", "QA"],
                    "required_hours_week": 160,
                    "methodology": "Scrum",
                    "status": "active",
                    "actual_cost_cents": None,
                },
                client,
            )
            self.link(f"project-{i}", client, "client")
            members = [5, 6, 7, 8] if i == 1 else list(range(9 + (i - 2) * 5, 14 + (i - 2) * 5))
            for employee in members:
                key = f"assignment-{i}-{employee}"
                self.add(
                    key,
                    "assignment",
                    {
                        "project_id": f"project-{i}",
                        "employee_id": f"employee-{employee:03}",
                        "hours_week": 40 if i == 1 else 32,
                    },
                    client,
                )
                self.link(key, f"project-{i}", "project")
                self.link(key, f"employee-{employee:03}", "employee")
            for sprint in range(4):
                key = f"sprint-{i}-{sprint}"
                planned = 40
                completed = [40, 35, 25, 15][sprint] if i == 1 else rng.randint(6, 8) * 5
                start = event_date - timedelta(days=(4 - sprint) * 14)
                self.add(
                    key,
                    "sprint",
                    {
                        "project_id": f"project-{i}",
                        "start": start.isoformat(),
                        "end": (start + timedelta(days=13)).isoformat(),
                        "planned_points": planned,
                        "completed_points": completed,
                        "scope_added_points": 0,
                    },
                    client,
                )
                self.link(key, f"project-{i}", "project")
                for task in range(8):
                    task_id = f"task-{i}-{sprint}-{task}"
                    self.add(
                        task_id,
                        "task",
                        {
                            "project_id": f"project-{i}",
                            "sprint_id": key,
                            "assignee_id": f"employee-{members[task % len(members)]:03}",
                            "title": f"Synthetic implementation task {task + 1}",
                            "points": 5,
                            "status": "done" if task * 5 < completed else "blocked",
                            "opened_on": start.isoformat(),
                            "closed_on": (start + timedelta(days=5 + task)).isoformat()
                            if task * 5 < completed
                            else None,
                        },
                        client,
                    )
                    self.link(task_id, key, "sprint")
                    self.link(task_id, f"employee-{members[task % len(members)]:03}", "assignee")
            for n in range(3):
                key = f"milestone-{i}-{n}"
                self.add(
                    key,
                    "milestone",
                    {
                        "project_id": f"project-{i}",
                        "name": ("Pilot", "Rollout", "Handover")[n],
                        "due": (event_date + timedelta(days=n * 30)).isoformat(),
                        "status": "at_risk" if i == 1 else "planned",
                    },
                    client,
                )
                self.link(key, f"project-{i}", "project")
            key = f"risk-{i}"
            self.add(
                key,
                "risk",
                {
                    "project_id": f"project-{i}",
                    "description": "Available staffing below planned capacity"
                    if i == 1
                    else "Synthetic scope change risk",
                    "probability": 0.7 if i == 1 else 0.2,
                    "impact": 4 if i == 1 else 2,
                    "status": "open",
                },
                client,
            )
            self.link(key, f"project-{i}", "project")
        for i in range(150):
            client = f"client-{1 if i < 30 else i % 3 + 1}"
            project = f"project-{1 if i < 30 else (i % 3) + 1}"
            created = event_date - timedelta(days=i % 35 + 1)
            subject = (
                "Stock mismatch in dashboard"
                if i < 30
                else ("Slow report", "Invoice error", "POS sync failure")[i % 3]
            )
            key = f"ticket-{i + 1:03}"
            self.add(
                key,
                "ticket",
                {
                    "project_id": project,
                    "subject": subject,
                    "priority": "high" if i < 30 else "normal",
                    "created_on": created.isoformat(),
                    "sla_due": (created + timedelta(days=2 if i < 30 else 3)).isoformat(),
                    "status": "open" if i < 30 else "resolved",
                    "resolved_on": None if i < 30 else (created + timedelta(days=1)).isoformat(),
                },
                client,
            )
            self.link(key, client, "client")
            self.link(key, project, "project")
        for i in range(1, 4):
            self.add(
                f"document-{i}",
                "document",
                {
                    "title": "Synthetic support agreement",
                    "text": f"SYNTHETIC DEMO CONTRACT for client-{i}. High priority support target: {48 if i == 1 else 72} hours. Outbound updates require human approval. No real agreement exists.",
                },
                f"client-{i}",
            )
        for key, title, refs in [
            ("stockout", "Fast movers with delayed supplier", ["sku-001", "sku-002", "supplier-1"]),
            ("dead-stock", "Batch without demand for 120 days", ["sku-003"]),
            (
                "understaffed",
                "Falling sprint completion and two engineers on leave",
                ["project-1", "employee-005", "employee-006", "leave-scenario-5", "leave-scenario-6"],
            ),
            ("unhappy-client", "Repeated stock mismatch tickets", ["client-1", "ticket-001", "ticket-002"]),
        ]:
            self.add(
                f"scenario-{key}",
                "scenario",
                {"title": title, "planted": True, "record_ids": refs, "causal_claim": False},
            )
            for ref in refs:
                self.link(f"scenario-{key}", ref, "evidence")
        # Attendance records agree with approved leave and weekends, including planted leave.
        leave = [r["data"] for r in self.records if r["kind"] == "leave"]
        for row in self.records:
            if row["kind"] == "attendance" and any(
                absence["employee_id"] == row["data"]["employee_id"]
                and absence["start"] <= row["data"]["date"] <= absence["end"]
                for absence in leave
            ):
                row["data"]["hours"] = 0

    def sales(self) -> Iterator[dict]:
        """One home-store series per SKU; returns restock same-day sold units."""
        cfg = self.config
        days = (cfg.as_of - cfg.start).days
        # Keep the original demonstration events and RNG streams fixed during catch-up.
        initial_days = ((cfg.sales_anchor or cfg.as_of) - cfg.start).days
        for n, sku in enumerate(self.skus):
            rng = random.Random(f"{cfg.seed}:{sku['id']}:sales")
            on_hand = 200
            pending: dict[int, int] = {}
            for index in range(days):
                day = cfg.start + timedelta(days=index)
                winter = (
                    1.0 + 0.65 * math.cos((day.month - 1) * math.pi / 6)
                    if sku["data"]["category"] == "Jackets"
                    else 1.0
                )
                festive = 1.6 if sku["data"]["category"] == "Ethnic wear" and day.month in (10, 11) else 1.0
                promo = promotion_day(day)
                base = 6 + n % 5
                demand = max(
                    0,
                    round(
                        base
                        * winter
                        * festive
                        * (1.8 if promo else 1.0)
                        * (1.3 if day.weekday() >= 5 else 1.0)
                        * rng.uniform(0.5, 1.5)
                    ),
                )
                if n == 2 and index >= initial_days - 120:
                    demand = 0
                opening = on_hand
                received = pending.pop(index, 0)
                # Explicit planted ending stock: record the receipt, never overwrite a balance.
                planted = n in (0, 1) and index == initial_days - 1
                if planted:
                    received = max(0, demand + 2 - opening)
                    demand = max(demand, opening + received - 2)
                sold = min(demand, opening + received)
                returns = 0 if planted else (1 if sold > 0 and rng.random() < 0.04 else 0)
                on_hand = opening + received - sold + returns
                delayed = n in (0, 1) and initial_days - 21 <= index < initial_days
                if on_hand < 100 and not pending and not delayed:
                    lead = sku["data"]["quoted_lead_days"]
                    pending[index + lead] = 200
                price = sku["data"]["price_cents"] * (85 if promo else 100) // 100
                yield {
                    "sku_id": sku["id"],
                    "location_id": sku["data"]["home_location"],
                    "day": day,
                    "demand": demand,
                    "quantity": sold,
                    "unmet": demand - sold,
                    "returns": returns,
                    "opening": opening,
                    "received": received,
                    "closing": on_hand,
                    "unit_price_cents": price,
                    "revenue_cents": (sold - returns) * price,
                    "promotion": promo,
                }

    def digest(self) -> str:
        result = hashlib.sha256(canonical(self.config.manifest()))
        for row in self.records:
            result.update(canonical(row))
        for row in self.links:
            result.update(canonical(row))
        for row in self.sales():
            result.update(canonical(row))
        return result.hexdigest()
