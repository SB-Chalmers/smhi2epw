# File: src/smhi2epw/method.py
# Purpose: Name and version the gap-recovery method, and list its parameters.
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 smhi2epw contributors
# License: See LICENSE at the project root.
"""The gap-recovery method as one named, versioned set of parameters.

Every compiled EPW's receipt records :func:`recovery_method`, so a result can
be matched to the exact method that produced it. The version changes only when
a parameter or rule of the method changes, not on unrelated code edits. A test
pins the parameters, so a change to any of them fails until the version is
raised and :doc:`/weather_recovery` is updated to match.

Examples
--------
>>> from smhi2epw.method import recovery_method
>>> method = recovery_method()
>>> method["name"], method["version"]
('smhi2epw-gap-recovery', 2)
>>> method["parameters"]["short_gap_hours"]
3
"""

from __future__ import annotations

from typing import Any, Final

from . import constants as C

METHOD_NAME: Final[str] = "smhi2epw-gap-recovery"
"""Name of the gap-recovery method recorded in receipts."""

METHOD_VERSION: Final[int] = 2
"""Version of the gap-recovery method. Raise it when any parameter changes."""


def recovery_method() -> dict[str, Any]:
    """Return the name, version and parameters of the gap-recovery method.

    Returns
    -------
    dict
        ``name``, ``version`` and ``parameters``: every threshold and choice
        that decides how missing weather is filled, in source units.
    """
    from . import automatic, gap_recovery
    from .compiler import EPWConfig

    defaults = EPWConfig.__dataclass_fields__
    return {
        "name": METHOD_NAME,
        "version": METHOD_VERSION,
        "parameters": {
            "default_policy": defaults["weather_policy"].default,
            "short_gap_hours": C.SHORT_GAP_HOURS,
            "max_gap_hours": C.MAX_GAP_HOURS,
            "profile_search_days": C.PROFILE_SEARCH_DAYS,
            "donor_max_gap_hours": C.DONOR_MAX_GAP_HOURS,
            "solar_temporal_max_gap_hours": C.SOLAR_TEMPORAL_MAX_GAP_HOURS,
            "donor_max_distance_km": defaults["gap_fallback_max_distance_km"].default,
            "donor_max_stations": defaults["gap_fallback_max_stations"].default,
            "donor_accepted_quality": sorted(C.METOBS_ACCEPTED_QUALITY),
            "donor_assessment_window_days": gap_recovery.ASSESSMENT_WINDOW_DAYS,
            "donor_min_training_hours": gap_recovery.MIN_TRAINING_HOURS,
            "donor_min_training_dates": gap_recovery.MIN_TRAINING_DATES,
            "donor_min_correction_improvement": gap_recovery.MIN_CORRECTION_IMPROVEMENT,
            "donor_max_mae": dict(gap_recovery.MAX_MAE),
            "donor_physical_limits": {
                k: list(v) for k, v in gap_recovery.LIMITS.items()
            },
            "reanalysis": "ERA5 via Open-Meteo Historical Weather API",
            "solar_plausible_range_w_m2": [0.0, automatic.MAX_SOLAR],
            "solar_decomposition": "pvlib erbs_driesse",
            "low_sun_cos_zenith_floor": C.COS_ZENITH_FLOOR,
            "boundary_warning_limits": dict(automatic.BOUNDARY_JUMP_LIMITS),
            "pressure_method": C.PRESSURE_METHOD,
            "earliest_year": C.STRANG_MIN_YEAR,
        },
    }
