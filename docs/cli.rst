Command-line interface
======================

The CLI and Python API execute the same compiler. Use the CLI for a single file
or shell automation, and the Python API when you need diagnostics and analysis.

Explicit station::

   smhi2epw 2023 gothenburg_2023.epw \
       --station 71420 --city Gothenburg --utc-offset 1

Automatic station selection::

   smhi2epw 2023 stockholm_2023.epw \
       --lat 59.3293 --lon 18.0686 --city Stockholm

Useful controls
---------------

``--refresh``
   Ignore cached responses for this run.

``--cache-dir``
   Choose a cache directory. An empty string disables caching.

``--radiation-station``
   Prefer measured GHI from a specific SMHI Sol station. Automatic policy
   records failures and recovers solar weather; strict policy requires it.

``--no-radiation``
   Disable automatic Sol-station discovery. STRÅNG remains the primary solar
   source and automatic policy can recover missing solar hours from ERA5.

``--radiation-station-max-distance``
   Change the default 50 km automatic pyranometer radius.

``--weather-policy automatic|strict``
   Automatic is the default. Preserve usable primary data, interpolate up to
   three hours, assess same-year donors for longer or unfillable short wind
   gaps, apply bounded daily profiles through 48 hours, then recover unresolved
   required hours from same-year ERA5. Strict has no ERA5 fallback.

``--metobs-gap-fallback``
   Permit assessed nearby meteorological donors in strict mode. Automatic
   policy already enables donor recovery. Donor-enabled strict mode uses the
   same donor-before-daily-profile precedence but does not enable reanalysis.

``--gap-fallback-max-distance-km`` and ``--gap-fallback-max-stations``
   Limit donor search to 75 km and three candidates by default.

``--provenance PATH.json``
   Choose the audit sidecar path. Automatic policy writes ``OUTPUT.epw.json``
   by default; strict policy writes a sidecar only when a path is supplied.

For example, to require the earlier failure behavior::

   smhi2epw 2023 stockholm_2023.epw --lat 59.3293 --lon 18.0686 \
       --weather-policy strict

Successful automatic compilations print a recovery summary and warnings.
Keep the sidecar with the EPW, especially when studying extremes or comparing
simulations. A complete file may include model estimates rather than local
observations; see :doc:`weather_recovery` for interpretation and source access
requirements.

The CLI returns zero on success, one for handled package failures, and two for
invalid command syntax. Error messages are written to standard error, making
the command suitable for scripts and CI jobs.

Listing stations and typical-year files
---------------------------------------

``smhi2epw stations`` lists SMHI MetObs stations with their position, active
flag and the completed years each one can supply for an AMY (all five required
parameters cover the whole year, from 1999 on). Add ``--json`` for the
versioned catalogue (schema ``smhi2epw.station-catalogue``), ``--active-only``
to drop closed stations, and ``--output FILE`` to save it. It makes one bulk
request per parameter and reuses the ``--cache-dir`` cache.

``smhi2epw tmy --json`` lists links to Climate.OneBuilding.org TMYx files for
one country (``--country``, default ``SWE``), one file per station with the
newest period (``--all-periods`` for every period). It reads OneBuilding's own
KML station index at run time (``--index-url``; default: the WMO Region 6,
Europe index) and caches it for a week, so new OneBuilding files appear
without changes to smhi2epw. Positions are OneBuilding's station positions.
If the index cannot be fetched, a bundled snapshot of the Swedish rows from an
older copy of the index is used, and each entry says so in ``index_source``;
``--no-fallback`` turns this off. smhi2epw never downloads or redistributes
the files; fetch them from OneBuilding under its terms. Matching a site to a
file is left to the caller.

Each GitHub release also carries both lists as files, built by the release
workflow from the released wheel: ``station-catalogue.json`` (the output of
``smhi2epw stations --json``, with default ``amy_years`` per station) and
``tmy-references-swe.json`` (``smhi2epw tmy --json --country SWE``). They are
snapshots taken when the release was made, for tools such as EPSM Studio that
read release files rather than run Python. Check ``index_source`` in the TMY
list to see whether it came from the live index or the bundled snapshot.

Weather library
---------------

``--library PATH`` on the compile command reuses a file stored in a weather
library, or builds and stores it, then copies it to ``OUTPUT``; ``--recipe``
names the recipe (default ``gap-type-rule-v1``). ``smhi2epw library`` has
``init``, ``import``, ``search`` and ``export`` subcommands. See
:doc:`weather_library`.

Batch generation and morphing
-----------------------------

Use ``smhi2epw batch CONFIG.json --dry-run`` to inspect a locations × years
plan, then remove ``--dry-run`` to generate the files. Use ``smhi2epw morph``
to apply future scenarios to an existing EPW. Both accept ``--log-level`` after
the subcommand. See :doc:`morphing` for the JSON format, Java/JAR prerequisites,
scenario selection and interpretation.
