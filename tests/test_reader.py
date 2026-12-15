"""Offline tests for the public EPW reader."""

from __future__ import annotations

import csv
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from smhi2epw import read_epw
from smhi2epw.errors import ValidationError
from smhi2epw.export import build_header, expected_rows, write_epw
from smhi2epw.reader import EPW_COLUMNS


def _write_valid_epw(path: Path, year: int = 2021) -> Path:
    count = expected_rows(year)
    index = pd.date_range(f"{year}-01-01 01:00", periods=count, freq="h")
    angle = np.arange(count) * 2.0 * np.pi / 24.0
    dry = 10.0 + 5.0 * np.sin(angle)
    frame = pd.DataFrame(
        {
            "dry_bulb": dry,
            "dew_point": dry - 4.0,
            "relative_humidity": 70.0,
            "pressure": 101325.0,
            "etrh": 500.0,
            "etrn": 1367.0,
            "horizontal_ir": 300.0,
            "ghi": np.clip(500.0 * np.sin(angle), 0.0, None),
            "dni": np.clip(600.0 * np.sin(angle), 0.0, None),
            "dhi": np.clip(150.0 * np.sin(angle), 0.0, None),
            "wind_direction": 180.0,
            "wind_speed": 3.0,
            "sky_cover": 5.0,
        },
        index=index,
    )
    header = build_header(
        "Gothenburg", "VG", "SWE", "999999", 57.7156, 11.9924, 1.0, 3.0, year, 71420
    )
    write_epw(str(path), header, frame, year)
    return path


def test_read_epw_round_trip_and_metadata(tmp_path):
    path = _write_valid_epw(tmp_path / "weather.epw")
    weather = read_epw(path)

    assert tuple(weather.columns) == EPW_COLUMNS
    assert len(weather) == 8760
    assert weather.attrs["location"]["city"] == "Gothenburg"
    assert weather.attrs["location"]["latitude"] == pytest.approx(57.7156)
    assert len(weather.attrs["header"]) == 8
    assert weather.attrs["source_path"] == str(path)
    assert weather["opaque_sky_cover"].isna().all()


def test_read_epw_retains_missing_tokens_on_request(tmp_path):
    path = _write_valid_epw(tmp_path / "raw.epw")
    weather = read_epw(path, missing_as_nan=False)
    assert set(weather["opaque_sky_cover"]) == {99}


def test_read_epw_accepts_leap_and_composite_tmy_years(tmp_path):
    leap = read_epw(_write_valid_epw(tmp_path / "leap.epw", 2020))
    assert len(leap) == 8784

    path = _write_valid_epw(tmp_path / "composite.epw")
    rows = list(csv.reader(path.read_text(encoding="utf-8").splitlines()))
    representative_years = {month: 2000 + month for month in range(1, 13)}
    for row in rows[8:]:
        row[0] = str(representative_years[int(row[1])])
    path.write_text("\n".join(",".join(row) for row in rows) + "\n", encoding="utf-8")

    composite = read_epw(path)
    assert composite.groupby("month")["year"].nunique().eq(1).all()
    assert composite["year"].nunique() == 12


@pytest.mark.parametrize("minute", [0, 60])
def test_read_epw_accepts_consistent_hourly_minute_conventions(tmp_path, minute):
    path = _write_valid_epw(tmp_path / "minutes.epw")
    rows = list(csv.reader(path.read_text(encoding="utf-8").splitlines()))
    for row in rows[8:]:
        row[4] = str(minute)
    path.write_text("\n".join(",".join(row) for row in rows) + "\n", encoding="utf-8")

    assert read_epw(path)["minute"].eq(minute).all()


def test_read_epw_accepts_leap_composite_tmy_calendar(tmp_path):
    path = _write_valid_epw(tmp_path / "leap-composite.epw", 2020)
    rows = list(csv.reader(path.read_text(encoding="utf-8").splitlines()))
    for row in rows[8:]:
        month = int(row[1])
        row[0] = str(2004 if month == 2 else 2000 + month)
    path.write_text("\n".join(",".join(row) for row in rows) + "\n", encoding="utf-8")

    assert len(read_epw(path)) == 8784


@pytest.mark.parametrize(
    "column,value",
    [
        ("year", "2021.5"),
        ("month", "1.5"),
        ("day", "1.5"),
        ("hour", "1.5"),
        ("minute", "0.5"),
        ("year", "inf"),
    ],
)
def test_read_epw_rejects_noninteger_calendar_fields(tmp_path, column, value):
    path = _write_valid_epw(tmp_path / "fractional.epw")
    rows = list(csv.reader(path.read_text(encoding="utf-8").splitlines()))
    rows[8][EPW_COLUMNS.index(column)] = value
    path.write_text("\n".join(",".join(row) for row in rows) + "\n", encoding="utf-8")

    with pytest.raises(ValidationError, match=f"'{column}'.*finite integers"):
        read_epw(path)


@pytest.mark.parametrize("day", [29, 31])
def test_read_epw_rejects_impossible_representative_date(tmp_path, day):
    path = _write_valid_epw(tmp_path / "impossible.epw")
    rows = list(csv.reader(path.read_text(encoding="utf-8").splitlines()))
    february = next(row for row in rows[8:] if row[1] == "2")
    february[2] = str(day)
    path.write_text("\n".join(",".join(row) for row in rows) + "\n", encoding="utf-8")

    with pytest.raises(ValidationError, match="impossible calendar date"):
        read_epw(path)


@pytest.mark.parametrize("corruption", ["duplicate", "reordered", "missing"])
def test_read_epw_rejects_incomplete_ordered_calendar(tmp_path, corruption):
    path = _write_valid_epw(tmp_path / "sequence.epw")
    rows = list(csv.reader(path.read_text(encoding="utf-8").splitlines()))
    if corruption == "duplicate":
        rows[9] = rows[8].copy()
    elif corruption == "reordered":
        rows[8], rows[9] = rows[9], rows[8]
    else:
        # Keep cardinality valid while skipping one hour and appending a duplicate.
        rows.pop(9)
        rows.append(rows[-1].copy())
    path.write_text("\n".join(",".join(row) for row in rows) + "\n", encoding="utf-8")

    with pytest.raises(ValidationError, match="complete ordered hourly calendar"):
        read_epw(path)


@pytest.mark.parametrize("minute", [30, 60])
def test_read_epw_rejects_intermediate_or_mixed_minutes(tmp_path, minute):
    path = _write_valid_epw(tmp_path / "mixed-minutes.epw")
    rows = list(csv.reader(path.read_text(encoding="utf-8").splitlines()))
    rows[8][4] = "0"
    rows[9][4] = str(minute)
    path.write_text("\n".join(",".join(row) for row in rows) + "\n", encoding="utf-8")

    with pytest.raises(ValidationError, match="consistently be 0 or 60"):
        read_epw(path)


def test_read_epw_rejects_wrong_field_count(tmp_path):
    path = _write_valid_epw(tmp_path / "malformed.epw")
    lines = path.read_text(encoding="utf-8").splitlines()
    lines[8] = ",".join(lines[8].split(",")[:-1])
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    with pytest.raises(ValidationError, match="34 fields"):
        read_epw(path)


def test_read_epw_rejects_partial_file(tmp_path):
    path = _write_valid_epw(tmp_path / "partial.epw")
    lines = path.read_text(encoding="utf-8").splitlines()
    path.write_text("\n".join(lines[:-1]) + "\n", encoding="utf-8")
    with pytest.raises(ValidationError, match="8759 rows"):
        read_epw(path)


def test_read_epw_validation_can_be_disabled(tmp_path):
    path = _write_valid_epw(tmp_path / "range.epw")
    rows = list(csv.reader(path.read_text(encoding="utf-8").splitlines()))
    rows[8][6] = "85.0"
    path.write_text("\n".join(",".join(row) for row in rows) + "\n", encoding="utf-8")

    with pytest.raises(ValidationError, match="dry_bulb"):
        read_epw(path)
    assert read_epw(path, validate=False).iloc[0]["dry_bulb"] == 85.0


def test_read_epw_reports_invalid_location_header(tmp_path):
    path = _write_valid_epw(tmp_path / "location.epw")
    lines = path.read_text(encoding="utf-8").splitlines()
    lines[0] = "LOCATION,too,few,fields"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    with pytest.raises(ValidationError, match="LOCATION"):
        read_epw(path)


def test_read_epw_rejects_nonnumeric_weather_value(tmp_path):
    path = _write_valid_epw(tmp_path / "nonnumeric.epw")
    rows = list(csv.reader(path.read_text(encoding="utf-8").splitlines()))
    rows[8][6] = "not-a-temperature"
    path.write_text("\n".join(",".join(row) for row in rows) + "\n", encoding="utf-8")
    with pytest.raises(ValidationError, match="nonnumeric"):
        read_epw(path)


@pytest.mark.parametrize(
    "year,flag,count,weekday",
    [
        (2020, "Yes", 8784, "Wednesday"),
        (2021, "No", 8760, "Friday"),
        (2000, "Yes", 8784, "Saturday"),
        (2100, "No", 8760, "Friday"),
    ],
)
def test_actual_year_export_header_and_february_rows(
    tmp_path, year, flag, count, weekday
):
    path = _write_valid_epw(tmp_path / "weather.epw", year)
    lines = path.read_text().splitlines()
    assert lines[4] == f"HOLIDAYS/DAYLIGHT SAVINGS,{flag},0,0,0"
    assert lines[7] == f"DATA PERIODS,1,1,Data,{weekday},1/1/{year},12/31/{year}"
    assert len(lines) == 8 + count
    feb29 = [line for line in lines[8:] if line.split(",")[1:3] == ["2", "29"]]
    assert len(feb29) == (24 if flag == "Yes" else 0)


@pytest.mark.parametrize(
    "line_number,value,message",
    [
        (4, "HOLIDAYS/DAYLIGHT SAVINGS,No,0,0,0", "leap-day header"),
        (7, "DATA PERIODS,1,1,Data,Friday,1/1,12/31", "data-period header"),
    ],
)
def test_export_rejects_inconsistent_actual_year_headers(
    tmp_path, line_number, value, message, monkeypatch
):
    original = build_header

    def inconsistent_header(*args, **kwargs):
        header = original(*args, **kwargs)
        header[line_number] = value
        return header

    monkeypatch.setattr(
        __import__(__name__, fromlist=["build_header"]),
        "build_header",
        inconsistent_header,
    )
    path = tmp_path / "weather.epw"
    path.write_text("preserve existing artifact")
    with pytest.raises(ValidationError, match=message):
        _write_valid_epw(path, 2020)
    assert path.read_text() == "preserve existing artifact"


# Shared reader for the EPSM packages (Core, RC and the Database).

_GROUND = (
    "GROUND TEMPERATURES,2,.5,,,,-0.84,-1.66,-0.21,2.06,8.00,12.58,15.67,16.62,"
    "15.01,11.45,6.70,2.29,2,1.2,1800,850,2.17,0.71,1.01,2.21,6.19,9.78,12.65,"
    "14.20,13.87,11.85,8.57,5.10"
)


def _rewrite_header(path: Path, number: int, line: str) -> Path:
    lines = path.read_text(encoding="utf-8").splitlines()
    lines[number] = line
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _as_typical_year(path: Path) -> Path:
    """Give the file month-day data periods and per-month source years."""
    _rewrite_header(path, 7, "DATA PERIODS,1,1,Data,Sunday,1/ 1,12/31")
    rows = list(csv.reader(path.read_text(encoding="utf-8").splitlines()))
    for row in rows[8:]:
        row[0] = str(2000 + int(row[1]))
    path.write_text("\n".join(",".join(row) for row in rows) + "\n", encoding="utf-8")
    return path


def test_read_epw_header_parses_location_ground_and_periods(tmp_path):
    from smhi2epw import read_epw_header

    path = _rewrite_header(_write_valid_epw(tmp_path / "w.epw"), 3, _GROUND)
    header = read_epw_header(path)

    assert header.location.city == "Gothenburg"
    assert header.location.latitude == pytest.approx(57.7156)
    assert header.declared_year == 2021
    assert len(header.lines) == 8
    shallow, deep = header.ground_temperatures
    assert shallow.depth_m == 0.5
    assert shallow.conductivity_w_mk is None
    assert shallow.monthly_c[0] == pytest.approx(-0.84)
    assert len(shallow.monthly_c) == 12
    assert shallow.annual_mean_c == pytest.approx(sum(shallow.monthly_c) / 12)
    assert (deep.depth_m, deep.conductivity_w_mk, deep.density_kg_m3) == (
        2.0,
        1.2,
        1800,
    )
    assert header.data_periods[0].start == (1, 1, 2021)
    assert header.data_periods[0].records_per_hour == 1


def test_read_epw_header_reads_only_the_header(tmp_path):
    from smhi2epw import read_epw_header

    path = _write_valid_epw(tmp_path / "w.epw")
    lines = path.read_text(encoding="utf-8").splitlines()[:8] + ["not,data"]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert read_epw_header(path).ground_temperatures == ()


def test_typical_year_declares_no_year(tmp_path):
    from smhi2epw import read_epw_header

    path = _as_typical_year(_write_valid_epw(tmp_path / "tmy.epw"))
    header = read_epw_header(path)
    assert header.declared_year is None
    assert header.data_periods[0].start == (1, 1, None)


@pytest.mark.parametrize(
    "number,line,match",
    [
        (3, "GROUND TEMPERATURES,1,.5,,,,1,2,3", "GROUND TEMPERATURES"),
        (7, "DATA PERIODS,1,1,Data,Sunday,January,12/31", "DATA PERIODS"),
        (2, "COMMENTS 1,out of place", "TYPICAL/EXTREME"),
    ],
)
def test_read_epw_header_rejects_malformed_records(tmp_path, number, line, match):
    from smhi2epw import read_epw_header

    path = _rewrite_header(_write_valid_epw(tmp_path / "w.epw"), number, line)
    with pytest.raises(ValidationError, match=match):
        read_epw_header(path)


def test_read_epw_attaches_header_and_checksum_of_parsed_bytes(tmp_path):
    import hashlib

    from smhi2epw.reader import EPWHeader

    path = _write_valid_epw(tmp_path / "w.epw")
    weather = read_epw(path)
    assert weather.attrs["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert isinstance(weather.attrs["epw_header"], EPWHeader)
    assert weather.attrs["header"] == weather.attrs["epw_header"].lines
    assert weather.attrs["location"]["wmo_id"] == "999999"


def test_calendar_year_indexes_hour_starts(tmp_path):
    path = _write_valid_epw(tmp_path / "w.epw")
    weather = read_epw(path, calendar_year=2021)
    assert weather.index.name == "time"
    assert weather.index[0] == pd.Timestamp("2021-01-01 00:00")
    assert weather.index[-1] == pd.Timestamp("2021-12-31 23:00")
    assert weather["hour"].iloc[0] == 1
    assert read_epw(path).index[0] == 0


def test_calendar_year_places_typical_year_on_any_common_year(tmp_path):
    path = _as_typical_year(_write_valid_epw(tmp_path / "tmy.epw"))
    weather = read_epw(path, calendar_year=2023)
    assert weather.index[0] == pd.Timestamp("2023-01-01 00:00")
    assert weather["year"].nunique() == 12


@pytest.mark.parametrize("file_year,target", [(2021, 2024), (2020, 2023)])
def test_calendar_year_refuses_leap_mismatch(tmp_path, file_year, target):
    path = _write_valid_epw(tmp_path / "w.epw", file_year)
    with pytest.raises(ValidationError, match=f"{target} has"):
        read_epw(path, calendar_year=target)


def test_calendar_year_checks_order_even_without_validation(tmp_path):
    path = _write_valid_epw(tmp_path / "w.epw")
    rows = list(csv.reader(path.read_text(encoding="utf-8").splitlines()))
    rows[8], rows[9] = rows[9], rows[8]
    path.write_text("\n".join(",".join(row) for row in rows) + "\n", encoding="utf-8")
    with pytest.raises(ValidationError, match="hour by hour"):
        read_epw(path, validate=False, calendar_year=2021)


@pytest.mark.parametrize("missing_as_nan", [True, False])
def test_require_rejects_missing_sentinels(tmp_path, missing_as_nan):
    from smhi2epw.reader import ENERGYPLUS_REQUIRED_FIELDS

    path = _write_valid_epw(tmp_path / "w.epw")
    rows = list(csv.reader(path.read_text(encoding="utf-8").splitlines()))
    rows[20][EPW_COLUMNS.index("dni")] = "9999"
    path.write_text("\n".join(",".join(row) for row in rows) + "\n", encoding="utf-8")

    assert np.isnan(read_epw(path)["dni"].iloc[12])
    with pytest.raises(
        ValidationError, match="'dni' is missing on 1 data rows.*row 13"
    ):
        read_epw(
            path, missing_as_nan=missing_as_nan, require=ENERGYPLUS_REQUIRED_FIELDS
        )


def test_require_rejects_unknown_field_names(tmp_path):
    path = _write_valid_epw(tmp_path / "w.epw")
    with pytest.raises(ValueError, match="temp_air"):
        read_epw(path, require=["temp_air"])


def test_values_agree_with_pvlib_reader(tmp_path):
    """The reader RC used before agrees on the fields RC simulates with."""
    from pvlib.iotools import read_epw as pvlib_read_epw

    path = _write_valid_epw(tmp_path / "w.epw")
    ours = read_epw(path, calendar_year=2021)
    theirs, metadata = pvlib_read_epw(path, coerce_year=2021)
    for our_name, their_name in [
        ("dry_bulb", "temp_air"),
        ("ghi", "ghi"),
        ("dni", "dni"),
        ("dhi", "dhi"),
        ("wind_speed", "wind_speed"),
    ]:
        np.testing.assert_allclose(ours[our_name], theirs[their_name])
    assert ours.attrs["location"]["latitude"] == metadata["latitude"]


def test_importing_the_reader_skips_heavy_modules():
    import subprocess
    import sys

    code = (
        "import sys; from smhi2epw import read_epw, read_epw_header; "
        "print(sorted(m for m in ('pvlib', 'requests') if m in sys.modules))"
    )
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    assert result.stdout.strip() == "[]"


def test_read_epw_from_an_open_text_stream_matches_the_path(tmp_path: Path) -> None:
    import hashlib
    import io

    path = _write_valid_epw(tmp_path / "weather.epw")
    from_path = read_epw(path, calendar_year=2021)
    text = path.read_text(encoding="utf-8")
    stream = io.StringIO(text)
    from_stream = read_epw(stream, calendar_year=2021)
    pd.testing.assert_frame_equal(from_stream, from_path)
    assert from_stream.attrs["sha256"] == from_path.attrs["sha256"]
    assert from_stream.attrs["sha256"] == hashlib.sha256(text.encode()).hexdigest()
    assert from_stream.attrs["source_path"] is None
    assert not stream.closed
    with pytest.raises(TypeError, match="text stream"):
        read_epw(io.BytesIO(text.encode()))


def test_top_level_is_the_short_list():
    import smhi2epw

    assert set(smhi2epw.__all__) == {
        "EPWConfig",
        "Smhi2EpwError",
        "WeatherFile",
        "WeatherLibrary",
        "__version__",
        "compile_amy_batch",
        "compile_epw",
        "compile_tmy",
        "get_weather",
        "list_stations",
        "morph_epw",
        "read_epw",
        "read_epw_header",
    }
    assert all(hasattr(smhi2epw, name) for name in smhi2epw.__all__)
    assert not hasattr(smhi2epw, "MorphConfig")
