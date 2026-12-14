"""Opt-in real browser and Ollama check with a disposable synthetic workspace."""

import json
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

import uvicorn

from app.local_workspace import ROOT, application, initialize, settings


def main() -> None:
    with TemporaryDirectory(prefix="retailops-check-") as scratch, socket.socket() as sock:
        data, private = Path(scratch) / "data", Path(scratch) / "private"
        initialize(data, private)
        with closing(sqlite3.connect((data / "apparel.db").as_uri() + "?mode=ro", uri=True)) as db:
            stock = db.execute(
                "SELECT SUM(json_extract(data, '$.on_hand')) FROM world_records "
                "WHERE client_id='client-1' AND kind='stock'"
            ).fetchone()[0]
        sock.bind(("127.0.0.1", 0))
        config = settings(data, private, sock.getsockname()[1])
        if config.supervisor_provider != "ollama":
            raise RuntimeError("Enable local Ollama routing for this check.")
        server = uvicorn.Server(uvicorn.Config(application(config, data), access_log=False))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 60
            while not server.started:
                if not thread.is_alive() or time.monotonic() > deadline:
                    raise RuntimeError("Test workspace failed to start.")
                time.sleep(0.1)
            # Only this run's disposable passwords are passed through stdin.
            accounts = dict(line.split() for line in (private / "accounts.txt").read_text().splitlines())
            subprocess.run(
                ["node", "scripts/check_local_workspace.cjs"],
                cwd=ROOT,
                input=json.dumps(
                    {
                        "base": str(config.auth_origin),
                        "accounts": accounts,
                        "python": sys.executable,
                        "model": config.ollama_model,
                        "stock": stock,
                    }
                ),
                text=True,
                check=True,
                timeout=720,
            )
        finally:
            server.should_exit = True
            thread.join(timeout=30)


if __name__ == "__main__":
    main()
