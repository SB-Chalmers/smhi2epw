"""Read EnergyPlus Weather files into analysis-ready pandas data frames.

The compiler writes EPW files, but many teaching and quality-control workflows
start by reading an existing AMY or TMY.  This module provides a deliberately
small reader that preserves the EPW calendar fields, names all 35 columns, and
understands the field-specific missing-value sentinels defined by EnergyPlus.

It is also the one EPW reader for the EPSM packages. Core, RC and the Database
call :func:`read_epw` for hourly data and :func:`read_epw_header` for location,
ground temperatures and data periods, rather than keeping readers of their own.
"""

from __future__ import annotations

import csv
import hashlib
import io
import os
from calendar import isleap
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import IO, Final

import numpy as np
import pandas as pd

from smhi2epw._logging import operation as logged_operation

from .errors import ValidationError
from .export import _validate_header

EPW_COLUMNS: Final[tuple[str, ...]] = (
    "year",
    "month",
    "day",
    "hour",
    "minute",
    "data_source_and_uncertainty_flags",
    "dry_bulb",
    "dew_point",
    "relative_humidity",
    "pressure",
    "extraterrestrial_horizontal",
    "extraterrestrial_direct_normal",
    "horizontal_ir",
    "ghi",
    "dni",
    "dhi",
    "global_horizontal_illuminance",
    "direct_normal_illuminance",
    "diffuse_horizontal_illuminance",
    "zenith_luminance",
    "wind_direction",
    "wind_speed",
    "total_sky_cover",
    "opaque_sky_cover",
    "visibility",
    "ceiling_height",
    "present_weather_observation",
    "present_weather_codes",
    "precipitable_water",
    "aerosol_optical_depth",
    "snow_depth",
    "days_since_last_snowfall",
    "albedo",
    "liquid_precipitation_depth",
    "liquid_precipitation_quantity",
)
"""Canonical names of the 35 EPW data fields, in file order."""

_TEXT_COLUMNS = {
    "data_source_and_uncertainty_flags",
    "present_weather_codes",
}
_TEXT_MISSING_TOKENS = {"present_weather_codes": "999999999"}

_MISSING_TOKENS = {
    "dry_bulb": 99.9,
    "dew_point": 99.9,
    "relative_humidity": 999,
    "pressure": 999999,
    "extraterrestrial_horizontal": 9999,
    "extraterrestrial_direct_normal": 9999,
    "horizontal_ir": 9999,
    "ghi": 9999,
    "dni": 9999,
    "dhi": 9999,
    "global_horizontal_illuminance": 999999,
    "direct_normal_illuminance": 999999,
    "diffuse_horizontal_illuminance": 999999,
    "zenith_luminance": 9999,
    "wind_direction": 999,
    "wind_speed": 99.9,
    "total_sky_cover": 99,
    "opaque_sky_cover": 99,
    "visibility": 9999,
    "ceiling_height": 99999,
    "present_weather_observation": 9,
    "precipitable_water": 999,
    "aerosol_optical_depth": 0.999,
    "snow_depth": 999,
    "days_since_last_snowfall": 99,
    "albedo": 999,
    "liquid_precipitation_depth": 999,
    "liquid_precipitation_quantity": 99,
}


ENERGYPLUS_REQUIRED_FIELDS: Final[tuple[str, ...]] = (
    "dry_bulb",
    "dew_point",
    "relative_humidity",
    "pressure",
    "dni",
    "dhi",
    "wind_direction",
    "wind_speed",
)
"""Fields an EnergyPlus run needs without missing values.

Pass these to ``read_epw(..., require=ENERGYPLUS_REQUIRED_FIELDS)``. Other EPW
fields may stay missing because EnergyPlus treats their sentinels itself.
"""


@dataclass(frozen=True)
class EPWLocation:
    """Site metadata from the EPW ``LOCATION`` header line.

    Attributes
    ----------
    city, region, country, source, wmo_id : str
        Text identifiers as written in the file.
    latitude, longitude : float
        Site position in decimal degrees, north and east positive.
    time_zone : float
        Offset of local standard time from UTC, in hours.
    elevation : float
        Site elevation above sea level, in metres.
    """

    city: str
    region: str
    country: str
    source: str
    wmo_id: str
    latitude: float
    longitude: float
    time_zone: float
    elevation: float


@dataclass(frozen=True)
class GroundTemperatures:
    """Monthly undisturbed ground temperatures at one depth.

    Attributes
    ----------
    depth_m : float
        Depth below the surface, in metres.
    conductivity_w_mk, density_kg_m3, specific_heat_j_kgk : float or None
        Soil properties, or ``None`` where the file leaves them empty.
    monthly_c : tuple of float
        Twelve monthly mean temperatures, January first, in degrees Celsius.
    """

    depth_m: float
    conductivity_w_mk: float | None
    density_kg_m3: float | None
    specific_heat_j_kgk: float | None
    monthly_c: tuple[float, ...]

    @property
    def annual_mean_c(self) -> float:
        """Mean of the twelve monthly temperatures, in degrees Celsius."""
        return sum(self.monthly_c) / 12.0


@dataclass(frozen=True)
class DataPeriod:
    """One period from the EPW ``DATA PERIODS`` header line.

    Attributes
    ----------
    records_per_hour : int
        Number of data records per hour.
    name : str
        Period name, often ``Data``.
    start_weekday : str
        Weekday of the first day.
    start, end : tuple of (int, int, int or None)
        ``(month, day, year)``. The year is ``None`` when the file gives only
        month and day, as typical-year files do.
    """

    records_per_hour: int
    name: str
    start_weekday: str
    start: tuple[int, int, int | None]
    end: tuple[int, int, int | None]


@dataclass(frozen=True)
class EPWHeader:
    """The eight EPW header lines, with the fields other packages need parsed.

    Attributes
    ----------
    lines : tuple of str
        The header lines exactly as written in the file.
    location : EPWLocation
        Parsed ``LOCATION`` line.
    ground_temperatures : tuple of GroundTemperatures
        One entry per depth, shallowest first as the file lists them. Empty when
        the file gives none.
    data_periods : tuple of DataPeriod
        Parsed ``DATA PERIODS`` line.
    """

    lines: tuple[str, ...]
    location: EPWLocation
    ground_temperatures: tuple[GroundTemperatures, ...]
    data_periods: tuple[DataPeriod, ...]

    @property
    def declared_year(self) -> int | None:
        """The single calendar year the file declares, or ``None``.

        A file declares a year when it has one data period from 1 January to
        31 December with the same year on both dates, as actual-year (AMY)
        files written by this package do. Typical-year files return ``None``.
        """
        if len(self.data_periods) != 1:
            return None
        period = self.data_periods[0]
        start_month, start_day, start_year = period.start
        end_month, end_day, end_year = period.end
        if (
            (start_month, start_day) == (1, 1)
            and (end_month, end_day) == (12, 31)
            and start_year is not None
            and start_year == end_year
        ):
            return start_year
        return None


def _parse_location(line: str) -> EPWLocation:
    """Parse the first EPW header line into friendly location metadata.

    Parameters
    ----------
    line
        Comma-separated ``LOCATION`` record.

    Returns
    -------
    EPWLocation
        Text identifiers plus numeric latitude, longitude, UTC offset, and
        elevation.

    Raises
    ------
    ValidationError
        If field count, keyword, or numeric conversion is invalid.
    """
    fields = next(csv.reader([line]))
    if len(fields) != 10 or fields[0] != "LOCATION":
        raise ValidationError("EPW LOCATION header must contain exactly 10 fields")
    try:
        return EPWLocation(
            city=fields[1],
            region=fields[2],
            country=fields[3],
            source=fields[4],
            wmo_id=fields[5],
            latitude=float(fields[6]),
            longitude=float(fields[7]),
            time_zone=float(fields[8]),
            elevation=float(fields[9]),
        )
    except ValueError as exc:
        raise ValidationError(
            "EPW LOCATION header has invalid numeric metadata"
        ) from exc


def _optional_float(text: str) -> float | None:
    """Return ``None`` for an empty header field, otherwise its number."""
    text = text.strip()
    return None if text == "" else float(text)


def _parse_ground_temperatures(fields: list[str]) -> tuple[GroundTemperatures, ...]:
    """Parse the ``GROUND TEMPERATURES`` record into one entry per depth.

    Raises
    ------
    ValidationError
        If the depth count does not match the fields or a value is not numeric.
    """
    try:
        count = int(fields[1])
        if count < 0 or len(fields) < 2 + 16 * count:
            raise ValueError(f"{count} depths need {2 + 16 * count} fields")
        layers = []
        for number in range(count):
            block = fields[2 + 16 * number : 2 + 16 * (number + 1)]
            layers.append(
                GroundTemperatures(
                    depth_m=float(block[0]),
                    conductivity_w_mk=_optional_float(block[1]),
                    density_kg_m3=_optional_float(block[2]),
                    specific_heat_j_kgk=_optional_float(block[3]),
                    monthly_c=tuple(float(value) for value in block[4:16]),
                )
            )
    except (IndexError, ValueError) as exc:
        raise ValidationError(
            f"EPW GROUND TEMPERATURES header is invalid: {exc}"
        ) from exc
    return tuple(layers)


def _parse_period_date(text: str) -> tuple[int, int, int | None]:
    """Parse ``M/D`` or ``M/D/YYYY``, allowing spaces such as ``1/ 1``."""
    parts = [part.strip() for part in text.split("/")]
    if len(parts) not in {2, 3}:
        raise ValueError(f"'{text}' is not M/D or M/D/YYYY")
    year = int(parts[2]) if len(parts) == 3 else None
    return int(parts[0]), int(parts[1]), year


def _parse_data_periods(fields: list[str]) -> tuple[DataPeriod, ...]:
    """Parse the ``DATA PERIODS`` record.

    Raises
    ------
    ValidationError
        If the period count does not match the fields or a date is malformed.
    """
    try:
        count = int(fields[1])
        records_per_hour = int(fields[2])
        if count < 1 or len(fields) < 3 + 4 * count:
            raise ValueError(f"{count} periods need {3 + 4 * count} fields")
        periods = []
        for number in range(count):
            name, weekday, start, end = fields[3 + 4 * number : 3 + 4 * (number + 1)]
            periods.append(
                DataPeriod(
                    records_per_hour=records_per_hour,
                    name=name.strip(),
                    start_weekday=weekday.strip(),
                    start=_parse_period_date(start),
                    end=_parse_period_date(end),
                )
            )
    except (IndexError, ValueError) as exc:
        raise ValidationError(f"EPW DATA PERIODS header is invalid: {exc}") from exc
    return tuple(periods)


def _parse_header(lines: list[str], *, strict: bool = True) -> EPWHeader:
    """Parse the eight header lines of an EPW file.

    With ``strict`` the header keywords are checked and every parsed field must
    be well formed. Without it only ``LOCATION`` must parse; ground
    temperatures and data periods that do not parse are left empty.
    """
    if len(lines) < 8:
        raise ValidationError("EPW file contains fewer than eight header lines")
    lines = lines[:8]
    if strict:
        _validate_header(lines)
    records = list(csv.reader(lines))
    location = _parse_location(lines[0])
    try:
        ground = _parse_ground_temperatures(records[3])
    except ValidationError:
        if strict:
            raise
        ground = ()
    try:
        periods = _parse_data_periods(records[7])
    except ValidationError:
        if strict:
            raise
        periods = ()
    return EPWHeader(
        lines=tuple(lines),
        location=location,
        ground_temperatures=ground,
        data_periods=periods,
    )


def _read_source(source: Path) -> tuple[str, str]:
    """Read a file once and return its decoded text and SHA-256 digest."""
    try:
        content = source.read_bytes()
        text = content.decode("utf-8-sig")
    except (OSError, UnicodeError) as exc:
        raise ValidationError(f"could not read EPW file '{source}': {exc}") from exc
    return text, hashlib.sha256(content).hexdigest()


def read_epw_header(path: str | os.PathLike[str]) -> EPWHeader:
    """Read and parse only the eight header lines of an EPW file.

    Use this when a caller needs the location, ground temperatures or declared
    year without loading the 8760 hourly rows.

    Parameters
    ----------
    path
        Path to an EnergyPlus Weather file. Nothing is downloaded.

    Returns
    -------
    EPWHeader
        Original header lines, location, ground temperatures and data periods.

    Raises
    ------
    ValidationError
        If the file cannot be read, has fewer than eight header lines, a header
        keyword is out of place, or a parsed field is malformed.

    Examples
    --------
    >>> from smhi2epw import read_epw_header
    >>> header = read_epw_header("gothenburg_2023.epw")  # doctest: +SKIP
    >>> header.location.latitude  # doctest: +SKIP
    57.7156
    >>> header.declared_year  # doctest: +SKIP
    2023
    >>> header.ground_temperatures[0].monthly_c  # doctest: +SKIP
    """
    source = Path(path)
    lines: list[str] = []
    try:
        with source.open("r", encoding="utf-8-sig", newline="") as handle:
            for _ in range(8):
                line = handle.readline()
                if not line:
                    break
                lines.append(line.rstrip("\r\n"))
    except (OSError, UnicodeError) as exc:
        raise ValidationError(f"could not read EPW file '{source}': {exc}") from exc
    return _parse_header(lines)


def _align_to_year(frame: pd.DataFrame, year: int) -> pd.DatetimeIndex:
    """Return hour-start labels for ``year`` after checking the calendar matches.

    Raises
    ------
    ValidationError
        If the row count or the month, day and hour fields do not match every
        hour of ``year`` in order.
    """
    expected = pd.date_range(
        f"{year}-01-01", periods=8784 if isleap(year) else 8760, freq="h"
    )
    if len(frame) != len(expected):
        raise ValidationError(
            f"EPW data has {len(frame)} rows but {year} has {len(expected)} hours"
        )
    try:
        months = frame["month"].to_numpy(dtype=int)
        days = frame["day"].to_numpy(dtype=int)
        hours = frame["hour"].to_numpy(dtype=int)
    except (TypeError, ValueError) as exc:
        raise ValidationError("EPW calendar columns must contain integers") from exc
    if (
        not np.array_equal(months, expected.month.to_numpy())
        or not np.array_equal(days, expected.day.to_numpy())
        or not np.array_equal(hours, expected.hour.to_numpy() + 1)
    ):
        raise ValidationError(
            f"EPW calendar does not cover {year} hour by hour in order"
        )
    return pd.DatetimeIndex(expected, name="time")


def _check_required(frame: pd.DataFrame, required: tuple[str, ...]) -> None:
    """Fail on the first missing value in any required field."""
    for column in required:
        missing = frame[column].isna().to_numpy().nonzero()[0]
        if len(missing):
            raise ValidationError(
                f"EPW column '{column}' is missing on {len(missing)} data rows, "
                f"first on data row {int(missing[0]) + 1}"
            )


_DAYS_IN_MONTH = np.array([31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31])


def _validate_read_calendar(frame: pd.DataFrame) -> None:
    """Require possible dates and complete ordered hourly annual coverage.

    Each representative date must exist in its recorded year. Comparing the
    remaining calendar fields against a normalized year permits composite TMY
    years without permitting duplicated, skipped, or reordered hours. The two
    commonly used hourly minute conventions, zero and sixty, are accepted when
    one convention is used consistently throughout the file.
    """
    calendar_ranges = {
        "year": (1, 9999),
        "month": (1, 12),
        "day": (1, 31),
        "hour": (1, 24),
        "minute": (0, 60),
    }
    for column, (minimum, maximum) in calendar_ranges.items():
        values = frame[column].to_numpy(dtype=float)
        if not np.isfinite(values).all() or np.any(values != np.floor(values)):
            raise ValidationError(
                f"EPW calendar column '{column}' must contain finite integers"
            )
        if np.any(values < minimum) or np.any(values > maximum):
            raise ValidationError(
                f"EPW calendar column '{column}' contains values outside "
                f"[{minimum}, {maximum}]"
            )

    minutes = frame["minute"].to_numpy(dtype=int)
    if minutes[0] not in {0, 60} or not np.all(minutes == minutes[0]):
        raise ValidationError("EPW hourly minutes must consistently be 0 or 60")

    years = frame["year"].to_numpy(dtype=int)
    months = frame["month"].to_numpy(dtype=int)
    days = frame["day"].to_numpy(dtype=int)
    leap = (years % 4 == 0) & ((years % 100 != 0) | (years % 400 == 0))
    month_days = _DAYS_IN_MONTH[months - 1] + ((months == 2) & leap)
    impossible = np.flatnonzero(days > month_days)
    if len(impossible):
        number = int(impossible[0])
        raise ValidationError(
            f"EPW data row {number + 1} contains an impossible calendar date: "
            f"{years[number]:04d}-{months[number]:02d}-{days[number]:02d}"
        )

    reference_year = 2000 if len(frame) == 8784 else 2001
    expected = pd.date_range(f"{reference_year}-01-01", periods=len(frame), freq="h")
    hours = frame["hour"].to_numpy(dtype=int)
    if (
        not np.array_equal(months, expected.month.to_numpy())
        or not np.array_equal(days, expected.day.to_numpy())
        or not np.array_equal(hours, expected.hour.to_numpy() + 1)
    ):
        raise ValidationError(
            "EPW data must contain a complete ordered hourly calendar "
            "from January 1 through December 31"
        )


def _validate_read_frame(frame: pd.DataFrame) -> None:
    """Validate EPW row cardinality, calendar fields, and physical ranges.

    Missing sentinels must already be represented by ``NaN``. Missing optional
    fields are accepted, but every finite value must fall within its EPW range.
    Both 8760-row common years and 8784-row leap years are supported, including
    TMY files whose calendar-year column changes between representative months.
    """
    if len(frame) not in {8760, 8784}:
        raise ValidationError(f"EPW data has {len(frame)} rows; expected 8760 or 8784")
    _validate_read_calendar(frame)

    ranges = {
        "dry_bulb": (-70.0, 70.0),
        "dew_point": (-70.0, 70.0),
        "relative_humidity": (0.0, 110.0),
        "pressure": (31000.0, 120000.0),
        "horizontal_ir": (0.0, np.inf),
        "ghi": (0.0, np.inf),
        "dni": (0.0, np.inf),
        "dhi": (0.0, np.inf),
        "wind_direction": (0.0, 360.0),
        "wind_speed": (0.0, 40.0),
        "total_sky_cover": (0.0, 10.0),
        "opaque_sky_cover": (0.0, 10.0),
    }
    for column, (minimum, maximum) in ranges.items():
        values = frame[column].dropna().to_numpy(dtype=float)
        if not np.isfinite(values).all():
            raise ValidationError(f"EPW column '{column}' contains nonfinite data")
        if np.any(values < minimum) or np.any(values > maximum):
            raise ValidationError(
                f"EPW column '{column}' contains values outside [{minimum}, {maximum}]"
            )

    paired = frame[["dry_bulb", "dew_point"]].dropna()
    if np.any(paired["dew_point"].to_numpy() > paired["dry_bulb"].to_numpy() + 0.2):
        raise ValidationError("EPW dew point exceeds dry-bulb temperature")


def _numeric_column(column: str, values: tuple[str, ...], validate: bool) -> pd.Series:
    """Convert one EPW field as ``pd.to_numeric(errors="coerce")`` would.

    Whole numbers stay ``int64`` and anything else becomes ``float64``, the
    same dtypes ``to_numeric`` gives. Direct NumPy conversion covers clean
    columns; a column with an unparsable value takes the ``to_numeric`` route,
    so it is coerced (or reported) exactly as before.
    """
    for dtype in (np.int64, np.float64):
        try:
            return pd.Series(np.array(values, dtype=dtype))
        except (ValueError, OverflowError):
            continue
    converted = pd.to_numeric(pd.Series(values, dtype=object), errors="coerce")
    if validate and converted.isna().any():
        bad_rows = converted.isna().to_numpy().nonzero()[0]
        raise ValidationError(
            f"EPW column '{column}' contains a nonnumeric value on "
            f"data row {int(bad_rows[0]) + 1}"
        )
    return converted


@logged_operation("weather.inspect")
def read_epw(
    path: str | os.PathLike[str] | IO[str],
    *,
    validate: bool = True,
    missing_as_nan: bool = True,
    calendar_year: int | None = None,
    require: Iterable[str] = (),
) -> pd.DataFrame:
    """Read an AMY or TMY EPW file into a labelled data frame.

    Parameters
    ----------
    path
        Path to an EnergyPlus Weather file, or an open text stream holding one.
        A stream is read from its current position and left open, so a caller
        that already captured the file's text can parse exactly those bytes.
        Nothing is downloaded.
    validate
        If ``True``, require eight standard headers, 35 fields per row,
        8760 or 8784 ordered hourly data rows, possible integer calendar fields,
        consistent minutes of 0 or 60, and valid physical ranges.
    missing_as_nan
        If ``True``, replace each field's EnergyPlus missing sentinel with
        ``numpy.nan``.  Set this to ``False`` when inspecting the raw encoding.
    calendar_year
        If given, index the rows by the hours of this Gregorian year and fail
        unless the file's month, day and hour fields cover that year exactly.
        Use it to place a typical year on a simulation calendar. A 8760-row
        file cannot be placed on a leap year, nor 8784 rows on a common year;
        no rows are added, dropped or repeated.
    require
        Field names that must have no missing values, for example
        :data:`ENERGYPLUS_REQUIRED_FIELDS`. Missing means the field's
        EnergyPlus sentinel, whatever ``missing_as_nan`` is.

    Returns
    -------
    pandas.DataFrame
        The 35 EPW fields under :data:`EPW_COLUMNS`.  EPW calendar columns are
        always kept because TMY files may use different representative years
        for different months. Without ``calendar_year`` the index is a plain
        row number. With it, the index is a ``DatetimeIndex`` named ``time``
        holding the start of each hour in local standard time, so EPW hour 1
        on 1 January is labelled 00:00.

        ``frame.attrs`` holds:

        - ``"epw_header"``: the parsed :class:`EPWHeader`;
        - ``"header"``: the eight original header lines;
        - ``"location"``: the location fields as a ``dict``;
        - ``"sha256"``: the SHA-256 digest of the exact bytes parsed (for a
          stream, of the UTF-8 encoding of the text read);
        - ``"source_path"``: the path as given, or ``None`` for a stream.

    Raises
    ------
    ValidationError
        If the file cannot be decoded as a structurally valid EPW file, does not
        fit ``calendar_year``, or a required field has a missing value.
    ValueError
        If ``require`` names a field that is not in :data:`EPW_COLUMNS`.

    Notes
    -----
    EPW hours are numbered 1 through 24 and describe the interval ending at
    that hour.  Thus hour 1 represents 00:00--01:00 and hour 24 represents
    23:00--24:00 in local standard time.

    The digest in ``attrs["sha256"]`` is computed from the same bytes that were
    parsed, so a caller can record which file the values came from without
    opening it a second time.

    Examples
    --------
    >>> from smhi2epw import read_epw
    >>> from smhi2epw.reader import ENERGYPLUS_REQUIRED_FIELDS
    >>> weather = read_epw("gothenburg_2023.epw")  # doctest: +SKIP
    >>> weather[["dry_bulb", "ghi"]].describe()  # doctest: +SKIP
    >>> weather.attrs["location"]["city"]  # doctest: +SKIP
    'Gothenburg'

    Place a typical year on 2023 and require the simulation fields:

    >>> tmy = read_epw(
    ...     "stockholm_tmyx.epw",
    ...     calendar_year=2023,
    ...     require=ENERGYPLUS_REQUIRED_FIELDS,
    ... )  # doctest: +SKIP
    >>> tmy.loc["2023-07-01 12:00", "dry_bulb"]  # doctest: +SKIP
    """
    required = tuple(require)
    unknown = [name for name in required if name not in EPW_COLUMNS]
    if unknown:
        raise ValueError(f"unknown EPW field names in require: {unknown}")

    if hasattr(path, "read"):
        source = None
        try:
            text = path.read()
        except (OSError, UnicodeError) as exc:
            raise ValidationError(f"could not read EPW stream: {exc}") from exc
        if not isinstance(text, str):
            raise TypeError("read_epw needs a text stream, not a binary one")
        text = text.removeprefix("\ufeff")
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    else:
        source = Path(path)
        text, digest = _read_source(source)
    lines = text.splitlines()
    if len(lines) < 8:
        raise ValidationError("EPW file contains fewer than eight header lines")
    epw_header = _parse_header(lines, strict=validate)

    try:
        data_rows = list(csv.reader(io.StringIO("\n".join(lines[8:]))))
    except csv.Error as exc:
        raise ValidationError(
            f"could not read EPW {source or 'stream'}: {exc}"
        ) from exc
    data_rows = [row for row in data_rows if row]
    for number, row in enumerate(data_rows, start=9):
        if len(row) != len(EPW_COLUMNS):
            raise ValidationError(
                f"EPW line {number} has {len(row)} fields instead of 35"
            )

    fields = list(zip(*data_rows)) if data_rows else [()] * len(EPW_COLUMNS)
    columns: dict[str, object] = {}
    for column, values in zip(EPW_COLUMNS, fields):
        if column in _TEXT_COLUMNS:
            columns[column] = pd.array(values, dtype="string")
        else:
            columns[column] = _numeric_column(column, values, validate)
    frame = pd.DataFrame(columns, columns=EPW_COLUMNS)
    validation_frame = frame
    if missing_as_nan:
        for column, token in _MISSING_TOKENS.items():
            frame[column] = frame[column].mask(frame[column] == token)
        for column, text_token in _TEXT_MISSING_TOKENS.items():
            frame[column] = frame[column].mask(frame[column] == text_token)
    elif validate or required:
        validation_frame = frame.copy()
        for column, token in _MISSING_TOKENS.items():
            validation_frame[column] = validation_frame[column].mask(
                validation_frame[column] == token
            )

    if validate:
        _validate_read_frame(validation_frame)
    _check_required(validation_frame, required)
    if calendar_year is not None:
        frame.index = _align_to_year(frame, calendar_year)

    frame.attrs["epw_header"] = epw_header
    frame.attrs["header"] = epw_header.lines
    frame.attrs["location"] = asdict(epw_header.location)
    frame.attrs["sha256"] = digest
    frame.attrs["source_path"] = None if source is None else str(source)
    return frame
