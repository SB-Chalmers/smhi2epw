"""The gap-recovery method is frozen, recorded and reproducible from a cache."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from fixtures.provider_replay import compile_weather

from smhi2epw import EPWConfig, compile_epw
from smhi2epw.ingestion import CachedClient
from smhi2epw.method import METHOD_VERSION, recovery_method

# Changing any value here changes the method. Raise METHOD_VERSION, update
# docs/weather_recovery.rst and the release notes, then update this copy.
FROZEN_V2 = {
    "default_policy": "automatic",
    "short_gap_hours": 3,
    "max_gap_hours": 48,
    "profile_search_days": 7,
    "donor_max_gap_hours": 48,
    "solar_temporal_max_gap_hours": 3,
    "donor_max_distance_km": 75.0,
    "donor_max_stations": 3,
    "donor_accepted_quality": ["G", "Y"],
    "donor_assessment_window_days": 30,
    "donor_min_training_hours": 168,
    "donor_min_training_dates": 7,
    "donor_min_correction_improvement": 0.1,
    "donor_max_mae": {
        "dry_bulb": 3.0,
        "relative_humidity": 15.0,
        "wind_speed": 3.0,
        "wind_direction": 45.0,
        "pressure": 5.0,
    },
    "donor_physical_limits": {
        "dry_bulb": [-70, 70],
        "relative_humidity": [0, 100],
        "wind_speed": [0, 40],
        "wind_direction": [0, 360],
        "pressure": [310, 1200],
    },
    "reanalysis": "ERA5 via Open-Meteo Historical Weather API",
    "solar_plausible_range_w_m2": [0.0, 2000.0],
    "solar_decomposition": "pvlib erbs_driesse",
    "low_sun_cos_zenith_floor": 0.087,
    "boundary_warning_limits": {
        "dry_bulb": 10.0,
        "relative_humidity": 40.0,
        "wind_speed": 15.0,
        "pressure": 1000.0,
    },
    "pressure_method": "smhi_qff_inverse_v1",
    "earliest_year": 1999,
}


def test_method_parameters_are_frozen():
    method = recovery_method()
    assert (method["name"], method["version"]) == ("smhi2epw-gap-recovery", 2)
    assert method["parameters"] == FROZEN_V2


def test_recovery_docs_name_the_method_version():
    text = (
        Path(__file__)
        .parents[1]
        .joinpath("docs/weather_recovery.rst")
        .read_text(encoding="utf-8")
    )
    assert f"smhi2epw-gap-recovery`` version {METHOD_VERSION}" in text


class OfflineSession:
    """Refuse every request, so only cached responses can be used."""

    def get(self, url, *args, **kwargs):
        raise AssertionError(f"network request during replay: {url}")

    def close(self):
        pass


@pytest.mark.parametrize("scenario", ["primary", "reconstructed"])
def test_compilation_reproduces_from_the_raw_cache(tmp_path, scenario):
    first = compile_weather(tmp_path / "first", scenario=scenario)
    receipt = json.loads(Path(first.output_path + ".json").read_text())
    assert receipt["recovery_method"] == recovery_method()

    cache = tmp_path / "first" / f"raw-cache-2023-{scenario}"
    (tmp_path / "again").mkdir()
    client = CachedClient(cache_dir=str(cache), session=OfflineSession(), max_retries=0)
    again = compile_epw(
        EPWConfig(
            year=2023,
            output_path=str(tmp_path / "again" / "weather.epw"),
            latitude=57.7,
            longitude=12.0,
            city="Deterministic engineering fixture",
            weather_policy="automatic",
            target_elevation_m=50.0,
            max_workers=2,
        ),
        client=client,
    )

    def digest(path):
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()

    assert digest(again.output_path) == digest(first.output_path)
    replayed = json.loads(Path(again.output_path + ".json").read_text())
    assert replayed["epw_sha256"] == receipt["epw_sha256"]
