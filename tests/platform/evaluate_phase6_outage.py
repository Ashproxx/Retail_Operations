"""Exercise real local connection failures and Qwen recovery without stopping the user's Ollama."""

import json
import socket
from concurrent.futures import ThreadPoolExecutor
from time import monotonic

from app.llm.client import LocalClient
from tests.platform.phase6_lab import MODEL, supervisor_lab


def evaluate():
    outcomes = {}
    with (
        supervisor_lab(ollama=True) as (ask, _, supervisor),
        socket.socket() as offline,
        socket.socket() as silent,
    ):
        running, deadline = supervisor.model, supervisor.model_timeout
        prompt = dict(
            session_id="outage-recovery",
            message="How many units are in stock?",
            client_id="client-1",
            location_id="location-2",
            sku_id="sku-001",
        )

        def turn(case, expected):
            start = monotonic()
            result = ask(prompt)
            if (
                result.routing != expected
                or result.status != "success"
                or result.plan != ["inventory"]
                or result.routing_model != (MODEL if expected == "local_model" else None)
                or "inventory/stock" not in result.sources
                or "127.0.0.1" in result.model_dump_json()
            ):
                raise RuntimeError(f"Unexpected routing or scope during {case}")
            outcomes[case] = {"routing": result.routing, "elapsed_ms": round((monotonic() - start) * 1000)}
            return result.results["inventory"].metrics["on_hand"].value

        # Keep the refused port reserved so the listener gets a distinct endpoint.
        offline.bind(("127.0.0.1", 0))
        silent.bind(("127.0.0.1", 0))
        try:
            supervisor.model = LocalClient(f"http://127.0.0.1:{offline.getsockname()[1]}", MODEL, timeout=10)
            supervisor.model_timeout = 5
            first = turn("no_listener", "local_rules_fallback")

            # The supervisor deadline includes cold HTTP client setup on Windows.
            # Keep the connection open past that deadline, well inside the client's 10 s timeout.
            silent.listen(1)
            silent.settimeout(5)
            supervisor.model = LocalClient(f"http://127.0.0.1:{silent.getsockname()[1]}", MODEL, timeout=10)
            supervisor.model_timeout = 3
            with ThreadPoolExecutor(max_workers=1) as pool:
                pending = pool.submit(turn, "silent_listener", "local_rules_fallback")
                connection, _ = silent.accept()
                with connection:
                    connection.settimeout(3)
                    with connection.makefile("rb") as stream:
                        if not stream.readline(1024).startswith(b"POST /api/chat "):
                            raise RuntimeError("No real HTTP model request reached the listening socket.")
                        second = pending.result(timeout=5)
            elapsed = outcomes["silent_listener"]["elapsed_ms"]
            if not supervisor.model_timeout * 1000 - 100 <= elapsed <= 5000:
                raise RuntimeError(f"Silent-listener fallback outside timeout tolerance at {elapsed} ms.")
        finally:
            supervisor.model, supervisor.model_timeout = running, deadline
        final = turn("restored", "local_model")
        if first is None or not first == second == final:
            raise RuntimeError("Evidence changed during local recovery.")
    return {"cases": outcomes, "same_on_hand": True}


if __name__ == "__main__":
    print(json.dumps(evaluate(), indent=2))
