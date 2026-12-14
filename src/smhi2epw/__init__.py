"""Compile SMHI open data into EnergyPlus Weather Actual Meteorological Years.

The top-level namespace contains the stable entry points needed by most users.
Lower-level ingestion, processing, solar, and export modules remain available
for teaching and advanced quality-control workflows.

Public API
----------
- :func:`compile_epw`: high-level one-call compiler.
- :func:`read_epw`: load an AMY or TMY into pandas; the shared EPSM reader.
- :func:`read_epw_header`: parse only the EPW header lines.
- :class:`EPWConfig`: compilation configuration.
- :class:`StationMeta`: station metadata container.
- :func:`list_stations` / :func:`usable_years`: SMHI station catalogue.
- :func:`compile_tmy` / :func:`assess_tmy`: build a typical year from actual
  years with ISO 15927-4, and compare it with the record.
- :func:`get_weather` / :class:`WeatherLibrary`: shared weather library that
  builds each file once.
- :func:`tmy_references`: links to OneBuilding typical-year (TMYx) files.
- :class:`Smhi2EpwError`: common expected-error boundary.

Examples
--------
>>> from smhi2epw import EPWConfig, compile_epw, read_epw
>>> config = EPWConfig(2023, "gothenburg.epw", station_id=71420)
>>> result = compile_epw(config)  # doctest: +SKIP
>>> weather = read_epw(result.output_path)  # doctest: +SKIP

Names are imported on first use, so ``from smhi2epw import read_epw`` does not
load the download, solar or morphing modules.
"""

import logging as _stdlib_logging
from importlib import import_module as _import_module
from importlib.metadata import PackageNotFoundError, version
from typing import TYPE_CHECKING

_EXPORTS = {
    "WeatherLocation": ".batch",
    "BatchResult": ".batch",
    "compile_amy_batch": ".batch",
    "plan_amy_batch": ".batch",
    "CatalogueStation": ".catalogue",
    "StationCatalogue": ".catalogue",
    "list_stations": ".catalogue",
    "usable_years": ".catalogue",
    "EPWConfig": ".compiler",
    "compile_epw": ".compiler",
    "DataGapError": ".errors",
    "IngestionError": ".errors",
    "Smhi2EpwError": ".errors",
    "ValidationError": ".errors",
    "StationMeta": ".ingestion",
    "MorphConfig": ".morphing",
    "MorphingError": ".morphing",
    "MorphResult": ".morphing",
    "morph_epw": ".morphing",
    "EPW_COLUMNS": ".reader",
    "ENERGYPLUS_REQUIRED_FIELDS": ".reader",
    "DataPeriod": ".reader",
    "EPWHeader": ".reader",
    "EPWLocation": ".reader",
    "GroundTemperatures": ".reader",
    "read_epw": ".reader",
    "read_epw_header": ".reader",
    "TmyReference": ".tmy",
    "tmy_references": ".tmy",
    "MonthSelection": ".typical_year",
    "TmyResult": ".typical_year",
    "assess_tmy": ".typical_year",
    "compile_tmy": ".typical_year",
    "LibraryMiss": ".library",
    "WeatherFile": ".library",
    "WeatherLibrary": ".library",
    "get_weather": ".library",
}

if TYPE_CHECKING:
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
    from .library import LibraryMiss, WeatherFile, WeatherLibrary, get_weather
    from .morphing import MorphConfig, MorphingError, MorphResult, morph_epw
    from .reader import (
        ENERGYPLUS_REQUIRED_FIELDS,
        EPW_COLUMNS,
        DataPeriod,
        EPWHeader,
        EPWLocation,
        GroundTemperatures,
        read_epw,
        read_epw_header,
    )
    from .tmy import TmyReference, tmy_references
    from .typical_year import MonthSelection, TmyResult, assess_tmy, compile_tmy


def __getattr__(name: str) -> object:
    """Import a public name from its module the first time it is used."""
    module = _EXPORTS.get(name)
    if module is None:
        raise AttributeError(f"module 'smhi2epw' has no attribute {name!r}")
    value = getattr(_import_module(module, __name__), name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    """List public names, including those not yet imported."""
    return sorted(set(globals()) | set(_EXPORTS))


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
    "read_epw_header",
    "EPWHeader",
    "EPWLocation",
    "GroundTemperatures",
    "DataPeriod",
    "ENERGYPLUS_REQUIRED_FIELDS",
    "list_stations",
    "usable_years",
    "StationCatalogue",
    "CatalogueStation",
    "tmy_references",
    "TmyReference",
    "compile_tmy",
    "assess_tmy",
    "TmyResult",
    "MonthSelection",
    "get_weather",
    "WeatherLibrary",
    "WeatherFile",
    "LibraryMiss",
    "EPW_COLUMNS",
    "__version__",
]

try:
    __version__ = version("smhi2epw")
except PackageNotFoundError:  # pragma: no cover - source tree without installation
    __version__ = "0+unknown"

# A library emits no output until its host selects handlers.

_stdlib_logging.getLogger("smhi2epw").addHandler(_stdlib_logging.NullHandler())
