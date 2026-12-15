# File: src/smhi2epw/catalogue.py
# Purpose: Describe available SMHI MetObs stations and the years they cover.
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 smhi2epw contributors
# License: See LICENSE at the project root.
"""List SMHI MetObs stations and the calendar years their records cover.

The catalogue describes SMHI data only. It does not decide which station an
application should offer. :func:`usable_years` applies a selection rule on top
of it; its defaults match what :func:`smhi2epw.compile_epw` needs for an actual
meteorological year (AMY) without automatic gap recovery.

Coverage comes from SMHI's per-parameter ``from``/``to`` dates. A covered year
can still contain missing or rejected hours inside that span, so the helper
answers "could this year be compiled" rather than "is this year complete".

Examples
--------
>>> from smhi2epw import list_stations
>>> from smhi2epw.catalogue import usable_years# doctest: +SKIP
>>> from smhi2epw.ingestion import CachedClient  # doctest: +SKIP
>>> catalogue = list_stations(CachedClient(cache_dir=".smhi_cache"))  # doctest: +SKIP
>>> usable_years(catalogue.get(71420))  # doctest: +SKIP
[1999, 2000, ...]
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Iterable, Mapping, Optional, Sequence

from . import constants as C
from ._logging import operation as logged_operation
from .errors import IngestionError, ValidationError
from .ingestion import CachedClient, _clean_station_name

CATALOGUE_SCHEMA = "smhi2epw.station-catalogue"
CATALOGUE_VERSION = 1

#: Parameters listed by default: the AMY requirements plus optional cloud cover.
DEFAULT_CATALOGUE_PARAMETERS: tuple[int, ...] = tuple(C.METOBS_PARAMETERS)
#: Parameters that must all cover a year for AMY compilation.
AMY_PARAMETERS: tuple[int, ...] = tuple(C.METOBS_REQUIRED_PARAMETERS)


def _iso(ms: int) -> str:
    """Return a UTC ISO 8601 timestamp for SMHI epoch milliseconds."""
    return (
        datetime.fromtimestamp(ms / 1000, tz=timezone.utc)
        .isoformat()
        .replace("+00:00", "Z")
    )


def _utc_year(ms: int) -> int:
    """Return the UTC calendar year of SMHI epoch milliseconds."""
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).year


def _year_bounds_ms(year: int) -> tuple[int, int]:
    """Return the first and last UTC millisecond of a calendar year."""
    start = datetime(year, 1, 1, tzinfo=timezone.utc)
    end = datetime(year + 1, 1, 1, tzinfo=timezone.utc)
    return int(start.timestamp() * 1000), int(end.timestamp() * 1000) - 1


def _finite(value: object, low: float, high: float) -> float:
    """Return ``value`` as a float, rejecting non-finite or out-of-range input."""
    number = float(value)  # type: ignore[arg-type]
    if not (math.isfinite(number) and low <= number <= high):
        raise ValueError(f"value {value!r} outside {low}..{high}")
    return number


@dataclass(frozen=True)
class ParameterCoverage:
    """Record span of one MetObs parameter at one station.

    Attributes
    ----------
    parameter
        SMHI MetObs parameter code, e.g. ``1`` for air temperature.
    first_ms, last_ms
        First and last observation instants SMHI reports, in UTC epoch ms.
    active
        Whether SMHI still reports this parameter as active at the station.
    """

    parameter: int
    first_ms: int
    last_ms: int
    active: bool

    def fraction_of_year(self, year: int) -> float:
        """Return the share of ``year`` (0 to 1) inside this record span.

        Examples
        --------
        >>> start, end = _year_bounds_ms(2020)
        >>> ParameterCoverage(1, start, end, True).fraction_of_year(2020)
        1.0
        """
        start, end = _year_bounds_ms(year)
        overlap = min(end, self.last_ms) - max(start, self.first_ms) + 1
        return max(0.0, min(1.0, overlap / (end - start + 1)))

    def to_dict(self) -> dict:
        """Return a JSON-ready mapping with ISO 8601 UTC first and last instants."""
        return {
            "parameter": self.parameter,
            "first": _iso(self.first_ms),
            "last": _iso(self.last_ms),
            "active": self.active,
        }


@dataclass(frozen=True)
class CatalogueStation:
    """One SMHI MetObs station and the parameters it records.

    Coordinates and elevation are the station's current position as listed by
    SMHI. Stations that moved keep their history in
    :func:`smhi2epw.ingestion.get_station_metadata`.
    """

    station_id: int
    name: str
    latitude: float
    longitude: float
    elevation: Optional[float]
    active: bool
    coverage: Mapping[int, ParameterCoverage] = field(default_factory=dict)

    def to_dict(self, years: Optional[Sequence[int]] = None) -> dict:
        """Return a JSON-ready mapping, optionally with precomputed AMY years."""
        out = {
            "id": self.station_id,
            "name": self.name,
            "latitude": self.latitude,
            "longitude": self.longitude,
            "elevation_m": self.elevation,
            "active": self.active,
            "parameters": [self.coverage[p].to_dict() for p in sorted(self.coverage)],
        }
        if years is not None:
            out["amy_years"] = list(years)
        return out


@dataclass(frozen=True)
class StationCatalogue:
    """Stations listed for a set of MetObs parameters.

    Attributes
    ----------
    stations
        Stations sorted by ID.
    parameters
        Parameter codes that were requested.
    generated_at
        UTC time the catalogue was built.
    """

    stations: tuple[CatalogueStation, ...]
    parameters: tuple[int, ...]
    generated_at: datetime

    def get(self, station_id: int) -> CatalogueStation:
        """Return one station by ID or raise :class:`KeyError`."""
        for station in self.stations:
            if station.station_id == station_id:
                return station
        raise KeyError(station_id)

    def to_dict(self, *, include_amy_years: bool = True) -> dict:
        """Return the versioned JSON document.

        ``amy_years`` per station uses :func:`usable_years` defaults evaluated
        at :attr:`generated_at`, so consumers need no rules of their own.
        """
        stations = []
        for station in self.stations:
            years = (
                usable_years(station, today=self.generated_at)
                if include_amy_years
                else None
            )
            stations.append(station.to_dict(years))
        return {
            "schema": CATALOGUE_SCHEMA,
            "version": CATALOGUE_VERSION,
            "generated_at": self.generated_at.isoformat().replace("+00:00", "Z"),
            "source": f"{C.METOBS_BASE}/parameter/{{parameter}}.json",
            "parameters": {
                str(p): C.METOBS_PARAMETERS.get(p, f"parameter_{p}")
                for p in self.parameters
            },
            "amy_rule": {
                "parameters": list(AMY_PARAMETERS),
                "min_coverage": 1.0,
                "first_year": C.STRANG_MIN_YEAR,
                "completed_years_only": True,
            },
            "stations": stations,
        }

    def to_json(
        self, *, indent: Optional[int] = 2, include_amy_years: bool = True
    ) -> str:
        """Serialise :meth:`to_dict` as JSON text, keeping non-ASCII names."""
        return json.dumps(
            self.to_dict(include_amy_years=include_amy_years),
            ensure_ascii=False,
            indent=indent,
        )


@logged_operation("weather.station.catalogue")
def list_stations(
    client: Optional[CachedClient] = None,
    *,
    parameters: Iterable[int] = DEFAULT_CATALOGUE_PARAMETERS,
    now: Optional[datetime] = None,
) -> StationCatalogue:
    """List SMHI MetObs stations recording any of ``parameters``.

    One bulk request is made per parameter (``parameter/{p}.json``); no
    per-station requests are needed. Malformed station entries are skipped.

    Parameters
    ----------
    client
        Cache-aware transport. A non-caching client is created when omitted.
    parameters
        MetObs parameter codes to include. Defaults to the parameters used for
        EPW compilation.
    now
        Catalogue timestamp, mainly for reproducible tests. Defaults to now.

    Returns
    -------
    StationCatalogue
        Stations sorted by ID with per-parameter record spans.

    Raises
    ------
    ValidationError
        If no parameters are given.
    IngestionError
        If no listing could be read for any parameter.
    """
    params = tuple(dict.fromkeys(int(p) for p in parameters))
    if not params:
        raise ValidationError("list_stations needs at least one parameter")
    client = client or CachedClient()
    generated_at = now or datetime.now(timezone.utc)

    identity: dict[int, dict] = {}
    coverage: dict[int, dict[int, ParameterCoverage]] = {}
    listed = 0
    for parameter in params:
        payload = client.get_json(f"{C.METOBS_BASE}/parameter/{parameter}.json")
        if not isinstance(payload, dict) or not isinstance(
            payload.get("station"), list
        ):
            continue
        listed += 1
        for entry in payload["station"]:
            try:
                sid = int(entry["key"])
                span = ParameterCoverage(
                    parameter,
                    int(entry["from"]),
                    int(entry["to"]),
                    bool(entry.get("active", False)),
                )
                if span.last_ms < span.first_ms:
                    raise ValueError("record ends before it starts")
                info = {
                    "name": _clean_station_name(entry.get("name"), sid),
                    "latitude": _finite(entry["latitude"], -90, 90),
                    "longitude": _finite(entry["longitude"], -180, 180),
                    "elevation": (
                        _finite(entry["height"], -1000, 9999)
                        if entry.get("height") is not None
                        else None
                    ),
                }
            except (KeyError, TypeError, ValueError):
                continue
            # Keep the identity from the first requested parameter that lists
            # the station; temperature comes first by default.
            identity.setdefault(sid, info)
            coverage.setdefault(sid, {})[parameter] = span
    if listed == 0:
        raise IngestionError("could not list MetObs stations for any parameter")

    stations = tuple(
        CatalogueStation(
            station_id=sid,
            name=identity[sid]["name"],
            latitude=identity[sid]["latitude"],
            longitude=identity[sid]["longitude"],
            elevation=identity[sid]["elevation"],
            active=any(span.active for span in coverage[sid].values()),
            coverage=dict(coverage[sid]),
        )
        for sid in sorted(identity)
    )
    return StationCatalogue(stations, params, generated_at)


def usable_years(
    station: CatalogueStation,
    parameters: Optional[Iterable[int]] = None,
    *,
    min_coverage: float = 1.0,
    first_year: int = C.STRANG_MIN_YEAR,
    completed_only: bool = True,
    today: Optional[datetime] = None,
) -> list[int]:
    """Return years in which every listed parameter covers enough of the year.

    The defaults match AMY compilation without automatic recovery: all five
    required parameters (temperature, humidity, pressure, wind speed and wind
    direction) span the whole year, the year has ended, and it is no earlier
    than the first year of STRÅNG solar data (1999).

    Parameters
    ----------
    station
        Catalogue entry from :func:`list_stations`.
    parameters
        Parameter codes that must all qualify. Defaults to the AMY set.
    min_coverage
        Minimum share of each year (0 to 1) inside each parameter's record
        span. Use a lower value when gap recovery will supply the rest.
    first_year
        Earliest year returned.
    completed_only
        Exclude the current, unfinished year.
    today
        Reference time for ``completed_only``; defaults to now (UTC).

    Returns
    -------
    list of int
        Qualifying years in ascending order (empty if none).

    Examples
    --------
    >>> from smhi2epw.catalogue import (
    ...     AMY_PARAMETERS, CatalogueStation, ParameterCoverage, usable_years)
    >>> s, e = 978307200000, 1009843199999  # all of 2001, UTC milliseconds
    >>> spans = {p: ParameterCoverage(p, s, e, True) for p in AMY_PARAMETERS}
    >>> usable_years(CatalogueStation(1, "X", 57.0, 12.0, 10.0, True, spans))
    [2001]
    """
    if not 0.0 < min_coverage <= 1.0:
        raise ValidationError("min_coverage must be in (0, 1]")
    required = tuple(AMY_PARAMETERS if parameters is None else parameters)
    if not required:
        raise ValidationError("usable_years needs at least one parameter")
    found = [station.coverage.get(int(p)) for p in required]
    spans = [span for span in found if span is not None]
    if len(spans) != len(found):
        return []
    now = today or datetime.now(timezone.utc)
    last_allowed = now.year - 1 if completed_only else now.year
    start = max(first_year, min(_utc_year(s.first_ms) for s in spans))
    stop = min(last_allowed, max(_utc_year(s.last_ms) for s in spans))
    # Tolerate float rounding so a full-year span always meets 1.0.
    threshold = min_coverage - 1e-9
    return [
        year
        for year in range(start, stop + 1)
        if all(s.fraction_of_year(year) >= threshold for s in spans)
    ]
