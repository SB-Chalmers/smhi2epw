"""Compile SMHI open data into EnergyPlus Weather Actual Meteorological Years.

The top level holds the entry points most work starts from. Everything else is
imported from its module, for example ``from smhi2epw.batch import WeatherLocation``
or ``from smhi2epw.errors import ValidationError``.

Public API
----------
- :func:`compile_epw` with :class:`EPWConfig`: compile one actual year.
- :func:`compile_amy_batch`: compile many years or places in one call.
- :func:`compile_tmy`: build a typical year from actual years with ISO 15927-4.
- :func:`morph_epw`: morph a weather file to a future climate.
- :func:`read_epw` / :func:`read_epw_header`: the shared EPSM reader.
- :func:`list_stations`: the SMHI station catalogue.
- :func:`get_weather`, :class:`WeatherLibrary`, :class:`WeatherFile`: the shared
  weather library, which builds each file once.
- :class:`Smhi2EpwError`: common expected-error boundary; the specific errors are
  in ``smhi2epw.errors``.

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
    "compile_amy_batch": ".batch",
    "list_stations": ".catalogue",
    "EPWConfig": ".compiler",
    "compile_epw": ".compiler",
    "Smhi2EpwError": ".errors",
    "morph_epw": ".morphing",
    "read_epw": ".reader",
    "read_epw_header": ".reader",
    "compile_tmy": ".typical_year",
    "WeatherFile": ".library",
    "WeatherLibrary": ".library",
    "get_weather": ".library",
}

if TYPE_CHECKING:
    from .batch import compile_amy_batch
    from .catalogue import list_stations
    from .compiler import EPWConfig, compile_epw
    from .errors import Smhi2EpwError
    from .library import WeatherFile, WeatherLibrary, get_weather
    from .morphing import morph_epw
    from .reader import read_epw, read_epw_header
    from .typical_year import compile_tmy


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
    "compile_amy_batch",
    "compile_epw",
    "compile_tmy",
    "EPWConfig",
    "get_weather",
    "list_stations",
    "morph_epw",
    "read_epw",
    "read_epw_header",
    "Smhi2EpwError",
    "WeatherFile",
    "WeatherLibrary",
    "__version__",
]

try:
    __version__ = version("smhi2epw")
except PackageNotFoundError:  # pragma: no cover - source tree without installation
    __version__ = "0+unknown"

# A library emits no output until its host selects handlers.

_stdlib_logging.getLogger("smhi2epw").addHandler(_stdlib_logging.NullHandler())
