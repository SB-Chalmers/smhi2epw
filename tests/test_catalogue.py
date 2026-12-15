"""Station catalogue, usable-year rules, CLI and TMY references (no network)."""

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from smhi2epw import cli, list_stations
from smhi2epw import constants as C
from smhi2epw.catalogue import CATALOGUE_SCHEMA, CATALOGUE_VERSION, usable_years
from smhi2epw.errors import IngestionError, ValidationError
from smhi2epw.tmy import (
    ONEBUILDING_EUROPE_INDEX,
    SNAPSHOT_SOURCE,
    parse_onebuilding_kml,
    tmy_references,
)

FIXTURE = Path(__file__).parent / "fixtures" / "metobs_station_lists.json"
NOW = datetime(2025, 4, 8, tzinfo=timezone.utc)


class RecordedClient:
    """Serve recorded parameter listings and refuse every other URL."""

    def __init__(self, listings=None):
        if listings is None:
            listings = json.loads(FIXTURE.read_text("utf-8"))["listings"]
        self.listings = listings
        self.urls = []

    def get_json(self, url):
        self.urls.append(url)
        prefix = f"{C.METOBS_BASE}/parameter/"
        assert url.startswith(prefix) and url.endswith(".json"), url
        return self.listings.get(url[len(prefix) : -len(".json")])


@pytest.fixture
def catalogue():
    return list_stations(RecordedClient(), now=NOW)


def test_one_bulk_request_per_parameter():
    client = RecordedClient()
    list_stations(client, now=NOW)
    assert len(client.urls) == len(C.METOBS_PARAMETERS)
    assert all("/station/" not in url for url in client.urls)


def test_stations_describe_identity_and_coverage(catalogue):
    assert [s.station_id for s in catalogue.stations] == [71420, 180940, 188790, 188800]
    goteborg = catalogue.get(71420)
    assert goteborg.name == "Göteborg A"
    assert (goteborg.latitude, goteborg.longitude, goteborg.elevation) == (
        57.7156,
        11.9924,
        3.038,
    )
    assert goteborg.active
    assert set(goteborg.coverage) == set(C.METOBS_PARAMETERS)
    closed = catalogue.get(188800)
    assert not closed.active and set(closed.coverage) == {1}


def test_malformed_entries_are_skipped(catalogue):
    with pytest.raises(KeyError):
        catalogue.get(999001)


def test_amy_defaults_need_all_five_parameters_full_years(catalogue):
    # Pressure starts 2005-07-01, so 2005 is partial and 2006 the first full year.
    years = usable_years(catalogue.get(71420), today=NOW)
    assert years[0] == 2006 and years[-1] == 2024
    # Wind speed ends 2023-03-31, so 2023 is excluded.
    assert usable_years(catalogue.get(180940), today=NOW)[-1] == 2022
    # Abisko Aut covers everything from 1985; STRÅNG limits the start to 1999.
    assert usable_years(catalogue.get(188790), today=NOW) == list(range(1999, 2025))
    # Temperature alone never qualifies for AMY.
    assert usable_years(catalogue.get(188800), today=NOW) == []


def test_usable_years_is_configurable(catalogue):
    goteborg = catalogue.get(71420)
    assert 2005 in usable_years(goteborg, min_coverage=0.4, today=NOW)
    assert 2005 not in usable_years(goteborg, min_coverage=0.6, today=NOW)
    temp_only = usable_years(catalogue.get(188800), parameters=[1], today=NOW)
    assert temp_only == list(range(1999, 2020))  # record ends 2020-01-31
    assert usable_years(goteborg, first_year=2020, today=NOW) == [
        2020,
        2021,
        2022,
        2023,
        2024,
    ]
    with pytest.raises(ValidationError):
        usable_years(goteborg, min_coverage=0)


def test_current_year_counts_only_when_requested(catalogue):
    station = catalogue.get(188790)
    assert 2025 not in usable_years(station, today=NOW)
    # The record ends on 7 April 2025, so even a partial-year request needs a low threshold.
    assert 2025 in usable_years(
        station, today=NOW, completed_only=False, min_coverage=0.2
    )


def test_versioned_json_document(catalogue):
    document = json.loads(catalogue.to_json())
    assert document["schema"] == CATALOGUE_SCHEMA
    assert document["version"] == CATALOGUE_VERSION
    assert document["generated_at"] == "2025-04-08T00:00:00Z"
    station = document["stations"][0]
    assert set(station) == {
        "id",
        "name",
        "latitude",
        "longitude",
        "elevation_m",
        "active",
        "parameters",
        "amy_years",
    }
    assert station["amy_years"][0] == 2006
    pressure = next(p for p in station["parameters"] if p["parameter"] == 9)
    assert pressure["first"] == "2005-07-01T00:00:00Z"


def test_unreachable_listings_raise():
    with pytest.raises(IngestionError):
        list_stations(RecordedClient(listings={}), now=NOW)
    with pytest.raises(ValidationError):
        list_stations(RecordedClient(), parameters=[], now=NOW)


def test_cli_stations_json(monkeypatch, capsys):
    monkeypatch.setattr(
        "smhi2epw.catalogue_cli.CachedClient", lambda **_: RecordedClient()
    )
    assert cli.main(["stations", "--json", "--active-only", "--cache-dir", ""]) == 0
    document = json.loads(capsys.readouterr().out)
    assert [s["id"] for s in document["stations"]] == [71420, 180940, 188790]


def test_cli_stations_error_returns_one(monkeypatch, capsys):
    monkeypatch.setattr(
        "smhi2epw.catalogue_cli.CachedClient", lambda **_: RecordedClient(listings={})
    )
    assert cli.main(["stations", "--cache-dir", ""]) == 1
    assert "ERROR" in capsys.readouterr().err


KML = (Path(__file__).parent / "fixtures" / "onebuilding_index_sample.kml").read_text(
    "utf-8"
)


class IndexClient:
    """Serve the recorded KML index, or fail like an unreachable host."""

    def __init__(self, text=KML):
        self.text = text
        self.urls = []

    def get_text(self, url, suffix="txt"):
        self.urls.append((url, suffix))
        if self.text is None:
            raise IngestionError(f"request failed: {url}")
        return self.text


def test_tmy_reads_live_index_and_keeps_newest_period():
    client = IndexClient()
    refs = tmy_references("swe", client=client)
    assert client.urls == [(ONEBUILDING_EUROPE_INDEX, "kml")]
    assert [(r.wmo, r.period) for r in refs] == [
        ("020130", None),
        ("025120", "2011-2025"),
        ("026330", "2007-2021"),
    ]
    goteborg = refs[1]
    assert (goteborg.latitude, goteborg.longitude, goteborg.elevation_m) == (
        57.775,
        11.87,
        18.0,
    )
    assert goteborg.url.endswith("/SWE_VG_Goteborg.City.AP.025120_TMYx.2011-2025.zip")
    assert goteborg.epw_file == "SWE_VG_Goteborg.City.AP.025120_TMYx.2011-2025.epw"
    assert goteborg.name == "Goteborg.City.AP" and goteborg.region == "VG"
    assert goteborg.index_source == ONEBUILDING_EUROPE_INDEX
    assert goteborg.licence and goteborg.source


def test_tmy_all_periods_and_other_countries():
    refs = tmy_references("SWE", client=IndexClient(), newest_only=False)
    assert [r.period for r in refs if r.wmo == "025120"] == [
        None,
        "2009-2023",
        "2011-2025",
    ]
    (oslo,) = tmy_references("NOR", client=IndexClient())
    assert oslo.country == "NOR" and oslo.wmo == "014920"
    with pytest.raises(ValidationError):
        tmy_references("Sweden", client=IndexClient())


def test_tmy_skips_broken_and_non_tmyx_placemarks():
    wmos = {r.wmo for r in parse_onebuilding_kml(KML, "x")}
    assert "026999" not in wmos and "026998" not in wmos


def test_tmy_falls_back_to_marked_snapshot_when_offline():
    refs = tmy_references("SWE", client=IndexClient(text=None))
    assert len(refs) > 200
    assert {r.index_source for r in refs} == {SNAPSHOT_SOURCE}
    assert all(r.url.startswith("https://climate.onebuilding.org/") for r in refs)
    goteborg = next(r for r in refs if r.wmo == "025120")
    assert (goteborg.latitude, goteborg.longitude) == (57.775, 11.87)
    with pytest.raises(IngestionError):
        tmy_references("SWE", client=IndexClient(text=None), offline_fallback=False)
    with pytest.raises(IngestionError):
        tmy_references("NOR", client=IndexClient(text=None))


def test_package_ships_no_weather_files():
    data = Path(__import__("smhi2epw").__file__).parent / "data"
    assert not list(data.glob("*.epw")) and not list(data.glob("*.zip"))


def test_cli_tmy_json(monkeypatch, capsys):
    monkeypatch.setattr(
        "smhi2epw.catalogue_cli.CachedClient", lambda **_: IndexClient()
    )
    assert cli.main(["tmy", "--json", "--cache-dir", ""]) == 0
    document = json.loads(capsys.readouterr().out)
    assert document["schema"] == "smhi2epw.tmy-references"
    assert document["country"] == "SWE"
    assert len(document["references"]) == 3
