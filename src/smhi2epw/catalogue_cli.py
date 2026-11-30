# File: src/smhi2epw/catalogue_cli.py
# Purpose: Expose the station catalogue and TMY references in the CLI.
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 smhi2epw contributors
# License: See LICENSE at the project root.
"""Shell adapters for ``smhi2epw stations`` and ``smhi2epw tmy``."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Optional

from ._logging import configure_cli
from .catalogue import DEFAULT_CATALOGUE_PARAMETERS, list_stations, usable_years
from .errors import Smhi2EpwError
from .ingestion import CachedClient
from .tmy import tmy_references_document


def _emit(text: str, output: Optional[Path]) -> None:
    """Print text, or write it to ``output`` as UTF-8."""
    if output is None:
        print(text)
    else:
        output.write_text(text + "\n", encoding="utf-8")


def _coord(value: Optional[float]) -> str:
    """Format a coordinate, showing unchecked values as a dash."""
    return f"{value:>8.3f}" if value is not None else f"{'-':>8}"


def main(argv: list[str]) -> int:
    """Run ``stations`` or ``tmy`` and return a process exit code."""
    parser = argparse.ArgumentParser(
        prog="smhi2epw", description="List available weather sources"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    stations = commands.add_parser(
        "stations", help="list SMHI stations and the years they cover"
    )
    stations.add_argument(
        "--json", action="store_true", help="print the versioned JSON catalogue"
    )
    stations.add_argument(
        "--parameters",
        nargs="+",
        type=int,
        default=list(DEFAULT_CATALOGUE_PARAMETERS),
        help="MetObs parameter codes to list (default: EPW parameters)",
    )
    stations.add_argument(
        "--active-only", action="store_true", help="omit inactive stations"
    )
    stations.add_argument("--cache-dir", default=".smhi_cache")
    stations.add_argument("--refresh", action="store_true")
    tmy = commands.add_parser(
        "tmy", help="list reference links to third-party typical-year files"
    )
    tmy.add_argument("--json", action="store_true", help="print the JSON list")
    for command in (stations, tmy):
        command.add_argument("--output", type=Path, help="write to a file")
        command.add_argument(
            "--log-level",
            choices=("OFF", "DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"),
            default="WARNING",
        )
    args = parser.parse_args(argv)
    with configure_cli(args.log_level, "smhi2epw"):
        try:
            if args.command == "tmy":
                document = tmy_references_document()
                if args.json:
                    _emit(
                        json.dumps(document, ensure_ascii=False, indent=2), args.output
                    )
                else:
                    lines = [
                        f"{r['id']:<52} {_coord(r['latitude'])} {_coord(r['longitude'])}  {r['url']}"
                        for r in document["references"]
                    ]
                    lines.append(f"Source: {document['source']}. {document['licence']}")
                    _emit("\n".join(lines), args.output)
                return 0

            client = CachedClient(
                cache_dir=args.cache_dir or None, refresh=args.refresh
            )
            catalogue = list_stations(client, parameters=args.parameters)
            if args.active_only:
                catalogue = type(catalogue)(
                    tuple(s for s in catalogue.stations if s.active),
                    catalogue.parameters,
                    catalogue.generated_at,
                )
            if args.json:
                _emit(catalogue.to_json(), args.output)
            else:
                lines = []
                for station in catalogue.stations:
                    years = usable_years(station, today=catalogue.generated_at)
                    span = f"{years[0]}-{years[-1]} ({len(years)})" if years else "-"
                    lines.append(
                        f"{station.station_id:>7} {'active' if station.active else 'closed':<6} "
                        f"{station.latitude:>8.4f} {station.longitude:>8.4f}  "
                        f"{station.name:<32} AMY years: {span}"
                    )
                _emit("\n".join(lines), args.output)
        except Smhi2EpwError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1
    return 0
