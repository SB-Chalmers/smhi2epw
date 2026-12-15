Shared weather library
======================

Building an EPW takes downloads, gap recovery and checks, and many simulations
reuse the same file. A weather library is a folder that stores each built file
once and lets every caller find it again. :func:`smhi2epw.get_weather` asks the
library first and builds a file only when it is missing.

.. code-block:: python

   from smhi2epw import WeatherLibrary, get_weather
   from smhi2epw.batch import WeatherLocation

   library = WeatherLibrary("weather-library", create=True)
   place = WeatherLocation("gothenburg", station_id=71420)
   weather = get_weather(place, 2021, library=library)
   weather.path      # objects/ab/<sha256>/weather.epw inside the library
   weather.sha256    # record this to trace a result to the exact file
   weather.quality   # filled share, ERA5 and nearby-station hours, longest gap

Layout
------

.. code-block:: text

   weather-library/
     index.sqlite            catalogue: requests, files, quality, pins
     objects/ab/<sha256>/    weather.epw + weather.epw.json, never modified
     raw/smhi/               one shared cache of raw SMHI responses
     locks/                  one lock per request while it is built

Requests and files
------------------

A request is a location, a year and a recipe. Its key looks like
``station:71420|2021|gap-type-rule-v1``. Locations are a station
(``station:ID``), rounded coordinates (``point:LAT,LON``, three decimals,
about 100 m) or both. The catalogue maps each request to a file, and a file is
named by the SHA-256 of its bytes, so two requests that produce the same bytes
share one file.

A recipe is a named, versioned fill setting. Its version changes only when
the filling method changes, so unrelated code changes never invalidate stored
files; the exact smhi2epw version is in each file's receipt. The first recipe,
``gap-type-rule-v1``, is automatic mode with gap-type routing: general-weather
gaps over 48 hours and solar gaps over 3 hours go to ERA5. ``"default"`` means
this recipe. Recipes fix the fill settings; the location fields come from
:class:`smhi2epw.batch.WeatherLocation`.

Modes
-----

``library`` (default)
   Look the request up. On a miss, build it once using the library's shared
   raw cache, store it, and return it.
``local``
   Build into ``output_dir`` only, without a library, as before.
``offline``
   Look up only and raise :class:`smhi2epw.library.LibraryMiss` on a miss. Nothing is
   downloaded, so this suits compute jobs that read a mounted snapshot.

Rules
-----

* Stored files are never modified or removed. A file is rebuilt only for a new
  recipe version or a provisional year that has become final; the request then
  points at the new file and the old one stays for anyone who recorded it.
* A year is *provisional* until three months after it ends, while SMHI may
  still revise its data. :func:`smhi2epw.get_weather` rebuilds a provisional
  file the first time it is asked for after that; offline mode returns it
  as it is.
* Concurrent callers asking for the same request wait on one operating-system
  lock, so the file is built once. The lock is released if a process dies.
* Every read checks the file against its SHA-256 and fails on a mismatch.
* Files are staged in the library and moved into place complete, so a reader
  never sees a half-written file. A missing library is an error unless
  ``create=True`` is passed, so a typo never starts an empty library.

Importing, searching and sharing
--------------------------------

:meth:`smhi2epw.WeatherLibrary.publish` adds an EPW built elsewhere, with its
``.json`` receipt if present, under the ``legacy-import`` recipe unless another
is named. :meth:`~smhi2epw.WeatherLibrary.search` filters by location, year,
recipe, kind, status, share of filled hours or distance from a point.
:meth:`~smhi2epw.WeatherLibrary.pin` records which releases or projects use a
file.

:meth:`~smhi2epw.WeatherLibrary.export` writes a selection to a zip snapshot
with its own catalogue and a ``manifest.json``. Unzipped, or mounted read-only
(for example with ``fuse-archive``), it opens with
``WeatherLibrary(path, read_only=True)`` and serves ``offline`` mode.

From the command line:

.. code-block:: bash

   smhi2epw library init weather-library
   smhi2epw 2021 gbg_2021.epw --station 71420 --library weather-library
   smhi2epw library import weather-library old_2019.epw --station 71420 --year 2019
   smhi2epw library search weather-library --year 2021
   smhi2epw library export weather-library weather-2021.zip --year 2021

With ``--library``, the compile command reuses or builds the file in the
library and copies it to ``OUTPUT``. The recipe sets the fill options, so
compile options other than the location are not used.

Limits
------

* Locations are stations or coordinates. Mapping a municipality or a building
  to a location belongs to the caller (for example the EPSM Database).
* The library is a local folder. The layout is plain files and one SQLite
  catalogue, so it can move to shared storage later; SQLite on network
  filesystems needs working file locking.
