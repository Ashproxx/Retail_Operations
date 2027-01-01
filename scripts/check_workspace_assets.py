"""Verify built workspace references locally and, optionally, over loopback HTTP."""

import argparse
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import urlopen


class Assets(HTMLParser):
    def __init__(self):
        super().__init__()
        self.references = []

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == "script":
            self.references.append(values.get("src", ""))
        elif tag == "link" and values.get("rel") == "stylesheet":
            self.references.append(values.get("href", ""))


def check(directory: Path, base_url: str | None = None) -> int:
    directory = directory.resolve()
    entry = directory / "index.html"
    parser = Assets()
    parser.feed(entry.read_text(encoding="utf-8"))
    files = {"/console-assets/index.html": entry}
    suffixes = set()
    studio = Path(__file__).resolve().parents[1] / "app/enterprise/static/studio"
    for reference in parser.references:
        if reference == "/workspace-assets/studio/studio.css":
            for name in (
                "studio.css",
                "opening.js",
                "mark.svg",
                "rail.webp",
                "dm-sans.woff2",
                "newsreader.woff2",
                "newsreader-italic.woff2",
            ):
                asset = (studio / name).resolve()
                if not asset.is_relative_to(studio) or not asset.is_file():
                    raise ValueError("Missing or unsafe sign-in asset.")
                files["/workspace-assets/studio/" + name] = asset
            continue
        if not reference.startswith("/console-assets/"):
            raise ValueError("Workspace script/style must use the local asset mount.")
        target = (directory / reference.removeprefix("/console-assets/")).resolve()
        if not target.is_relative_to(directory) or not target.is_file():
            raise ValueError("Workspace references a missing or out-of-directory asset.")
        suffixes.add(target.suffix)
        files[reference] = target
    if not {".js", ".css"} <= suffixes:
        raise ValueError("Workspace must contain built JavaScript and CSS.")
    if base_url:
        parsed = urlsplit(base_url)
        if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
            raise ValueError("Asset acceptance only supports local HTTP servers.")
        if (
            parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
            or parsed.path not in {"", "/"}
        ):
            raise ValueError("Supply a loopback origin without credentials or a path.")
        for reference, target in files.items():
            with urlopen(base_url.rstrip("/") + reference, timeout=10) as response:
                if response.status != 200 or response.read() != target.read_bytes():
                    raise ValueError("Served workspace asset differs from the packaged build.")
    return len(files)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--directory", type=Path, default=Path(__file__).resolve().parents[1] / "web/dist")
    cli.add_argument("--base-url", help="Optional loopback server origin, for example http://127.0.0.1:8000")
    args = cli.parse_args()
    try:
        count = check(args.directory, args.base_url)
    except (OSError, ValueError) as error:
        raise SystemExit(f"Workspace asset acceptance failed: {error}") from error
    print(
        f"Verified {count} packaged workspace files" + (" and their HTTP content." if args.base_url else ".")
    )
