"""Provide a static recovery link even when the JavaScript bundle is unavailable."""

from fastapi.responses import HTMLResponse


def browser_error(request, status):
    if (
        status not in (404, 500)
        or request.method != "GET"
        or request.url.path.startswith("/api/")
        or "text/html" not in request.headers.get("accept", "")
    ):
        return None
    title, detail = (
        ("Page not found", "This address may have changed. Open your workspace to find the current view.")
        if status == 404
        else (
            "This page could not load",
            "Try again in a moment. If the problem continues, share the request ID with your administrator.",
        )
    )
    return HTMLResponse(
        f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1"><meta name="robots" content="noindex">
    <title>{title} · RetailOps</title><style>
    body{{background:#0b0b0d;color:#eee;font:1rem/1.6 system-ui;margin:15vh auto;padding:1.5rem;max-width:34rem}}
    p,small{{color:#bbb;overflow-wrap:anywhere}}a{{display:inline-block;margin:1rem 0;padding:.75rem 1rem;
    background:#eee;color:#111;text-decoration:none;border-radius:6px}} a:focus{{outline:3px solid white;outline-offset:4px}}
    </style></head><body><main>RetailOps &nbsp; / &nbsp; {status}<h1>{title}</h1><p>{detail}</p>
    <a href="/models">Return to workspace</a><br><small>Request ID &nbsp; {request.state.request_id}</small>
    </main></body></html>""",
        status_code=status,
        headers={"Cache-Control": "no-store"},
    )
