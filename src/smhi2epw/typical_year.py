# File: src/smhi2epw/typical_year.py
# Purpose: Build a typical year from several actual years with the ISO 15927-4 method.
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 smhi2epw contributors
# License: See LICENSE at the project root.
"""Build a typical meteorological year (TMY) from several actual years.

The method follows ISO 15927-4:2005, *Hourly data for assessing the annual
energy use for heating and cooling*. For each calendar month it picks the one
actual month, out of all the years supplied, whose daily air temperature,
global horizontal irradiance and relative humidity are distributed most like
the whole record. Wind speed breaks the final choice. The twelve picked months
are joined into one year and the hours either side of each join are smoothed.

The inputs are complete actual-year (AMY) EPW files for one location, such as
those written by :func:`smhi2epw.compile_epw`. Nothing is downloaded here.

Steps, for each calendar month ``m`` and each primary parameter ``p``
(dry-bulb temperature, global horizontal irradiance, relative humidity):

1. Take daily means of ``p`` for every day of month ``m`` in every year.
2. Long-term distribution: rank all ``N`` daily means of month ``m`` from all
   years together; a value ``x`` has ``Phi(x) = K(x) / (N + 1)``, where
   ``K(x)`` is the number of daily means not greater than ``x``.
3. Single-month distribution: rank the ``n`` daily means of month ``m`` in
   year ``y``; the ``k``-th smallest has ``F = k / (n + 1)``.
4. Finkelstein-Schafer statistic: ``FS(p, y, m) = sum |F - Phi|`` over the
   days of that month.
5. Rank the years by ``FS`` for each parameter (smallest first) and add the
   three ranks.
6. Of the three years with the lowest total rank, choose the one whose mean
   wind speed for month ``m`` is closest to the mean over all years.

Joining: where two consecutive months come from different years, the
16 hours around the join (8 before, 8 after) of dry-bulb temperature, dew
point, relative humidity, pressure and wind speed are replaced by a straight
line between the hour before and the hour after that window. Solar fields,
wind direction, sky cover and the other fields are kept as observed. Because
dry bulb and dew point are interpolated with the same weights, dew point stays
at or below dry bulb.

February 29 is used in the statistics when a leap year is supplied, but the
typical year always has 8760 hours, so the leap day is not written.

Examples
--------
>>> from smhi2epw import compile_tmy
>>> paths = [f"goteborg_{year}.epw" for year in range(2010, 2024)]
>>> result = compile_tmy(paths, "goteborg_tmy.epw")  # doctest: +SKIP
>>> result.selection_table()  # doctest: +SKIP
"""

from __future__ import annotations

import csv
import hashlib
import io
import os
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Final

import numpy as np
import pandas as pd

from smhi2epw._logging import operation as logged_operation

from .errors import ValidationError
from .reader import EPW_COLUMNS, read_epw

METHOD: Final[str] = "ISO 15927-4:2005"
"""Name of the selection method recorded in the output file."""

PRIMARY_PARAMETERS: Final[tuple[str, ...]] = ("dry_bulb", "ghi", "relative_humidity")
"""EPW fields whose daily means decide which months are typical."""

SECONDARY_PARAMETER: Final[str] = "wind_speed"
"""EPW field whose monthly mean breaks the choice among the best candidates."""

SMOOTHING_HOURS: Final[int] = 8
"""Hours smoothed on each side of a join between months from different years."""

SMOOTHED_FIELDS: Final[tuple[str, ...]] = (
    "dry_bulb",
    "dew_point",
    "relative_humidity",
    "pressure",
    "wind_speed",
)
"""EPW fields interpolated across month joins."""

_CANDIDATES = 3
_FORMATS = {
    "dry_bulb": "{:.1f}",
    "dew_point": "{:.1f}",
    "relative_humidity": "{:.0f}",
    "pressure": "{:.0f}",
    "wind_speed": "{:.1f}",
}
_REQUIRED = PRIMARY_PARAMETERS + (SECONDARY_PARAMETER,) + SMOOTHED_FIELDS


@dataclass(frozen=True)
class MonthSelection:
    """How one calendar month of the typical year was chosen.

    Attributes
    ----------
    month : int
        Calendar month, 1 to 12.
    year : int
        Source year chosen for this month.
    candidates : tuple of int
        The three years with the lowest total rank, best first.
    fs : dict
        ``{parameter: {year: FS statistic}}`` for the primary parameters.
    total_rank : dict
        ``{year: summed rank}`` over the primary parameters.
    wind_deviation : dict
        ``{year: |monthly mean wind speed - long-term mean|}`` in m/s, for the
        candidates.
    """

    month: int
    year: int
    candidates: tuple[int, ...]
    fs: dict[str, dict[int, float]]
    total_rank: dict[int, float]
    wind_deviation: dict[int, float]


@dataclass(frozen=True)
class TmyResult:
    """A typical year written to disk, with the record of how it was built.

    Attributes
    ----------
    output_path : pathlib.Path
        The EPW written.
    sha256 : str
        SHA-256 digest of the written file.
    years : tuple of int
        Source years used, in ascending order.
    selection : tuple of MonthSelection
        One entry per calendar month.
    method : str
        Selection method, :data:`METHOD`.
    """

    output_path: Path
    sha256: str
    years: tuple[int, ...]
    selection: tuple[MonthSelection, ...]
    method: str = METHOD

    def __repr__(self) -> str:
        """Summarise the file, years and chosen months, and suggest next steps."""
        months = " ".join(f"{s.month}:{s.year}" for s in self.selection)
        return (
            f"TmyResult({self.output_path.name}, {self.method}, "
            f"years {self.years[0]}-{self.years[-1]}, months {months}). "
            "See .selection_table() or assess_tmy()."
        )

    def selection_table(self) -> pd.DataFrame:
        """Return the chosen year and its statistics for each month.

        Returns
        -------
        pandas.DataFrame
            Indexed by month, with the chosen ``year``, its ``FS`` value for
            each primary parameter, its ``total_rank``, its
            ``wind_deviation`` and the ``candidates`` considered.
        """
        rows = []
        for item in self.selection:
            row: dict[str, object] = {"month": item.month, "year": item.year}
            for parameter in PRIMARY_PARAMETERS:
                row[f"fs_{parameter}"] = item.fs[parameter][item.year]
            row["total_rank"] = item.total_rank[item.year]
            row["wind_deviation"] = item.wind_deviation[item.year]
            row["candidates"] = item.candidates
            rows.append(row)
        return pd.DataFrame(rows).set_index("month")


def _daily_means(frame: pd.DataFrame, column: str) -> pd.Series:
    """Daily means of one field, indexed by (month, day)."""
    return frame.groupby(["month", "day"])[column].mean()


def finkelstein_schafer(sample: np.ndarray, pooled: np.ndarray) -> float:
    """Return the Finkelstein-Schafer statistic of one month against all months.

    Parameters
    ----------
    sample
        Daily means for one calendar month of one year.
    pooled
        Daily means for the same calendar month of all years, including the
        sample's own year.

    Returns
    -------
    float
        ``sum |F(x_k) - Phi(x_k)|`` over the sample, where
        ``F(x_k) = k / (n + 1)`` for the ``k``-th smallest of ``n`` sample
        values and ``Phi(x) = K(x) / (N + 1)`` with ``K(x)`` the number of
        pooled values not greater than ``x``.

    Raises
    ------
    ValidationError
        If either array is empty or contains a nonfinite value.

    Examples
    --------
    >>> import numpy as np
    >>> from smhi2epw.typical_year import finkelstein_schafer
    >>> pooled = np.arange(1.0, 7.0)
    >>> round(finkelstein_schafer(np.array([1.0, 2.0]), pooled), 4)
    0.5714
    """
    sample = np.sort(np.asarray(sample, dtype=float))
    pooled = np.sort(np.asarray(pooled, dtype=float))
    if sample.size == 0 or pooled.size == 0:
        raise ValidationError("FS statistic needs at least one daily value")
    if not (np.isfinite(sample).all() and np.isfinite(pooled).all()):
        raise ValidationError("FS statistic needs finite daily values")
    n, total = sample.size, pooled.size
    single = np.arange(1, n + 1) / (n + 1)
    long_term = np.searchsorted(pooled, sample, side="right") / (total + 1)
    return float(np.abs(single - long_term).sum())


def _select_month(frames: dict[int, pd.DataFrame], month: int) -> MonthSelection:
    """Choose the typical source year for one calendar month."""
    fs: dict[str, dict[int, float]] = {}
    for parameter in PRIMARY_PARAMETERS:
        daily = {
            year: _daily_means(frame[frame["month"] == month], parameter).to_numpy()
            for year, frame in frames.items()
        }
        pooled = np.concatenate(list(daily.values()))
        fs[parameter] = {
            year: finkelstein_schafer(values, pooled) for year, values in daily.items()
        }
    ranks = pd.DataFrame(fs).rank(method="average")
    total = ranks.sum(axis=1)
    # Ties in total rank fall back to the earlier year, so results are repeatable.
    ordered = sorted(total.index, key=lambda year: (total[year], year))
    candidates = tuple(int(year) for year in ordered[:_CANDIDATES])

    wind = {
        year: float(frame.loc[frame["month"] == month, SECONDARY_PARAMETER].mean())
        for year, frame in frames.items()
    }
    long_term_wind = float(np.mean(list(wind.values())))
    deviation = {year: abs(wind[year] - long_term_wind) for year in candidates}
    chosen = min(candidates, key=lambda year: (deviation[year], candidates.index(year)))
    return MonthSelection(
        month=month,
        year=chosen,
        candidates=candidates,
        fs={p: {int(y): v for y, v in values.items()} for p, values in fs.items()},
        total_rank={int(y): float(total[y]) for y in total.index},
        wind_deviation=deviation,
    )


def _source_year(frame: pd.DataFrame, path: Path) -> int:
    """Return the single calendar year an AMY file covers."""
    declared = frame.attrs["epw_header"].declared_year
    years = frame["year"].unique()
    if len(years) != 1 or (declared is not None and declared != int(years[0])):
        raise ValidationError(
            f"'{path}' is not a single actual year; compile_tmy needs AMY files"
        )
    return int(years[0])


def _load_years(paths: Sequence[str | os.PathLike[str]]) -> dict[int, pd.DataFrame]:
    """Read and check the actual-year inputs, keyed by year."""
    frames: dict[int, pd.DataFrame] = {}
    for item in paths:
        path = Path(item)
        frame = read_epw(path, missing_as_nan=False, require=_REQUIRED)
        year = _source_year(frame, path)
        if year in frames:
            raise ValidationError(f"year {year} is supplied more than once")
        frames[year] = frame
    return dict(sorted(frames.items()))


def _check_location(frames: dict[int, pd.DataFrame], tolerance_deg: float) -> None:
    """Require all inputs to describe the same place."""
    latitudes = [frame.attrs["location"]["latitude"] for frame in frames.values()]
    longitudes = [frame.attrs["location"]["longitude"] for frame in frames.values()]
    spread = max(np.ptp(latitudes), np.ptp(longitudes))
    if spread > tolerance_deg:
        raise ValidationError(
            f"input locations differ by {spread:.3f} degrees, more than "
            f"location_tolerance_deg={tolerance_deg}"
        )


def _raw_rows(path: str) -> list[list[str]]:
    """Return the data rows of an EPW file as text fields, unchanged."""
    with open(path, encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.reader(handle))
    return rows[8:]


def _assemble(
    frames: dict[int, pd.DataFrame], selection: Sequence[MonthSelection]
) -> list[list[str]]:
    """Join the chosen months as text rows, without February 29."""
    rows: list[list[str]] = []
    for item in selection:
        frame = frames[item.year]
        raw = _raw_rows(frame.attrs["source_path"])
        mask = (frame["month"] == item.month) & ~(
            (frame["month"] == 2) & (frame["day"] == 29)
        )
        rows.extend(raw[i] for i in np.flatnonzero(mask.to_numpy()))
    return rows


def _smooth_joins(rows: list[list[str]], selection: Sequence[MonthSelection]) -> None:
    """Interpolate the smoothed fields across joins between different years."""
    month_of_row = [int(row[1]) for row in rows]
    starts = {m: month_of_row.index(m) for m in range(2, 13)}
    for previous, current in zip(selection[:-1], selection[1:]):
        if previous.year == current.year:
            continue
        join = starts[current.month]
        before = join - SMOOTHING_HOURS - 1
        after = join + SMOOTHING_HOURS
        span = after - before
        for field in SMOOTHED_FIELDS:
            column = EPW_COLUMNS.index(field)
            low, high = float(rows[before][column]), float(rows[after][column])
            for step in range(1, span):
                value = low + (high - low) * step / span
                rows[before + step][column] = _FORMATS[field].format(value)


def _header(
    frames: dict[int, pd.DataFrame], selection: Sequence[MonthSelection]
) -> list[str]:
    """Write the eight EPW header lines for the typical year."""
    first = next(iter(frames.values()))
    location = first.attrs["epw_header"].lines[0].split(",")
    location[4] = "SMHI-TMY"
    years = list(frames)
    try:
        producer = version("smhi2epw")
    except PackageNotFoundError:  # pragma: no cover - source tree without installation
        producer = "unknown"
    picks = "; ".join(
        f"{pd.Timestamp(2001, s.month, 1):%b}={s.year}" for s in selection
    )
    comments_1 = (
        f"COMMENTS 1,Typical year built by smhi2epw {producer} with the {METHOD} "
        f"method from actual years {years[0]}-{years[-1]} (n={len(years)}); {picks}"
    )
    return [
        ",".join(location),
        "DESIGN CONDITIONS,0",
        "TYPICAL/EXTREME PERIODS,0",
        "GROUND TEMPERATURES,0",
        "HOLIDAYS/DAYLIGHT SAVINGS,No,0,0,0",
        comments_1.replace("\n", " "),
        first.attrs["epw_header"].lines[6],
        "DATA PERIODS,1,1,Data,Sunday,1/1,12/31",
    ]


def _publish(text: str, output: Path, overwrite: bool) -> None:
    """Write ``text`` to ``output`` atomically, refusing to replace unless asked."""
    if not output.parent.exists():
        raise ValidationError(f"output directory does not exist: {output.parent}")
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            newline="\n",
            dir=output.parent,
            prefix=f".{output.name}.",
            delete=False,
        ) as handle:
            temporary = handle.name
            handle.write(text)
        if overwrite:
            os.replace(temporary, output)
        else:
            # A hard link publishes the complete file and fails if the name exists.
            os.link(temporary, output)
    except FileExistsError as exc:
        raise ValidationError(
            f"'{output}' exists; pass overwrite=True to replace it"
        ) from exc
    except OSError as exc:
        raise ValidationError(f"could not write EPW file '{output}': {exc}") from exc
    finally:
        if temporary and os.path.exists(temporary):
            os.unlink(temporary)


@logged_operation("weather.typical_year")
def compile_tmy(
    epw_paths: Sequence[str | os.PathLike[str]],
    output_path: str | os.PathLike[str],
    *,
    min_years: int = 10,
    location_tolerance_deg: float = 0.1,
    overwrite: bool = False,
) -> TmyResult:
    """Build a typical-year EPW from actual-year EPWs with ISO 15927-4.

    Parameters
    ----------
    epw_paths
        Complete actual-year EPW files for one location, one per year, for
        example from :func:`smhi2epw.compile_epw`. Order does not matter.
    output_path
        EPW file to write. Its directory must exist.
    min_years
        Fewest source years accepted. ISO 15927-4 asks for at least ten years
        of data; lower it only for teaching or tests.
    location_tolerance_deg
        Largest allowed spread of input latitudes or longitudes, in degrees.
    overwrite
        If ``False`` (default), refuse to replace an existing ``output_path``.

    Returns
    -------
    TmyResult
        The written path, its SHA-256, the source years and how each month was
        chosen.

    Raises
    ------
    ValidationError
        If fewer than ``min_years`` distinct years are supplied, an input is not
        a complete single actual year, a required field has a missing value,
        the locations differ, or the file cannot be written.

    Notes
    -----
    The selection steps and the smoothing of month joins are described in
    :mod:`smhi2epw.typical_year`. The output keeps each chosen month's source
    year in the EPW year column, declares a ``1/1`` to ``12/31`` data period
    without years, and lists the chosen year for each month in ``COMMENTS 1``.
    The second comment line of the first input, which carries the data
    attribution, is kept.

    Examples
    --------
    >>> from smhi2epw import compile_tmy
    >>> paths = [f"goteborg_{year}.epw" for year in range(2010, 2024)]
    >>> result = compile_tmy(paths, "goteborg_tmy.epw")  # doctest: +SKIP
    >>> result.selection_table()["year"]  # doctest: +SKIP
    """
    if min_years < 1:
        raise ValueError("min_years must be at least 1")
    output = Path(output_path)
    if output.exists() and not overwrite:
        raise ValidationError(f"'{output}' exists; pass overwrite=True to replace it")
    frames = _load_years(epw_paths)
    if len(frames) < min_years:
        raise ValidationError(
            f"{len(frames)} years supplied; at least {min_years} are needed"
        )
    _check_location(frames, location_tolerance_deg)

    selection = tuple(_select_month(frames, month) for month in range(1, 13))
    rows = _assemble(frames, selection)
    _smooth_joins(rows, selection)
    lines = _header(frames, selection)
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerows(rows)
    text = "\n".join(lines) + "\n" + buffer.getvalue()
    _publish(text, output, overwrite)

    # Read the result back so a malformed typical year is never reported as built.
    read_epw(output, require=_REQUIRED)
    return TmyResult(
        output_path=output,
        sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
        years=tuple(frames),
        selection=selection,
    )


def assess_tmy(
    tmy_path: str | os.PathLike[str],
    epw_paths: Sequence[str | os.PathLike[str]],
) -> pd.DataFrame:
    """Compare a typical year with the actual years it should represent.

    Parameters
    ----------
    tmy_path
        Typical-year EPW, from :func:`compile_tmy` or another source.
    epw_paths
        Actual-year EPWs for the same location.

    Returns
    -------
    pandas.DataFrame
        One row per month and parameter (dry bulb, GHI, relative humidity,
        wind speed) with the typical-year monthly mean ``tmy_mean``, the
        long-term mean ``record_mean``, the record's lowest and highest
        monthly means, the difference ``bias``, and ``fs``, the FS statistic
        of the typical month's daily means against all years. An ``fs`` close
        to the record's best is the aim; ``fs_record_median`` gives the median
        over the actual years for comparison.

    Raises
    ------
    ValidationError
        If any file is unreadable or lacks values for the compared fields.

    Examples
    --------
    >>> from smhi2epw.typical_year import assess_tmy
    >>> report = assess_tmy("goteborg_tmy.epw", paths)  # doctest: +SKIP
    >>> report.query("parameter == 'dry_bulb'")[["tmy_mean", "bias"]]  # doctest: +SKIP
    """
    parameters = PRIMARY_PARAMETERS + (SECONDARY_PARAMETER,)
    tmy = read_epw(tmy_path, require=parameters)
    frames = [read_epw(path, require=parameters) for path in epw_paths]
    if not frames:
        raise ValidationError("assess_tmy needs at least one actual year")
    rows = []
    for month in range(1, 13):
        for parameter in parameters:
            typical = tmy.loc[tmy["month"] == month, parameter]
            monthly = [f.loc[f["month"] == month, parameter].mean() for f in frames]
            daily = [
                _daily_means(f[f["month"] == month], parameter).to_numpy()
                for f in frames
            ]
            pooled = np.concatenate(daily)
            tmy_daily = _daily_means(tmy[tmy["month"] == month], parameter).to_numpy()
            record_fs = [finkelstein_schafer(values, pooled) for values in daily]
            rows.append(
                {
                    "month": month,
                    "parameter": parameter,
                    "tmy_mean": float(typical.mean()),
                    "record_mean": float(np.mean(monthly)),
                    "record_min": float(np.min(monthly)),
                    "record_max": float(np.max(monthly)),
                    "bias": float(typical.mean() - np.mean(monthly)),
                    "fs": finkelstein_schafer(tmy_daily, pooled),
                    "fs_record_best": float(np.min(record_fs)),
                    "fs_record_median": float(np.median(record_fs)),
                }
            )
    return pd.DataFrame(rows)
