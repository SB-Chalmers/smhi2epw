"""The offline steps of docs/weather-for-a-study.md run as written."""

from __future__ import annotations

import re
from pathlib import Path

import numpy as np
import pandas as pd

from smhi2epw.export import build_header, expected_rows, write_epw

ROOT = Path(__file__).parents[1]
PAGE = ROOT / "docs" / "weather-for-a-study.md"
BLOCK = re.compile(r"(<!-- not run[^>]*-->\n)?```python\n(.*?)```", re.DOTALL)
LINK = re.compile(r"\]\(([^)#:\s]+)(?:#[^)]*)?\)")


def _year(folder: Path, year: int, offset: float) -> None:
    """Write a complete synthetic actual year for Gothenburg."""
    count = expected_rows(year)
    index = pd.date_range(f"{year}-01-01 01:00", periods=count, freq="h")
    hour = np.arange(count) * 2.0 * np.pi / 24.0
    day = np.arange(count) // 24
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
            "wind_speed": 4.0,
            "sky_cover": 5.0,
        },
        index=index,
    )
    header = build_header(
        "Gothenburg", "VG", "SWE", "999999", 57.7156, 11.9924, 1.0, 3.0, year, 71420
    )
    write_epw(str(folder / f"gothenburg_{year}.epw"), header, frame, year)


def test_offline_steps_run(tmp_path, monkeypatch, capsys):
    for year in range(2010, 2022):
        _year(tmp_path, year, float(year - 2015))
    monkeypatch.chdir(tmp_path)

    blocks = BLOCK.findall(PAGE.read_text(encoding="utf-8"))
    runnable = [code for marker, code in blocks if not marker]
    assert len(blocks) == 5 and len(runnable) == 3

    namespace: dict[str, object] = {}
    for code in runnable:
        exec(code, namespace)  # noqa: S102 - the page's own examples

    output = capsys.readouterr().out
    assert "Gothenburg" in output and "8760 hours" in output
    assert namespace["weather_file"].kind == "AMY"
    assert namespace["tmy"].output_path.exists()
    assert len(namespace["report"]) == 48


def test_relative_links_resolve():
    for target in LINK.findall(PAGE.read_text(encoding="utf-8")):
        assert (PAGE.parent / target).exists(), target
