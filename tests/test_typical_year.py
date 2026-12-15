"""Offline tests for ISO 15927-4 typical-year generation."""

from __future__ import annotations

import csv
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from smhi2epw import compile_tmy, read_epw, read_epw_header
from smhi2epw.errors import ValidationError
from smhi2epw.export import build_header, expected_rows, write_epw
from smhi2epw.reader import EPW_COLUMNS
from smhi2epw.typical_year import (
    SMOOTHED_FIELDS,
    SMOOTHING_HOURS,
    assess_tmy,
    finkelstein_schafer,
)


def _amy(
    folder: Path,
    year: int,
    *,
    offset: float = 0.0,
    wind: float = 4.0,
    latitude: float = 57.7156,
) -> Path:
    """Write a synthetic actual year whose climate is shifted by ``offset``."""
    count = expected_rows(year)
    index = pd.date_range(f"{year}-01-01 01:00", periods=count, freq="h")
    hour = np.arange(count) * 2.0 * np.pi / 24.0
    day = np.arange(count) // 24
    # Day-to-day variation gives each month a spread of daily means.
    weather = np.sin(day * 2.0 * np.pi / 9.0)
    season = -8.0 * np.cos(np.arange(count) * 2.0 * np.pi / count)
    dry = 6.0 + season + 3.0 * weather + offset + 2.0 * np.sin(hour)
    sun = np.clip(np.sin(hour), 0.0, None)
    frame = pd.DataFrame(
        {
            "dry_bulb": dry,
            "dew_point": dry - 4.0,
            "relative_humidity": np.clip(75.0 - 2.0 * offset + 5.0 * weather, 1, 100),
            "pressure": 101325.0,
            "etrh": 500.0,
            "etrn": 1367.0,
            "horizontal_ir": 300.0,
            "ghi": sun * (300.0 + 20.0 * offset + 50.0 * weather),
            "dni": sun * 400.0,
            "dhi": sun * 100.0,
            "wind_direction": 180.0,
            "wind_speed": wind,
            "sky_cover": 5.0,
        },
        index=index,
    )
    header = build_header(
        "Gothenburg", "VG", "SWE", "999999", latitude, 11.9924, 1.0, 3.0, year, 71420
    )
    path = folder / f"amy_{year}.epw"
    write_epw(str(path), header, frame, year)
    return path


def _record(folder: Path, offsets: dict[int, float], **kwargs) -> list[Path]:
    return [_amy(folder, year, offset=o, **kwargs) for year, o in offsets.items()]


def test_fs_statistic_matches_hand_calculation():
    # F = 1/3, 2/3; Phi = 1/7, 2/7.
    value = finkelstein_schafer(np.array([2.0, 1.0]), np.arange(1.0, 7.0))
    assert value == pytest.approx((1 / 3 - 1 / 7) + (2 / 3 - 2 / 7))


def test_fs_statistic_is_smaller_for_a_central_sample():
    pooled = np.arange(100.0)
    central = finkelstein_schafer(np.arange(0.0, 100.0, 10.0), pooled)
    shifted = finkelstein_schafer(np.arange(50.0, 100.0, 5.0), pooled)
    assert central < shifted


def test_fs_statistic_rejects_nonfinite_values():
    with pytest.raises(ValidationError, match="finite"):
        finkelstein_schafer(np.array([np.nan]), np.arange(3.0))


def test_central_year_is_chosen_for_every_month(tmp_path):
    offsets = {2010 + i: float(i - 5) for i in range(11)}  # 2015 has offset 0
    paths = _record(tmp_path, offsets)
    result = compile_tmy(paths, tmp_path / "tmy.epw")

    assert result.years == tuple(offsets)
    assert [item.year for item in result.selection] == [2015] * 12
    table = result.selection_table()
    assert list(table.index) == list(range(1, 13))
    assert (table["year"] == 2015).all()
    assert "2010-2020" in repr(result) and "selection_table" in repr(result)


def test_wind_speed_breaks_the_choice_among_candidates(tmp_path):
    # Three identical central years, surrounded symmetrically by others.
    offsets = {2010: 0.0, 2011: 0.0, 2012: 0.0}
    for number, offset in enumerate([-8, 8, -9, 9, -10, 10, -11, 11]):
        offsets[2013 + number] = float(offset)
    winds = {year: 4.0 for year in offsets}
    winds.update({2010: 3.0, 2011: 5.0, 2012: 3.5})
    paths = [
        _amy(tmp_path, year, offset=offsets[year], wind=winds[year]) for year in offsets
    ]
    result = compile_tmy(paths, tmp_path / "tmy.epw")

    january = result.selection[0]
    assert set(january.candidates) == {2010, 2011, 2012}
    long_term = np.mean(list(winds.values()))
    assert january.wind_deviation[2012] == pytest.approx(abs(3.5 - long_term))
    assert january.year == 2012


def test_output_is_a_valid_typical_year(tmp_path):
    offsets = {2010 + i: float((i * 7) % 11 - 5) for i in range(11)}
    paths = _record(tmp_path, offsets)
    result = compile_tmy(paths, tmp_path / "tmy.epw")
    weather = read_epw(result.output_path, calendar_year=2023)
    header = read_epw_header(result.output_path)

    assert len(weather) == 8760
    assert header.declared_year is None
    assert header.location.source == "SMHI-TMY"
    assert "ISO 15927-4" in header.lines[5]
    assert all(f"={s.year}" in header.lines[5] for s in result.selection)
    assert header.lines[6] == read_epw_header(paths[0]).lines[6]
    for item in result.selection:
        assert set(weather.loc[weather["month"] == item.month, "year"]) == {item.year}
    assert weather.attrs["sha256"] == result.sha256


def test_leap_day_is_used_for_statistics_but_not_written(tmp_path):
    offsets = {2010 + i: float(i - 5) for i in range(11)}
    offsets[2012], offsets[2015] = 0.0, -3.0  # the leap year is now central
    paths = _record(tmp_path, offsets)
    result = compile_tmy(paths, tmp_path / "tmy.epw")
    assert result.selection[1].year == 2012
    weather = read_epw(result.output_path)
    assert len(weather) == 8760
    assert not ((weather["month"] == 2) & (weather["day"] == 29)).any()


def test_joins_between_years_are_smoothed_linearly(tmp_path):
    offsets = {2010 + i: float(i - 5) for i in range(11)}
    paths = _record(tmp_path, offsets)
    result = compile_tmy(paths, tmp_path / "plain.epw")
    assert [s.year for s in result.selection] == [2015] * 12
    plain = read_epw(result.output_path)
    source = read_epw(paths[5])
    # Same year on both sides: no smoothing, values equal the source year.
    np.testing.assert_allclose(plain["dry_bulb"], source["dry_bulb"])

    from smhi2epw import typical_year

    rows = typical_year._raw_rows(str(paths[5]))
    march = [i for i, row in enumerate(rows) if row[1] == "3"][0]
    other = typical_year._raw_rows(str(paths[9]))  # 2019, not a leap year
    joined = rows[:march] + other[march : march + 31 * 24] + rows[march + 31 * 24 :]
    selection = [
        typical_year.MonthSelection(m, 2019 if m == 3 else 2015, (), {}, {}, {})
        for m in range(1, 13)
    ]
    typical_year._smooth_joins(joined, selection)

    before = march - SMOOTHING_HOURS - 1
    after = march + SMOOTHING_HOURS
    for field in SMOOTHED_FIELDS:
        column = EPW_COLUMNS.index(field)
        values = np.array([float(r[column]) for r in joined[before : after + 1]])
        expected = np.linspace(values[0], values[-1], len(values))
        tolerance = 0.51 if field in {"relative_humidity", "pressure"} else 0.051
        np.testing.assert_allclose(values, expected, atol=tolerance)
    dry = np.array([float(r[6]) for r in joined])
    dew = np.array([float(r[7]) for r in joined])
    assert (dew <= dry + 1e-9).all()
    # Rows outside the windows keep the source text.
    assert joined[before - 1] == rows[before - 1]
    assert joined[after + 1] == other[after + 1]


def test_too_few_years_are_refused(tmp_path):
    paths = _record(tmp_path, {2010 + i: 0.0 for i in range(3)})
    with pytest.raises(ValidationError, match="3 years supplied; at least 10"):
        compile_tmy(paths, tmp_path / "tmy.epw")
    assert compile_tmy(paths, tmp_path / "tmy.epw", min_years=3).years == (
        2010,
        2011,
        2012,
    )


def test_duplicate_years_are_refused(tmp_path):
    path = _amy(tmp_path, 2010)
    with pytest.raises(ValidationError, match="more than once"):
        compile_tmy([path, path], tmp_path / "tmy.epw", min_years=1)


def test_inputs_from_different_places_are_refused(tmp_path):
    paths = [_amy(tmp_path, 2010), _amy(tmp_path, 2011, latitude=59.3)]
    with pytest.raises(ValidationError, match="locations differ"):
        compile_tmy(paths, tmp_path / "tmy.epw", min_years=2)


def test_typical_year_inputs_are_refused(tmp_path):
    path = _amy(tmp_path, 2010)
    rows = list(csv.reader(path.read_text(encoding="utf-8").splitlines()))
    rows[7] = ["DATA PERIODS", "1", "1", "Data", "Sunday", "1/1", "12/31"]
    for row in rows[8:]:
        row[0] = str(2000 + int(row[1]))
    path.write_text("\n".join(",".join(r) for r in rows) + "\n", encoding="utf-8")
    with pytest.raises(ValidationError, match="not a single actual year"):
        compile_tmy([path], tmp_path / "tmy.epw", min_years=1)


def test_missing_required_values_are_refused(tmp_path):
    path = _amy(tmp_path, 2010)
    rows = list(csv.reader(path.read_text(encoding="utf-8").splitlines()))
    rows[100][EPW_COLUMNS.index("wind_speed")] = "999"
    path.write_text("\n".join(",".join(r) for r in rows) + "\n", encoding="utf-8")
    with pytest.raises(ValidationError, match="wind_speed"):
        compile_tmy([path], tmp_path / "tmy.epw", min_years=1)


def test_existing_output_is_kept_unless_overwrite(tmp_path):
    paths = _record(tmp_path, {2010 + i: float(i) for i in range(3)})
    output = tmp_path / "tmy.epw"
    output.write_text("keep me", encoding="utf-8")
    with pytest.raises(ValidationError, match="overwrite=True"):
        compile_tmy(paths, output, min_years=3)
    assert output.read_text(encoding="utf-8") == "keep me"
    compile_tmy(paths, output, min_years=3, overwrite=True)
    assert len(read_epw(output)) == 8760


def test_assess_tmy_reports_bias_and_fit(tmp_path):
    offsets = {2010 + i: float(i - 5) for i in range(11)}
    paths = _record(tmp_path, offsets)
    result = compile_tmy(paths, tmp_path / "tmy.epw")
    report = assess_tmy(result.output_path, paths)

    assert len(report) == 48
    temperature = report[report["parameter"] == "dry_bulb"]
    assert temperature["bias"].abs().max() < 0.2
    assert (temperature["fs"] <= temperature["fs_record_median"]).all()
    assert (report["record_min"] <= report["record_max"]).all()
