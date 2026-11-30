# File: src/smhi2epw/tmy.py
# Purpose: Point to third-party typical-year weather files without hosting them.
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 smhi2epw contributors
# License: See LICENSE at the project root.
"""Reference list of third-party typical meteorological year (TMY) files.

smhi2epw compiles actual years from SMHI data and does not build typical
years. Many studies still need a typical-year baseline, so this module ships a
small list of links to published TMY files. The files are never downloaded,
copied or redistributed by smhi2epw: each entry names its publisher, its
download URL and a licence note, and users fetch the file from the publisher
under the publisher's terms.

Coordinates are the publisher's own: either the file's ``LOCATION`` header or
the publisher's station index, as stated per entry. They can differ from the
town a file is named after (often an airport), so do not substitute city
coordinates. Matching a site or SMHI station to a TMY file is left to the
caller.

Examples
--------
>>> refs = tmy_references()
>>> all(ref.url.startswith("https://") for ref in refs)
True
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from functools import lru_cache
from importlib.resources import files
from typing import Optional

TMY_SCHEMA = "smhi2epw.tmy-references"
TMY_VERSION = 1
_DATA_FILE = "tmy_references.json"


@dataclass(frozen=True)
class TmyReference:
    """Link to one published typical-year EPW file.

    Attributes
    ----------
    id
        Stable identifier: the archive file name without extension.
    name
        Location name as it appears in the published file name.
    region, country
        Region code from the file name and ISO 3166-1 alpha-3 country code.
    wmo
        Station identifier from the file (usually a WMO number).
    latitude, longitude, elevation_m
        Position as published by the file's publisher. Elevation is ``None``
        where only the publisher's station index was available.
    period
        Years the typical months were drawn from, e.g. ``"2009-2023"``.
    source
        Publisher of the file.
    url
        Download URL at the publisher.
    epw_file
        EPW file name inside the downloaded archive.
    licence
        Licence or terms note; the publisher's own terms always apply.
    coordinates_source
        ``"file_header"`` when the position was read from the EPW itself, or
        ``"onebuilding_index"`` when taken from the publisher's station index.
    """

    id: str
    name: str
    region: str
    country: str
    wmo: str
    latitude: Optional[float]
    longitude: Optional[float]
    elevation_m: Optional[float]
    period: str
    source: str
    url: str
    epw_file: str
    licence: str
    coordinates_source: Optional[str] = None


@lru_cache(maxsize=1)
def tmy_references_document() -> dict:
    """Return the bundled, versioned reference list as a JSON-ready mapping."""
    text = files("smhi2epw").joinpath("data", _DATA_FILE).read_text(encoding="utf-8")
    document = json.loads(text)
    if document.get("schema") != TMY_SCHEMA or document.get("version") != TMY_VERSION:
        raise RuntimeError("bundled TMY reference list has an unexpected schema")
    return document


def tmy_references(*, country: Optional[str] = None) -> tuple[TmyReference, ...]:
    """Return the bundled TMY references, optionally for one country.

    Parameters
    ----------
    country
        ISO 3166-1 alpha-3 code such as ``"SWE"``; ``None`` returns all.

    Returns
    -------
    tuple of TmyReference
        References in the bundled order.
    """
    document = tmy_references_document()
    refs = []
    for entry in document["references"]:
        ref = TmyReference(
            source=entry.get("source", document["source"]),
            licence=entry.get("licence", document["licence"]),
            **{k: v for k, v in entry.items() if k not in {"source", "licence"}},
        )
        if country is None or ref.country == country.upper():
            refs.append(ref)
    return tuple(refs)


def tmy_reference_dicts(*, country: Optional[str] = None) -> list[dict]:
    """Return :func:`tmy_references` as plain dictionaries."""
    return [asdict(ref) for ref in tmy_references(country=country)]
