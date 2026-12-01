"""Compile SMHI open data into EnergyPlus Weather Actual Meteorological Years.

The top-level namespace contains the stable entry points needed by most users.
Lower-level ingestion, processing, solar, and export modules remain available
for teaching and advanced quality-control workflows.

Public API
----------
- :func:`compile_epw`: high-level one-call compiler.
- :func:`read_epw`: load an AMY or TMY into pandas.
- :class:`EPWConfig`: compilation configuration.
- :class:`StationMeta`: station metadata container.
- :func:`list_stations` / :func:`usable_years`: SMHI station catalogue.
- :func:`tmy_references`: links to OneBuilding typical-year (TMYx) files.
- :class:`Smhi2EpwError`: common expected-error boundary.

Examples
--------
>>> from smhi2epw import EPWConfig, compile_epw, read_epw
>>> config = EPWConfig(2023, "gothenburg.epw", station_id=71420)
>>> result = compile_epw(config)  # doctest: +SKIP
>>> weather = read_epw(result.output_path)  # doctest: +SKIP
"""

import logging as _stdlib_logging
from importlib.metadata import PackageNotFoundError, version

from .batch import BatchResult, WeatherLocation, compile_amy_batch, plan_amy_batch
from .catalogue import (
    CatalogueStation,
    StationCatalogue,
    list_stations,
    usable_years,
)
from .compiler import EPWConfig, compile_epw
from .errors import DataGapError, IngestionError, Smhi2EpwError, ValidationError
from .ingestion import StationMeta
from .morphing import MorphConfig, MorphingError, MorphResult, morph_epw
from .reader import EPW_COLUMNS, read_epw
from .tmy import TmyReference, tmy_references

__all__ = [
    "WeatherLocation",
    "BatchResult",
    "compile_amy_batch",
    "plan_amy_batch",
    "MorphConfig",
    "MorphResult",
    "MorphingError",
    "morph_epw",
    "compile_epw",
    "EPWConfig",
    "StationMeta",
    "Smhi2EpwError",
    "DataGapError",
    "IngestionError",
    "ValidationError",
    "read_epw",
    "list_stations",
    "usable_years",
    "StationCatalogue",
    "CatalogueStation",
    "tmy_references",
    "TmyReference",
    "EPW_COLUMNS",
    "__version__",
]

try:
    __version__ = version("smhi2epw")
except PackageNotFoundError:  # pragma: no cover - source tree without installation
    __version__ = "0+unknown"

# A library emits no output until its host selects handlers.

_stdlib_logging.getLogger("smhi2epw").addHandler(_stdlib_logging.NullHandler())
