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
from .tmy import ONEBUILDING_EUROPE_INDEX, tmy_references, tmy_references_document


def _emit(text: str, output: Optional[Path]) -> None:
    """Print text, or write it to ``output`` as UTF-8."""
    if output is None:
        print(text)
    else:
        output.write_text(text + "\n", encoding="utf-8")


#: Re-read OneBuilding's index weekly; it changes when new files are published.
TMY_INDEX_TTL_S = 7 * 24 * 3600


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
    tmy = commands.add_parser(
        "tmy", help="list links to OneBuilding TMYx files for a country"
    )
    tmy.add_argument("--json", action="store_true", help="print the JSON list")
    tmy.add_argument(
        "--country", default="SWE", help="ISO 3166-1 alpha-3 code (default: SWE)"
    )
    tmy.add_argument(
        "--all-periods",
        action="store_true",
        help="list every period, not only the newest file per station",
    )
    tmy.add_argument(
        "--index-url",
        default=ONEBUILDING_EUROPE_INDEX,
        help="OneBuilding KML station index (default: WMO Region 6, Europe)",
    )
    tmy.add_argument(
        "--no-fallback",
        action="store_true",
        help="fail instead of using the bundled snapshot when offline",
    )
    for command in (stations, tmy):
        command.add_argument("--cache-dir", default=".smhi_cache")
        command.add_argument("--refresh", action="store_true")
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
                refs = tmy_references(
                    args.country,
                    client=CachedClient(
                        cache_dir=args.cache_dir or None,
                        cache_ttl=TMY_INDEX_TTL_S,
                        refresh=args.refresh,
                    ),
                    index_url=args.index_url,
                    newest_only=not args.all_periods,
                    offline_fallback=not args.no_fallback,
                )
                document = tmy_references_document(refs, args.country)
                if args.json:
                    _emit(
                        json.dumps(document, ensure_ascii=False, indent=2), args.output
                    )
                else:
                    lines = [
                        f"{r.wmo} {_coord(r.latitude)} {_coord(r.longitude)}  "
                        f"{r.period or '-':<9}  {r.name}"
                        for r in refs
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
