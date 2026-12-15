# File: src/smhi2epw/tmy.py
# Purpose: Point to third-party typical-year weather files without hosting them.
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 smhi2epw contributors
# License: See LICENSE at the project root.
"""Find published typical meteorological year (TMYx) files for a country.

smhi2epw compiles actual years from SMHI data, and
:func:`smhi2epw.compile_tmy` builds a typical year from them. Studies that want
a published typical-year baseline instead can use this module: it reads
Climate.OneBuilding.org's own station index at run time and returns links to
its TMYx files. Nothing is maintained by hand in smhi2epw: when OneBuilding
publishes new files or periods, they appear here on the next refresh.

The files are never downloaded, copied or redistributed by smhi2epw. Each
reference gives the download URL at OneBuilding and a licence note; users
fetch the file from the publisher under the publisher's terms. Coordinates
are OneBuilding's station positions, which can differ from the town a file is
named after (often an airport). Matching a site or SMHI station to a file is
left to the caller.

If the live index cannot be fetched, a bundled snapshot of the Swedish rows
(from an older copy of the same index) is used as a clearly marked fallback.

Examples
--------
>>> from smhi2epw.tmy import tmy_references
>>> refs = tmy_references("SWE")  # doctest: +SKIP
>>> refs[0].url  # doctest: +SKIP
'https://climate.onebuilding.org/WMO_Region_6_Europe/SWE_Sweden/...zip'
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from importlib.resources import files
from typing import Iterable, Optional

from ._logging import context_logger
from .errors import IngestionError, ValidationError
from .ingestion import CachedClient

log = context_logger(__name__)

ONEBUILDING_BASE = "https://climate.onebuilding.org"
#: OneBuilding's TMYx station index for WMO Region 6 (Europe), in KML.
ONEBUILDING_EUROPE_INDEX = (
    f"{ONEBUILDING_BASE}/sources/Region6_Europe_TMYx_EPW_Processing_locations.kml"
)
ONEBUILDING_SOURCE = (
    "Climate.OneBuilding.org (Lawrie and Crawley, Development of Global "
    "Typical Meteorological Years (TMYx))"
)
ONEBUILDING_LICENCE = (
    "No open licence is stated by the publisher. Its site is marked 'All Rights "
    "Reserved', disclaims liability for the data and asks users to cite it. "
    "Download each file from the publisher and follow its terms."
)
SNAPSHOT_SOURCE = "bundled snapshot"
_SNAPSHOTS = {"SWE": "onebuilding_index_snapshot_swe.json"}

# File names look like SWE_VG_Goteborg.City.AP.025120_TMYx.2009-2023.zip.
_FILE_RE = re.compile(
    r"/(?P<country>[A-Z]{3})_(?P<region>[A-Z0-9]{1,3})_(?P<name>[^/]+?)"
    r"\.(?P<wmo>\d{6})_TMYx(?:\.(?P<start>\d{4})-(?P<end>\d{4}))?\.zip$"
)
_URL_RE = re.compile(r"https?://climate\.onebuilding\.org/[^\s<>\"']+?\.zip")
_COORD_RE = re.compile(
    r"<coordinates>\s*(-?[\d.]+)\s*,\s*(-?[\d.]+)(?:\s*,\s*(-?[\d.]+))?\s*</coordinates>"
)


@dataclass(frozen=True)
class TmyReference:
    """Link to one published TMYx EPW file.

    Attributes
    ----------
    id
        Archive file name without extension.
    name
        Station name as written in the file name.
    region, country
        Region code from the file name and ISO 3166-1 alpha-3 country code.
    wmo
        Station identifier from the file name (usually a WMO number).
    latitude, longitude, elevation_m
        OneBuilding's station position. Elevation is ``None`` when the index
        gives none.
    period
        Years the typical months were drawn from, e.g. ``"2009-2023"``, or
        ``None`` when the file name carries no period.
    url
        Download URL at OneBuilding.
    epw_file
        EPW file name inside the downloaded archive.
    source, licence
        Publisher and licence note; the publisher's own terms always apply.
    index_source
        Index the entry was read from: the index URL, or ``"bundled
        snapshot"`` for the offline fallback.
    """

    id: str
    name: str
    region: str
    country: str
    wmo: str
    latitude: float
    longitude: float
    elevation_m: Optional[float]
    period: Optional[str]
    url: str
    epw_file: str
    source: str
    licence: str
    index_source: str


def _reference(
    url: str,
    latitude: float,
    longitude: float,
    elevation: Optional[float],
    index_source: str,
) -> Optional[TmyReference]:
    """Build a reference from a TMYx URL and position, or ``None`` if not TMYx."""
    match = _FILE_RE.search(url)
    if match is None:
        return None
    file_id = url.rsplit("/", 1)[1][: -len(".zip")]
    start, end = match["start"], match["end"]
    return TmyReference(
        id=file_id,
        name=match["name"],
        region=match["region"],
        country=match["country"],
        wmo=match["wmo"],
        latitude=latitude,
        longitude=longitude,
        elevation_m=elevation,
        period=f"{start}-{end}" if start else None,
        url=url,
        epw_file=f"{file_id}.epw",
        source=ONEBUILDING_SOURCE,
        licence=ONEBUILDING_LICENCE,
        index_source=index_source,
    )


def parse_onebuilding_kml(text: str, index_source: str) -> list[TmyReference]:
    """Parse every TMYx file listed in a OneBuilding KML station index.

    Each ``<Placemark>`` describes one file: its download URL appears as text
    in the description and its position in ``<coordinates>`` (longitude,
    latitude, elevation). Placemarks without a TMYx URL or valid coordinates
    are skipped. The parser works on text so a malformed tag elsewhere in the
    file does not hide the remaining stations.

    Examples
    --------
    >>> kml = ('<Placemark><description>URL https://climate.onebuilding.org/'
    ...        'R/SWE_Sweden/SN_Skane/SWE_SN_Lund.Sol.026330_TMYx.2009-2023.zip'
    ...        '</description><coordinates>13.2,55.7,73</coordinates></Placemark>')
    >>> ref = parse_onebuilding_kml(kml, "test")[0]
    >>> (ref.wmo, ref.period, ref.latitude, ref.elevation_m)
    ('026330', '2009-2023', 55.7, 73.0)
    """
    refs = []
    for block in text.split("<Placemark")[1:]:
        url_match = _URL_RE.search(block)
        coord_match = _COORD_RE.search(block)
        if url_match is None or coord_match is None:
            continue
        lon, lat, alt = coord_match.groups()
        try:
            latitude, longitude = float(lat), float(lon)
            elevation = float(alt) if alt is not None else None
        except ValueError:
            continue
        if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
            continue
        ref = _reference(
            url_match.group(0), latitude, longitude, elevation, index_source
        )
        if ref is not None:
            refs.append(ref)
    return refs


def _snapshot(country: str) -> list[TmyReference]:
    """Return the bundled fallback rows for ``country`` or raise if none."""
    name = _SNAPSHOTS.get(country)
    if name is None:
        raise IngestionError(
            f"OneBuilding index unavailable and no bundled snapshot for {country}"
        )
    data = json.loads(
        files("smhi2epw").joinpath("data", name).read_text(encoding="utf-8")
    )
    refs = []
    for latitude, longitude, path in data["rows"]:
        ref = _reference(
            data["base_url"] + path, latitude, longitude, None, SNAPSHOT_SOURCE
        )
        if ref is not None:
            refs.append(ref)
    return refs


def _newest(refs: Iterable[TmyReference]) -> list[TmyReference]:
    """Keep one file per station: the latest dated period, else the undated file."""
    best: dict[tuple[str, str], TmyReference] = {}

    def rank(ref: TmyReference) -> tuple[int, int]:
        """Order by period end, then start; undated files rank lowest."""
        if ref.period is None:
            return (0, 0)
        start, end = (int(y) for y in ref.period.split("-"))
        return (end, start)

    for ref in refs:
        key = (ref.country, ref.wmo)
        if key not in best or rank(ref) > rank(best[key]):
            best[key] = ref
    return list(best.values())


def tmy_references(
    country: str = "SWE",
    *,
    client: Optional[CachedClient] = None,
    index_url: str = ONEBUILDING_EUROPE_INDEX,
    newest_only: bool = True,
    offline_fallback: bool = True,
) -> tuple[TmyReference, ...]:
    """Return links to OneBuilding TMYx files for one country.

    Parameters
    ----------
    country
        ISO 3166-1 alpha-3 code, e.g. ``"SWE"``, matched against file names.
    client
        Cache-aware transport. Pass one with ``cache_dir`` and ``cache_ttl``
        to avoid downloading the index on every call.
    index_url
        OneBuilding KML index to read. The default covers WMO Region 6
        (Europe); pass another region's index for countries outside Europe.
    newest_only
        Return one file per station, with the most recent period. ``False``
        returns every listed period.
    offline_fallback
        Use the bundled snapshot when the index cannot be fetched (only
        available for some countries). Fallback entries have
        ``index_source == "bundled snapshot"`` and a warning is logged.

    Returns
    -------
    tuple of TmyReference
        References sorted by WMO number, then period.

    Raises
    ------
    ValidationError
        If ``country`` is not a three-letter code.
    IngestionError
        If the index cannot be fetched and no fallback applies, or if the
        index lists no TMYx files for ``country``.
    """
    code = country.strip().upper()
    if not re.fullmatch(r"[A-Z]{3}", code):
        raise ValidationError("country must be an ISO 3166-1 alpha-3 code")
    client = client or CachedClient()
    try:
        refs = parse_onebuilding_kml(
            client.get_text(index_url, suffix="kml"), index_url
        )
        refs = [ref for ref in refs if ref.country == code]
        if not refs:
            raise IngestionError(f"no TMYx files for {code} in {index_url}")
    except IngestionError as exc:
        if not offline_fallback or code not in _SNAPSHOTS:
            raise
        log.warning(
            "using bundled OneBuilding snapshot for %s: %s",
            code,
            exc,
            extra={"epsm_event": "weather.tmy.snapshot_used"},
        )
        refs = _snapshot(code)
    if newest_only:
        refs = _newest(refs)
    return tuple(sorted(refs, key=lambda r: (r.wmo, r.period or "")))


def tmy_references_document(refs: Iterable[TmyReference], country: str) -> dict:
    """Return references as a versioned JSON-ready mapping."""
    items = [asdict(ref) for ref in refs]
    return {
        "schema": "smhi2epw.tmy-references",
        "version": 1,
        "country": country.upper(),
        "source": ONEBUILDING_SOURCE,
        "licence": ONEBUILDING_LICENCE,
        "note": (
            "Links only. smhi2epw does not download, copy or redistribute these "
            "files, and no entry is a recommended default."
        ),
        "references": items,
    }
