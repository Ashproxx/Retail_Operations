"""Fictional dated client sources. Keep event dates stable across catch-up runs."""

from datetime import timedelta


def add_client_evidence(world) -> None:
    anchor = world.config.operations_anchor or world.config.as_of

    def day(offset):
        return (anchor + timedelta(days=offset)).isoformat()

    agreements = [row for row in world.records if row["kind"] == "document"]
    for agreement in agreements:
        client = agreement["client_id"]
        number = client.split("-")[1]
        project = "project-" + number
        agreement["data"].update(category="agreement", revision=2, effective_on=day(-21))
        previous = "agreement-v1-" + client
        world.add(
            previous,
            "document",
            {
                "title": "Original support agreement",
                "category": "agreement",
                "revision": 1,
                "effective_on": day(-90),
                "expires_on": day(-21),
                "text": f"SYNTHETIC CONTRACT for {client}. High priority support target: 96 hours. Outbound updates require human approval.",
            },
            client,
        )
        world.link(agreement["id"], previous, "supersedes")

        for key, clause in [
            ("escalation", "Overdue ticket escalation: refer to the support lead for review."),
            ("retention", "Ticket retention period: 90 days."),
        ]:
            data = {
                "title": key.title() + " policy",
                "category": "policy",
                "revision": 1,
                "effective_on": day(-40),
                "text": f"SYNTHETIC POLICY for {client}. {clause}",
            }
            if key == "retention" and number == "3":
                data["expires_on"] = day(-1)
            world.add(f"{key}-{client}", "document", data, client)
        if number == "2":
            # Concurrent sources intentionally disagree, so no retention answer is safe.
            world.add(
                "retention-addendum-" + client,
                "document",
                {
                    "title": "Retention addendum",
                    "category": "policy",
                    "revision": 1,
                    "effective_on": day(-5),
                    "text": f"SYNTHETIC ADDENDUM for {client}. Ticket retention period: 30 days.",
                },
                client,
            )

        meeting = "review-" + client
        topic = {"1": "stock discrepancies", "2": "invoice errors", "3": "POS synchronization"}[number]
        world.add(
            meeting,
            "document",
            {
                "title": "Support review",
                "category": "minutes",
                "revision": 1,
                "project_id": project,
                "effective_on": day(-3),
                "text": (
                    f"# SYNTHETIC support review for {client} / {project}\n"
                    f"Summary: The team reviewed {topic} and agreed to verify the evidence before responding.\n"
                    f"- [ ] Support lead | {day(-1)} | Check the ticket log for {topic}.\n"
                    f"- [ ] Project lead | {day(2)} | Review the findings with the service team.\n"
                ),
            },
            client,
        )
        world.link(meeting, project, "project")
