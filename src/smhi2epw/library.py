# File: src/smhi2epw/library.py
# Purpose: Store each built weather file once and let every caller find it again.
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 smhi2epw contributors
# License: See LICENSE at the project root.
"""Shared weather library: build a weather file once, fetch it anywhere.

Building an EPW takes downloads, gap recovery and checks, and many simulations
reuse the same file. A :class:`WeatherLibrary` is a folder that keeps each
built file once, under its SHA-256, with a catalogue that maps requests
(location, year, recipe) to files. :func:`get_weather` looks a request up and
builds the file only when it is missing.

Layout::

    weather-library/
      index.sqlite            catalogue of requests, files and quality
      objects/ab/<sha256>/    weather.epw and weather.epw.json, never modified
      raw/smhi/               one shared cache of raw SMHI responses
      locks/                  one lock file per request while it is built

Keys
----
Request key
    Location, year and recipe, for example ``station:71420|2021|gap-type-rule-v1``.
    The catalogue maps it to a content key.
Content key
    SHA-256 of the EPW bytes. Downstream projects record it so a result can be
    traced to the exact file.

A recipe is a named, versioned fill setting (:data:`RECIPES`). Its version
changes only when the filling method changes, so code edits elsewhere do not
invalidate stored files. The exact smhi2epw version is kept in each file's
provenance.

Files whose year is not yet final in SMHI's quality control are stored as
``provisional``; :func:`get_weather` rebuilds them once the year is final.

Examples
--------
>>> from smhi2epw import WeatherLibrary, get_weather
>>> from smhi2epw.batch import WeatherLocation
>>> library = WeatherLibrary("weather-library", create=True)  # doctest: +SKIP
>>> place = WeatherLocation("gbg", station_id=71420)
>>> weather = get_weather(place, 2021, library=library)  # doctest: +SKIP
>>> weather.path, weather.sha256  # doctest: +SKIP
"""

from __future__ import annotations

import json
import math
import os
import shutil
import sqlite3
import tempfile
import time
import zipfile
from collections.abc import Iterable, Iterator, Mapping
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timezone
from hashlib import sha1
from pathlib import Path
from typing import Any, Callable, Final

from smhi2epw._logging import operation as logged_operation

from .batch import WeatherLocation
from .errors import Smhi2EpwError, ValidationError
from .io import file_sha256, read_json
from .reader import read_epw_header

FORMAT_VERSION: Final[int] = 1
"""Version of the library layout and catalogue schema."""

DEFAULT_RECIPE: Final[str] = "gap-type-rule-v1"
"""Recipe used when a caller asks for ``"default"``."""

LEGACY_RECIPE: Final[str] = "legacy-import"
"""Recipe recorded for EPWs imported with :meth:`WeatherLibrary.publish`."""

PROVISIONAL_MONTHS: Final[int] = 3
"""Months after a year ends during which its SMHI data may still change."""


@dataclass(frozen=True)
class Recipe:
    """A named, versioned way of building weather files.

    Attributes
    ----------
    name : str
        Recipe name, including its version suffix.
    description : str
        What the recipe does, in one sentence.
    compiler_options : mapping
        :class:`smhi2epw.EPWConfig` fields the recipe fixes.
    """

    name: str
    description: str
    compiler_options: Mapping[str, Any] = field(default_factory=dict)


RECIPES: Final[dict[str, Recipe]] = {
    "gap-type-rule-v1": Recipe(
        "gap-type-rule-v1",
        "Automatic mode: short gaps filled in time, general-weather gaps over 48 h "
        "and solar gaps over 3 h from ERA5, nearby stations for the rest.",
        {"weather_policy": "automatic"},
    ),
}
"""Recipes :func:`get_weather` can build, by name."""


@dataclass(frozen=True)
class WeatherFile:
    """One weather file in a library, or one written to a plain folder.

    Attributes
    ----------
    path : pathlib.Path
        The EPW file.
    sha256 : str
        SHA-256 of the EPW bytes (the content key).
    kind : str
        ``"AMY"`` or ``"TMY"``.
    location_key : str
        Location part of the request key.
    year : int or None
        Calendar year, or ``None`` for a typical year.
    recipe : str
        Recipe the file was built with.
    status : str
        ``"final"`` or ``"provisional"``.
    quality : dict
        Share of hours filled, hours from ERA5 and nearby stations, longest
        gap and affected variables, where the provenance records them.
    provenance : dict
        The ``weather.epw.json`` receipt.
    """

    path: Path
    sha256: str
    kind: str
    location_key: str
    year: int | None
    recipe: str
    status: str
    quality: dict[str, Any]
    provenance: dict[str, Any]

    def __repr__(self) -> str:
        """Show the request and content key without the full provenance."""
        return (
            f"WeatherFile({self.location_key}, {self.year}, {self.recipe}, "
            f"{self.status}, sha256={self.sha256[:12]}…, path={str(self.path)!r})"
        )


class LibraryMiss(Smhi2EpwError):
    """Raised in offline mode when a request is not in the library."""


def location_key(location: WeatherLocation) -> str:
    """Return the location part of a request key.

    Parameters
    ----------
    location
        Station, coordinates or both. Coordinates are rounded to three
        decimals (about 100 m).

    Returns
    -------
    str
        ``station:ID``, ``point:LAT,LON`` or ``station:ID@LAT,LON``.

    Examples
    --------
    >>> from smhi2epw.batch import WeatherLocation
    >>> from smhi2epw.library import location_key
    >>> location_key(WeatherLocation("gbg", station_id=71420))
    'station:71420'
    >>> location_key(WeatherLocation("p", latitude=57.70887, longitude=11.97456))
    'point:57.709,11.975'
    """
    point = None
    if location.latitude is not None and location.longitude is not None:
        point = f"{location.latitude:.3f},{location.longitude:.3f}"
    if location.station_id is not None:
        return f"station:{location.station_id}" + (f"@{point}" if point else "")
    if point is None:
        raise ValidationError("a location needs a station_id or both coordinates")
    return f"point:{point}"


def request_key(location: str, year: int | None, recipe: str) -> str:
    """Join the parts of a request key."""
    return f"{location}|{'' if year is None else year}|{recipe}"


def resolve_recipe(recipe: str) -> Recipe:
    """Return a buildable recipe by name; ``"default"`` means :data:`DEFAULT_RECIPE`."""
    name = DEFAULT_RECIPE if recipe == "default" else recipe
    try:
        return RECIPES[name]
    except KeyError:
        raise ValidationError(
            f"unknown recipe {recipe!r}; available: {sorted(RECIPES)}"
        ) from None


def is_provisional(year: int | None, today: date | None = None) -> bool:
    """Return whether SMHI may still revise data for ``year``.

    A year is provisional until :data:`PROVISIONAL_MONTHS` months after it
    ends. Typical years (``None``) are never provisional.
    """
    if year is None:
        return False
    today = today or date.today()
    months_since_end = (today.year - year - 1) * 12 + today.month
    return months_since_end <= PROVISIONAL_MONTHS


def _quality(provenance: Mapping[str, Any]) -> dict[str, Any]:
    """Summarise fill statistics from a compiler receipt, where present."""
    report = (provenance.get("result") or {}).get("report") or {}
    if not report:
        return {}

    def total(name: str) -> int:
        """Sum one per-variable hour count from the report."""
        return int(sum((report.get(name) or {}).values()))

    filled = {
        **(report.get("linear_filled_hours") or {}),
        **(report.get("cross_station_filled_hours") or {}),
        **(report.get("reanalysis_filled_hours") or {}),
    }
    return {
        "filled_fraction": float(report.get("total_interpolated_fraction", 0.0)),
        "reconstructed_fraction": float(
            report.get("required_reconstructed_fraction", 0.0)
        ),
        "era5_hours": total("reanalysis_filled_hours"),
        "nearby_station_hours": total("cross_station_filled_hours"),
        "longest_gap_hours": int(max((report.get("max_gap_hours") or {0: 0}).values())),
        "affected_variables": sorted(k for k, v in filled.items() if v),
        "classification": report.get("weather_classification"),
    }


_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS objects (
    sha256 TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    location_key TEXT NOT NULL,
    latitude REAL,
    longitude REAL,
    year INTEGER,
    recipe TEXT NOT NULL,
    status TEXT NOT NULL,
    producer_version TEXT,
    filled_fraction REAL,
    quality TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS requests (
    request_key TEXT PRIMARY KEY,
    sha256 TEXT NOT NULL REFERENCES objects(sha256),
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pins (
    sha256 TEXT NOT NULL REFERENCES objects(sha256),
    pin TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (sha256, pin)
);
"""


@contextmanager
def _exclusive(path: Path, timeout_s: float) -> Iterator[None]:
    """Hold an operating-system lock on ``path``, waiting up to ``timeout_s``.

    The lock is released when the block ends or the process dies, so a crashed
    build never leaves a stale lock behind.

    Raises
    ------
    TimeoutError
        If the lock is not acquired in time.
    """
    handle = open(path, "a+b")
    try:
        deadline = time.monotonic() + timeout_s
        while True:
            try:
                if os.name == "nt":  # pragma: no cover - exercised on Windows only
                    import msvcrt

                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)  # type: ignore[attr-defined]
                else:
                    import fcntl

                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"lock {path} held for over {timeout_s} s")
                time.sleep(0.2)
        yield
    finally:
        handle.close()


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in kilometres on a 6371 km sphere."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 6371.0 * math.asin(math.sqrt(a))


def _now() -> str:
    """Return the current UTC time as an ISO 8601 string, to the second."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class WeatherLibrary:
    """A folder of built weather files with a catalogue.

    Parameters
    ----------
    root
        Library folder.
    create
        If ``True``, create the folder layout when it does not exist. By
        default a missing library is an error, so a typo never starts an
        empty library.
    read_only
        Open for lookups only, for example an exported snapshot mounted
        read-only on a compute cluster. Publishing then fails.

    Raises
    ------
    ValidationError
        If the library does not exist (and ``create`` is false) or was made by
        an unsupported format version.
    """

    def __init__(
        self,
        root: str | os.PathLike[str],
        *,
        create: bool = False,
        read_only: bool = False,
    ) -> None:
        """Open, or with ``create`` start, the library at ``root``."""
        self.root = Path(root)
        self.read_only = read_only
        index = self.root / "index.sqlite"
        if not index.exists():
            if not create or read_only:
                raise ValidationError(
                    f"no weather library at '{self.root}'; pass create=True to start one"
                )
            for folder in ("objects", "raw/smhi", "locks"):
                (self.root / folder).mkdir(parents=True, exist_ok=True)
            with self._connect() as db:
                db.executescript(_SCHEMA)
                db.execute(
                    "INSERT OR IGNORE INTO meta VALUES ('format_version', ?)",
                    (str(FORMAT_VERSION),),
                )
        with self._connect() as db:
            row = db.execute(
                "SELECT value FROM meta WHERE key = 'format_version'"
            ).fetchone()
        if row is None or int(row[0]) != FORMAT_VERSION:
            raise ValidationError(
                f"weather library '{self.root}' has format version "
                f"{row[0] if row else 'unknown'}; this smhi2epw reads {FORMAT_VERSION}"
            )

    def __repr__(self) -> str:
        """Show the folder and the number of stored files."""
        with self._connect() as db:
            count = db.execute("SELECT COUNT(*) FROM objects").fetchone()[0]
        mode = ", read-only" if self.read_only else ""
        return f"WeatherLibrary('{self.root}', {count} files{mode}). Try .search()."

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        """Open the catalogue for one transaction."""
        index = self.root / "index.sqlite"
        uri = f"file:{index}?mode=ro" if self.read_only else f"file:{index}"
        with closing(sqlite3.connect(uri, uri=True, timeout=30)) as db:
            db.execute("PRAGMA foreign_keys = ON")
            with db:
                yield db

    @property
    def raw_cache(self) -> Path:
        """Shared cache folder for raw SMHI responses."""
        return self.root / "raw" / "smhi"

    def _object_dir(self, digest: str) -> Path:
        """Folder that holds one stored file and its receipt."""
        return self.root / "objects" / digest[:2] / digest

    def _entry(self, row: sqlite3.Row | tuple) -> WeatherFile:
        """Load one catalogue row and check the stored file's checksum."""
        digest, kind, loc, year, recipe, status, quality = row
        folder = self._object_dir(digest)
        path = folder / "weather.epw"
        if not path.is_file():
            raise ValidationError(f"library file for {digest} is missing: {path}")
        if file_sha256(path) != digest:
            raise ValidationError(f"library file {path} does not match its checksum")
        receipt = folder / "weather.epw.json"
        provenance = read_json(receipt) if receipt.is_file() else {}
        return WeatherFile(
            path=path,
            sha256=digest,
            kind=kind,
            location_key=loc,
            year=year,
            recipe=recipe,
            status=status,
            quality=json.loads(quality),
            provenance=provenance if isinstance(provenance, dict) else {},
        )

    _COLUMNS = "o.sha256, o.kind, o.location_key, o.year, o.recipe, o.status, o.quality"

    def lookup(
        self, location: WeatherLocation | str, year: int | None, recipe: str = "default"
    ) -> WeatherFile | None:
        """Return the file stored for a request, or ``None``.

        Parameters
        ----------
        location
            A :class:`WeatherLocation` or a location key.
        year
            Calendar year, or ``None`` for a typical year.
        recipe
            Recipe name; ``"default"`` means :data:`DEFAULT_RECIPE`.

        Raises
        ------
        ValidationError
            If the stored file is missing or no longer matches its checksum.
        """
        key = request_key(_key_of(location), year, _recipe_name(recipe))
        with self._connect() as db:
            row = db.execute(
                f"SELECT {self._COLUMNS} FROM requests r JOIN objects o "
                "USING (sha256) WHERE r.request_key = ?",
                (key,),
            ).fetchone()
        return None if row is None else self._entry(row)

    def publish(
        self,
        epw_path: str | os.PathLike[str],
        *,
        location: WeatherLocation | str,
        year: int | None,
        recipe: str = LEGACY_RECIPE,
        kind: str | None = None,
        provenance: Mapping[str, Any] | str | os.PathLike[str] | None = None,
        status: str | None = None,
    ) -> WeatherFile:
        """Add an existing EPW and its provenance, and point the request at it.

        Parameters
        ----------
        epw_path
            EPW file to copy into the library. The original is left in place.
        location, year, recipe
            The request this file answers. Files built elsewhere are recorded
            under :data:`LEGACY_RECIPE` unless a recipe is named.
        kind
            ``"AMY"`` or ``"TMY"``; by default ``"TMY"`` when ``year`` is
            ``None``.
        provenance
            Receipt as a mapping or a JSON path. Defaults to ``epw_path +
            ".json"`` when that file exists.
        status
            ``"final"`` or ``"provisional"``; by default decided from ``year``.

        Returns
        -------
        WeatherFile
            The stored entry.

        Raises
        ------
        ValidationError
            If the library is read-only or the file is not a valid EPW header.
        """
        if self.read_only:
            raise ValidationError("this weather library is open read-only")
        source = Path(epw_path)
        header = read_epw_header(source)
        loaded: object
        if provenance is None:
            sidecar = Path(str(source) + ".json")
            loaded = read_json(sidecar) if sidecar.is_file() else {}
        elif isinstance(provenance, Mapping):
            loaded = provenance
        else:
            loaded = read_json(Path(provenance))
        if not isinstance(loaded, Mapping):
            raise ValidationError("provenance must be a JSON object")
        receipt = dict(loaded)
        kind = kind or ("TMY" if year is None else "AMY")
        status = status or ("provisional" if is_provisional(year) else "final")
        if status not in {"final", "provisional"}:
            raise ValidationError("status must be 'final' or 'provisional'")
        digest = file_sha256(source)
        loc = _key_of(location)
        quality = _quality(receipt)
        receipt["library"] = {
            "format_version": FORMAT_VERSION,
            "request_key": request_key(loc, year, recipe),
            "recipe": recipe,
            "kind": kind,
            "status": status,
            "quality": quality,
            "published_at": _now(),
        }

        folder = self._object_dir(digest)
        if not folder.exists():
            folder.parent.mkdir(parents=True, exist_ok=True)
            staging = Path(tempfile.mkdtemp(prefix=f".{digest}.", dir=folder.parent))
            try:
                shutil.copyfile(source, staging / "weather.epw")
                if file_sha256(staging / "weather.epw") != digest:
                    raise ValidationError(f"'{source}' changed while it was copied")
                (staging / "weather.epw.json").write_text(
                    json.dumps(receipt, indent=2, default=str, allow_nan=False) + "\n",
                    encoding="utf-8",
                )
                try:
                    os.rename(staging, folder)
                except OSError:
                    if not folder.exists():
                        raise
                    # Another writer stored identical bytes first.
            finally:
                shutil.rmtree(staging, ignore_errors=True)

        with self._connect() as db:
            db.execute(
                "INSERT OR IGNORE INTO objects VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    digest,
                    kind,
                    loc,
                    header.location.latitude,
                    header.location.longitude,
                    year,
                    recipe,
                    status,
                    receipt.get("package_version"),
                    quality.get("filled_fraction"),
                    json.dumps(quality),
                    _now(),
                ),
            )
            db.execute(
                "INSERT OR REPLACE INTO requests VALUES (?,?,?)",
                (request_key(loc, year, recipe), digest, _now()),
            )
        entry = self.lookup(loc, year, recipe)
        assert entry is not None
        return entry

    def pin(self, sha256: str, label: str) -> None:
        """Record that a release or project uses a file.

        Raises
        ------
        ValidationError
            If the file is not in the library or the library is read-only.
        """
        if self.read_only:
            raise ValidationError("this weather library is open read-only")
        with self._connect() as db:
            if (
                db.execute(
                    "SELECT 1 FROM objects WHERE sha256 = ?", (sha256,)
                ).fetchone()
                is None
            ):
                raise ValidationError(f"no library file with sha256 {sha256}")
            db.execute(
                "INSERT OR IGNORE INTO pins VALUES (?,?,?)", (sha256, label, _now())
            )

    def pins(self, sha256: str) -> list[str]:
        """Return the labels pinned to a file."""
        with self._connect() as db:
            rows = db.execute(
                "SELECT pin FROM pins WHERE sha256 = ? ORDER BY pin", (sha256,)
            )
            return [row[0] for row in rows]

    def search(
        self,
        *,
        location: WeatherLocation | str | None = None,
        year: int | None = None,
        recipe: str | None = None,
        kind: str | None = None,
        status: str | None = None,
        max_filled_fraction: float | None = None,
        near: tuple[float, float] | None = None,
        within_km: float = 25.0,
    ) -> list[WeatherFile]:
        """Find stored files that answer current requests.

        Parameters
        ----------
        location
            Exact location key or :class:`WeatherLocation`.
        year, recipe, kind, status
            Exact matches.
        max_filled_fraction
            Keep files with at most this share of filled hours.
        near, within_km
            Keep files within ``within_km`` kilometres of ``(lat, lon)``.

        Returns
        -------
        list of WeatherFile
            Ordered by location, year and recipe.
        """
        clauses: list[str] = []
        values: list[object] = []
        for column, value in (
            ("o.location_key", None if location is None else _key_of(location)),
            ("o.year", year),
            ("o.recipe", None if recipe is None else _recipe_name(recipe)),
            ("o.kind", kind),
            ("o.status", status),
        ):
            if value is not None:
                clauses.append(f"{column} = ?")
                values.append(value)
        if max_filled_fraction is not None:
            clauses.append("o.filled_fraction <= ?")
            values.append(max_filled_fraction)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._connect() as db:
            rows = db.execute(
                f"SELECT DISTINCT {self._COLUMNS}, o.latitude, o.longitude "
                f"FROM requests r JOIN objects o USING (sha256) {where} "
                "ORDER BY o.location_key, o.year, o.recipe",
                values,
            ).fetchall()
        if near is not None:
            rows = [
                r
                for r in rows
                if r[7] is not None
                and _haversine_km(near[0], near[1], r[7], r[8]) <= within_km
            ]
        return [self._entry(row[:7]) for row in rows]

    def export(
        self, entries: Iterable[WeatherFile], zip_path: str | os.PathLike[str]
    ) -> Path:
        """Write selected files to a zip snapshot that opens as a library.

        The zip holds ``index.sqlite`` (only the selected files and their
        requests), the ``objects/`` folders and ``manifest.json`` listing each
        file's request keys and SHA-256. Unzipped or mounted, it opens with
        ``WeatherLibrary(path, read_only=True)``.

        Raises
        ------
        ValidationError
            If ``zip_path`` exists or a selected file is not in this library.
        """
        target = Path(zip_path)
        if target.exists():
            raise ValidationError(f"'{target}' exists; choose a new snapshot name")
        chosen = {entry.sha256 for entry in entries}
        with tempfile.TemporaryDirectory(dir=target.parent) as folder:
            index = Path(folder) / "index.sqlite"
            with self._connect() as source, closing(sqlite3.connect(index)) as copy:
                copy.executescript(_SCHEMA)
                copy.execute(
                    "INSERT INTO meta VALUES ('format_version', ?)",
                    (str(FORMAT_VERSION),),
                )
                manifest = []
                for digest in sorted(chosen):
                    obj = source.execute(
                        "SELECT * FROM objects WHERE sha256 = ?", (digest,)
                    ).fetchone()
                    if obj is None:
                        raise ValidationError(f"no library file with sha256 {digest}")
                    copy.execute(
                        f"INSERT INTO objects VALUES ({','.join('?' * len(obj))})", obj
                    )
                    keys = source.execute(
                        "SELECT * FROM requests WHERE sha256 = ?", (digest,)
                    ).fetchall()
                    copy.executemany("INSERT INTO requests VALUES (?,?,?)", keys)
                    manifest.append(
                        {"sha256": digest, "request_keys": [k[0] for k in keys]}
                    )
                copy.commit()
            staged = Path(folder) / "snapshot.zip"
            with zipfile.ZipFile(staged, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.write(index, "index.sqlite")
                for digest in sorted(chosen):
                    for name in ("weather.epw", "weather.epw.json"):
                        path = self._object_dir(digest) / name
                        if path.is_file():
                            archive.write(path, f"objects/{digest[:2]}/{digest}/{name}")
                archive.writestr(
                    "manifest.json",
                    json.dumps(
                        {
                            "format_version": FORMAT_VERSION,
                            "created_at": _now(),
                            "files": manifest,
                        },
                        indent=2,
                    ),
                )
            os.link(staged, target)
        return target


def _key_of(location: WeatherLocation | str) -> str:
    """Accept a location or an existing location key."""
    return location if isinstance(location, str) else location_key(location)


def _recipe_name(recipe: str) -> str:
    """Resolve ``"default"`` without requiring the recipe to be buildable."""
    return DEFAULT_RECIPE if recipe == "default" else recipe


def _build(
    location: WeatherLocation,
    year: int,
    recipe: Recipe,
    output: Path,
    cache_dir: Path | None,
) -> None:
    """Compile one AMY into ``output`` with the recipe's settings."""
    from .batch import _compile_baseline
    from .compiler import EPWConfig

    fields = asdict(location)
    fields.pop("name")
    fields["city"] = location.city or location.name
    config = EPWConfig(
        year=year,
        output_path=str(output),
        provenance_path=str(output) + ".json",
        cache_dir=None if cache_dir is None else str(cache_dir),
        **fields,
        **dict(recipe.compiler_options),
    )
    _compile_baseline(config)


Builder = Callable[[WeatherLocation, int, Recipe, Path, "Path | None"], None]


@logged_operation("weather.library")
def get_weather(
    location: WeatherLocation,
    year: int,
    recipe: str = "default",
    *,
    mode: str = "library",
    library: WeatherLibrary | str | os.PathLike[str] | None = None,
    output_dir: str | os.PathLike[str] | None = None,
    lock_timeout_s: float = 3600.0,
    _builder: Builder | None = None,
) -> WeatherFile:
    """Return a weather file for a request, building it at most once.

    Parameters
    ----------
    location
        Where, as a station, coordinates or both.
    year
        Completed calendar year.
    recipe
        Recipe name; ``"default"`` means :data:`DEFAULT_RECIPE`.
    mode
        ``"library"`` (default): look the request up and, on a miss, build it
        with the library's shared raw cache, publish it and return it.
        ``"local"``: build into ``output_dir`` only, as :func:`compile_epw`
        does. ``"offline"``: look up only and raise :class:`LibraryMiss` on a
        miss; nothing is downloaded.
    library
        The library, or its folder, for ``"library"`` and ``"offline"`` modes.
    output_dir
        Folder for ``"local"`` mode. It must exist; an existing file is not
        replaced.
    lock_timeout_s
        Longest wait for another process building the same request.

    Returns
    -------
    WeatherFile
        Path, SHA-256, provenance and quality of the file.

    Raises
    ------
    LibraryMiss
        In offline mode, when the request is not stored.
    ValidationError
        For an unknown mode or recipe, a missing library or output folder, or
        a stored file that fails its checksum.

    Notes
    -----
    Concurrent callers asking for the same request wait on one lock file, so
    the file is built once. A provisional file is rebuilt once its year is
    final; offline mode returns it as it is.
    """
    plan = resolve_recipe(recipe)
    loc = location_key(location)
    _builder = _builder or _build
    if mode == "local":
        if output_dir is None or not Path(output_dir).is_dir():
            raise ValidationError("local mode needs an existing output_dir")
        output = Path(output_dir) / f"{location.name}_{year}.epw"
        if output.exists():
            raise ValidationError(f"'{output}' exists; remove it or use library mode")
        _builder(location, year, plan, output, None)
        receipt = Path(str(output) + ".json")
        provenance = read_json(receipt) if receipt.is_file() else {}
        provenance = provenance if isinstance(provenance, dict) else {}
        return WeatherFile(
            path=output,
            sha256=file_sha256(output),
            kind="AMY",
            location_key=loc,
            year=year,
            recipe=plan.name,
            status="provisional" if is_provisional(year) else "final",
            quality=_quality(provenance),
            provenance=provenance,
        )
    if mode not in {"library", "offline"}:
        raise ValidationError("mode must be 'library', 'local' or 'offline'")
    if library is None:
        raise ValidationError(f"{mode} mode needs a library")
    store = (
        library
        if isinstance(library, WeatherLibrary)
        else WeatherLibrary(library, read_only=mode == "offline")
    )
    found = store.lookup(loc, year, plan.name)
    if mode == "offline":
        if found is None:
            raise LibraryMiss(
                f"{request_key(loc, year, plan.name)} is not in '{store.root}'"
            )
        return found
    if found is not None and not (
        found.status == "provisional" and not is_provisional(year)
    ):
        return found

    key = request_key(loc, year, plan.name)
    lock_path = store.root / "locks" / f"{sha1(key.encode()).hexdigest()}.lock"
    try:
        with _exclusive(lock_path, lock_timeout_s):
            # Another process may have built it while this one waited.
            found = store.lookup(loc, year, plan.name)
            if found is not None and not (
                found.status == "provisional" and not is_provisional(year)
            ):
                return found
            with tempfile.TemporaryDirectory(
                prefix=".build-", dir=store.root
            ) as folder:
                output = Path(folder) / f"{location.name}_{year}.epw"
                _builder(location, year, plan, output, store.raw_cache)
                return store.publish(output, location=loc, year=year, recipe=plan.name)
    except TimeoutError as exc:
        raise ValidationError(
            f"waited {lock_timeout_s} s for another build of {key}"
        ) from exc


__all__ = [
    "DEFAULT_RECIPE",
    "FORMAT_VERSION",
    "LEGACY_RECIPE",
    "LibraryMiss",
    "RECIPES",
    "Recipe",
    "WeatherFile",
    "WeatherLibrary",
    "get_weather",
    "location_key",
]
