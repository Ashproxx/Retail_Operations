"""Run locally with python -m app.real init or python -m app.real serve."""

import argparse
from pathlib import Path

import uvicorn
from pydantic import TypeAdapter, ValidationError

from app.real.ledger import RealGrant, initialize
from app.real.server import create_app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="mode", required=True)
    init = commands.add_parser("init")
    init.add_argument("--csv-dir", type=Path, required=True)
    serve = commands.add_parser("serve")
    serve.add_argument("--grants", type=Path, required=True)
    serve.add_argument("--weather", type=float, nargs=2, metavar=("LAT", "LON"))
    serve.add_argument(
        "--store-weather",
        type=Path,
        help="Opt in to store forecasts with a JSON map of store IDs to [latitude, longitude].",
    )
    serve.add_argument("--port", type=int, default=8017)
    for command in (init, serve):
        command.add_argument("--db", type=Path, required=True)
    args = parser.parse_args()
    if args.mode == "init":
        initialize(args.db, args.csv_dir)
        return
    try:
        grants = TypeAdapter(list[RealGrant]).validate_json(args.grants.read_bytes())
        mapping = (
            TypeAdapter(dict[str, tuple[float, float]]).validate_json(args.store_weather.read_bytes())
            if args.store_weather
            else {}
        )
        api = create_app(args.db, grants, coordinates=args.weather, store_coordinates=mapping)
    except ValidationError:
        parser.error("Invalid grant file or service configuration.")
    uvicorn.run(api, host="127.0.0.1", port=args.port, access_log=False)


if __name__ == "__main__":
    main()
