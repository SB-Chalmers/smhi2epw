# File: src/smhi2epw/library_cli.py
# Purpose: Command-line access to the shared weather library.
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 smhi2epw contributors
# License: See LICENSE at the project root.
"""``smhi2epw library`` commands: create, import, search and export.

Building into a library is done with ``smhi2epw YEAR OUTPUT --library PATH``.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict

from smhi2epw._logging import configure_cli

from .batch import WeatherLocation
from .errors import Smhi2EpwError
from .library import LEGACY_RECIPE, WeatherFile, WeatherLibrary


def _location(args: argparse.Namespace) -> WeatherLocation | None:
    """Build a location from ``--station``/``--lat``/``--lon`` if given."""
    if args.station is None and args.latitude is None and args.longitude is None:
        return None
    return WeatherLocation(
        "cli", station_id=args.station, latitude=args.latitude, longitude=args.longitude
    )


def _row(entry: WeatherFile) -> dict:
    """JSON-ready summary of one entry."""
    row = asdict(entry)
    row["path"] = str(entry.path)
    row.pop("provenance")
    return row


def main(argv: list[str]) -> int:
    """Run a ``library`` subcommand and return a process exit code."""
    parser = argparse.ArgumentParser(
        prog="smhi2epw library", description="Manage a shared weather library"
    )
    parser.add_argument(
        "--log-level",
        choices=("OFF", "DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"),
        default="WARNING",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    init = commands.add_parser("init", help="create an empty library folder")
    init.add_argument("library")
    imp = commands.add_parser(
        "import", help="add an existing EPW and its .json receipt"
    )
    imp.add_argument("library")
    imp.add_argument("epw")
    imp.add_argument("--year", type=int, help="calendar year; omit for a typical year")
    imp.add_argument("--recipe", default=LEGACY_RECIPE)
    search = commands.add_parser("search", help="list stored files")
    search.add_argument("library")
    search.add_argument("--year", type=int)
    search.add_argument("--recipe")
    search.add_argument("--max-filled-fraction", type=float)
    search.add_argument("--json", action="store_true", help="print JSON")
    export = commands.add_parser("export", help="write a zip snapshot of a selection")
    export.add_argument("library")
    export.add_argument("zip")
    export.add_argument("--year", type=int)
    export.add_argument("--recipe")
    for command in (imp, search, export):
        command.add_argument("--station", type=int)
        command.add_argument("--lat", dest="latitude", type=float)
        command.add_argument("--lon", dest="longitude", type=float)
    args = parser.parse_args(argv[1:])
    with configure_cli(args.log_level, "smhi2epw"):
        try:
            if args.command == "init":
                print(WeatherLibrary(args.library, create=True))
                return 0
            location = _location(args)
            if args.command == "import":
                if location is None:
                    parser.error("import needs --station, or --lat and --lon")
                entry = WeatherLibrary(args.library).publish(
                    args.epw, location=location, year=args.year, recipe=args.recipe
                )
                print(f"OK: {entry!r}")
                return 0
            library = WeatherLibrary(args.library, read_only=args.command == "search")
            found = library.search(
                location=location,
                year=args.year,
                recipe=args.recipe,
                max_filled_fraction=getattr(args, "max_filled_fraction", None),
            )
            if args.command == "search":
                if args.json:
                    print(json.dumps([_row(e) for e in found], indent=2))
                else:
                    for entry in found:
                        filled = entry.quality.get("filled_fraction")
                        share = "-" if filled is None else f"{filled * 100:.1f}%"
                        print(
                            f"{entry.location_key:<28} {entry.year or 'TMY':<5} "
                            f"{entry.recipe:<18} {entry.status:<11} filled {share:<6} "
                            f"{entry.sha256[:12]}"
                        )
                return 0
            if not found:
                print("error: nothing matches; no snapshot written", file=sys.stderr)
                return 1
            target = library.export(found, args.zip)
            print(f"OK: {len(found)} files -> {target}")
            return 0
        except Smhi2EpwError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
