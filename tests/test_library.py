"""Offline tests for the shared weather library."""

from __future__ import annotations

import json
import threading
import time
import zipfile
from datetime import date
from pathlib import Path

import pytest
from test_typical_year import _amy

from smhi2epw import WeatherLibrary, get_weather
from smhi2epw import library as lib
from smhi2epw.batch import WeatherLocation
from smhi2epw.errors import ValidationError
from smhi2epw.io import file_sha256
from smhi2epw.library import LibraryMiss

GBG = WeatherLocation("gbg", station_id=71420)
POINT = WeatherLocation("point", latitude=59.3293, longitude=18.0686)


class FakeBuilder:
    """Write a synthetic AMY and compiler-style receipt, counting builds."""

    def __init__(self, delay: float = 0.0, offset: float = 0.0):
        self.calls = 0
        self.delay = delay
        self.offset = offset
        self.cache_dirs: list[Path | None] = []

    def __call__(self, location, year, recipe, output, cache_dir):
        self.calls += 1
        self.cache_dirs.append(cache_dir)
        time.sleep(self.delay)
        built = _amy(output.parent, year, offset=self.offset + self.calls / 10)
        built.rename(output)
        receipt = {
            "package_version": "test",
            "configuration": {
                "weather_policy": recipe.compiler_options["weather_policy"]
            },
            "result": {
                "report": {
                    "total_interpolated_fraction": 0.02,
                    "required_reconstructed_fraction": 0.01,
                    "reanalysis_filled_hours": {"dry_bulb": 30, "ghi": 0},
                    "cross_station_filled_hours": {"wind_speed": 5},
                    "linear_filled_hours": {"pressure": 2},
                    "max_gap_hours": {"dry_bulb": 30, "ghi": 1},
                    "weather_classification": "observation_based",
                }
            },
        }
        Path(str(output) + ".json").write_text(json.dumps(receipt), encoding="utf-8")


@pytest.fixture
def library(tmp_path):
    return WeatherLibrary(tmp_path / "weather-library", create=True)


def test_missing_library_is_not_created_silently(tmp_path):
    with pytest.raises(ValidationError, match="create=True"):
        WeatherLibrary(tmp_path / "typo")
    assert not (tmp_path / "typo").exists()


def test_layout_and_repr(library):
    for folder in ("objects", "raw/smhi", "locks"):
        assert (library.root / folder).is_dir()
    assert "0 files" in repr(library) and ".search()" in repr(library)


def test_location_keys():
    assert lib.location_key(GBG) == "station:71420"
    assert lib.location_key(POINT) == "point:59.329,18.069"
    both = WeatherLocation("b", station_id=1, latitude=1.0, longitude=2.0)
    assert lib.location_key(both) == "station:1@1.000,2.000"


def test_miss_builds_once_then_hits(library):
    builder = FakeBuilder()
    first = get_weather(GBG, 2021, library=library, _builder=builder)
    second = get_weather(GBG, 2021, library=library, _builder=builder)

    assert builder.calls == 1
    assert builder.cache_dirs == [library.raw_cache]
    assert first.sha256 == second.sha256 == file_sha256(first.path)
    assert (
        first.path
        == library.root / "objects" / first.sha256[:2] / first.sha256 / "weather.epw"
    )
    assert first.recipe == lib.DEFAULT_RECIPE
    assert first.status == "final"
    assert first.quality["era5_hours"] == 30
    assert first.quality["affected_variables"] == ["dry_bulb", "pressure", "wind_speed"]
    assert (
        first.provenance["library"]["request_key"]
        == "station:71420|2021|gap-type-rule-v1"
    )
    assert "1 files" in repr(library)


def test_library_folder_path_is_accepted(library):
    builder = FakeBuilder()
    entry = get_weather(GBG, 2021, library=str(library.root), _builder=builder)
    assert entry.path.is_file()


def test_offline_mode_reads_only(library):
    with pytest.raises(LibraryMiss, match="station:71420\\|2021"):
        get_weather(GBG, 2021, mode="offline", library=library.root)
    built = get_weather(GBG, 2021, library=library, _builder=FakeBuilder())
    found = get_weather(GBG, 2021, mode="offline", library=library.root)
    assert found.sha256 == built.sha256
    with pytest.raises(ValidationError, match="read-only"):
        WeatherLibrary(library.root, read_only=True).publish(
            found.path, location="x", year=2020
        )


def test_local_mode_writes_to_a_folder(tmp_path):
    builder = FakeBuilder()
    entry = get_weather(GBG, 2021, mode="local", output_dir=tmp_path, _builder=builder)
    assert entry.path == tmp_path / "gbg_2021.epw"
    assert builder.cache_dirs == [None]
    with pytest.raises(ValidationError, match="exists"):
        get_weather(GBG, 2021, mode="local", output_dir=tmp_path, _builder=builder)


def test_concurrent_requests_build_once(library):
    builder = FakeBuilder(delay=0.5)
    results = []

    def ask():
        results.append(get_weather(GBG, 2021, library=library, _builder=builder))

    threads = [threading.Thread(target=ask) for _ in range(3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert builder.calls == 1
    assert len({entry.sha256 for entry in results}) == 1


def test_checksum_mismatch_is_reported(library):
    entry = get_weather(GBG, 2021, library=library, _builder=FakeBuilder())
    entry.path.chmod(0o644)
    with entry.path.open("a", encoding="utf-8") as handle:
        handle.write("\n")
    with pytest.raises(ValidationError, match="checksum"):
        library.lookup(GBG, 2021)


def test_provisional_files_are_rebuilt_when_final(library, monkeypatch):
    builder = FakeBuilder()
    monkeypatch.setattr(lib, "is_provisional", lambda year, today=None: True)
    early = get_weather(GBG, 2021, library=library, _builder=builder)
    assert early.status == "provisional"
    assert (
        get_weather(GBG, 2021, library=library, _builder=builder).sha256 == early.sha256
    )
    assert builder.calls == 1

    monkeypatch.setattr(lib, "is_provisional", lambda year, today=None: False)
    final = get_weather(GBG, 2021, library=library, _builder=builder)
    assert builder.calls == 2
    assert final.status == "final" and final.sha256 != early.sha256
    assert early.path.is_file()  # objects are never removed or modified


def test_is_provisional_by_months_after_year_end():
    assert lib.is_provisional(2025, today=date(2026, 3, 31))
    assert not lib.is_provisional(2025, today=date(2026, 4, 1))
    assert lib.is_provisional(2026, today=date(2026, 12, 14))
    assert not lib.is_provisional(None)


def test_unknown_recipe_and_mode_are_refused(library):
    with pytest.raises(ValidationError, match="unknown recipe"):
        get_weather(GBG, 2021, "made-up-v9", library=library)
    with pytest.raises(ValidationError, match="mode must be"):
        get_weather(GBG, 2021, mode="cloud", library=library)


def test_publish_imports_existing_epw_with_sidecar(library, tmp_path):
    path = _amy(tmp_path, 2019)
    Path(str(path) + ".json").write_text(
        '{"package_version": "1.2.0"}', encoding="utf-8"
    )
    entry = library.publish(path, location=GBG, year=2019)
    assert entry.recipe == lib.LEGACY_RECIPE
    assert entry.provenance["package_version"] == "1.2.0"
    assert path.is_file()
    again = library.publish(path, location=GBG, year=2019)
    assert again.sha256 == entry.sha256
    assert library.lookup(GBG, 2019, lib.LEGACY_RECIPE).sha256 == entry.sha256


def test_search_pins_and_filters(library, tmp_path):
    a = library.publish(_amy(tmp_path, 2019), location=GBG, year=2019)
    b = library.publish(
        _amy(tmp_path, 2020, latitude=59.33), location=POINT, year=2020, recipe="x-v1"
    )
    assert [e.location_key for e in library.search()] == [
        "point:59.329,18.069",
        "station:71420",
    ]
    assert [e.sha256 for e in library.search(year=2020)] == [b.sha256]
    assert [e.sha256 for e in library.search(recipe="x-v1")] == [b.sha256]
    assert [e.sha256 for e in library.search(near=(57.70, 11.97), within_km=10)] == [
        a.sha256
    ]
    library.pin(a.sha256, "epsm-0.8.0")
    assert library.pins(a.sha256) == ["epsm-0.8.0"]
    with pytest.raises(ValidationError, match="no library file"):
        library.pin("0" * 64, "x")


def test_export_snapshot_opens_read_only(library, tmp_path):
    builder = FakeBuilder()
    kept = get_weather(GBG, 2021, library=library, _builder=builder)
    get_weather(GBG, 2022, library=library, _builder=builder)
    snapshot = library.export([kept], tmp_path / "weather-2021.zip")

    with zipfile.ZipFile(snapshot) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        archive.extractall(tmp_path / "mounted")
    assert manifest["files"] == [
        {"sha256": kept.sha256, "request_keys": ["station:71420|2021|gap-type-rule-v1"]}
    ]
    mounted = WeatherLibrary(tmp_path / "mounted", read_only=True)
    assert get_weather(GBG, 2021, mode="offline", library=mounted).sha256 == kept.sha256
    with pytest.raises(LibraryMiss):
        get_weather(GBG, 2022, mode="offline", library=mounted)
    with pytest.raises(ValidationError, match="exists"):
        library.export([kept], snapshot)


def test_unsupported_format_version_is_refused(library):
    import sqlite3

    with sqlite3.connect(library.root / "index.sqlite") as db:
        db.execute("UPDATE meta SET value = '99' WHERE key = 'format_version'")
    with pytest.raises(ValidationError, match="format version 99"):
        WeatherLibrary(library.root)


def test_cli_init_import_search_export(tmp_path, capsys):
    from smhi2epw.cli import main

    root = tmp_path / "lib"
    assert main(["library", "init", str(root)]) == 0
    epw = _amy(tmp_path, 2019)
    assert (
        main(
            [
                "library",
                "import",
                str(root),
                str(epw),
                "--station",
                "71420",
                "--year",
                "2019",
            ]
        )
        == 0
    )
    capsys.readouterr()
    assert main(["library", "search", str(root), "--json"]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert [(r["location_key"], r["year"], r["recipe"]) for r in rows] == [
        ("station:71420", 2019, "legacy-import")
    ]
    assert main(["library", "search", str(root), "--year", "2019"]) == 0
    assert "station:71420" in capsys.readouterr().out
    assert main(["library", "export", str(root), str(tmp_path / "s.zip")]) == 0
    assert (tmp_path / "s.zip").is_file()
    assert (
        main(
            ["library", "export", str(root), str(tmp_path / "t.zip"), "--year", "1999"]
        )
        == 1
    )


def test_cli_compile_through_library(tmp_path, monkeypatch, capsys):
    from smhi2epw.cli import main

    builder = FakeBuilder()
    monkeypatch.setattr(lib, "_build", builder)
    root = tmp_path / "lib"
    WeatherLibrary(root, create=True)
    out = tmp_path / "out.epw"
    args = [
        "2021",
        str(out),
        "--station",
        "71420",
        "--library",
        str(root),
        "--log-level",
        "OFF",
    ]
    assert main(args) == 0
    assert "sha256" in capsys.readouterr().out
    assert file_sha256(out) == lib.WeatherLibrary(root).lookup(GBG, 2021).sha256
    out.unlink()
    assert main(args) == 0
    assert builder.calls == 1


def test_config_prints_as_one_short_line_with_a_next_step(tmp_path):
    from smhi2epw import EPWConfig

    deep = tmp_path.joinpath(*["a-long-directory-name"] * 12, "goteborg_2023.epw")
    for config in (EPWConfig(2023, "x.epw", station_id=71420), EPWConfig(2023, deep)):
        text = repr(config)
        assert "\n" not in text and len(text) <= 160, text
        assert text.endswith("; try compile_epw(config))"), text
    assert "goteborg_2023.epw" in text
