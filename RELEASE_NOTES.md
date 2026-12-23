# Unreleased

## A distant weather station is reported

- When only coordinates are given and the nearest SMHI station with data is more than
  25 km away, the log and the quality report name the station and its distance. The
  weather values do not change (#68).

## Printouts

- `EPWConfig` prints as one short line with its year, output file and station, and names
  the next step, `compile_epw(config)`. It used to print every field (#59).

## Documentation

- [Weather for a study](docs/weather-for-a-study.md) is a researcher guide: actual or
  typical year, building a file for a site, reading EPWs, reusing files through the
  library, building and checking a typical year, and the Göteborg typical-year check.
  Its offline steps run as a test (#56).

## Renamed or removed

File, folder and worker arguments have the names the other EPSM packages use. These are
clean breaks with no aliases (#62).

| Old | Use instead |
| --- | --- |
| `EPWConfig(output_path=...)`, `config.output_path` | `EPWConfig(path=...)`, `config.path` |
| `EPWConfig(max_workers=...)` | `EPWConfig(workers=...)` |
| `result.output_path` on the results of `compile_epw`, `compile_tmy` and `morph_epw` | `result.path` |
| `compile_tmy(..., output_path=...)` | `compile_tmy(..., path=...)` |
| `compile_amy_batch(..., output_dir=...)`, `plan_amy_batch(..., output_dir=...)` | `directory=...` |
| `morph_epw(source_path, output_dir, config)` | `morph_epw(source_path, directory, config)` |
| `get_weather(..., output_dir=...)` | `get_weather(..., directory=...)` |

The command line (`--output`, `--max-workers`, `output_dir` in a batch plan file) and the
keys in provenance receipts and batch manifests (`output_path`, `max_workers`) are unchanged,
so existing files and scripts keep working.

The top level of `smhi2epw` is now a short list: `get_weather`, `compile_epw`,
`compile_tmy`, `compile_amy_batch`, `morph_epw`, `read_epw`, `read_epw_header`,
`list_stations`, `WeatherFile`, `WeatherLibrary`, `EPWConfig` and `Smhi2EpwError`. The
other names are imported from their modules. The objects are the same; only the import
line changes, and there are no deprecated aliases (#52).

| Old name, as `smhi2epw.<name>` | Use instead |
| --- | --- |
| `BatchResult`, `plan_amy_batch`, `WeatherLocation` | `smhi2epw.batch.<name>` |
| `CatalogueStation`, `StationCatalogue`, `usable_years` | `smhi2epw.catalogue.<name>` |
| `DataGapError`, `IngestionError`, `ValidationError` | `smhi2epw.errors.<name>` |
| `StationMeta` | `smhi2epw.ingestion.<name>` |
| `LibraryMiss` | `smhi2epw.library.<name>` |
| `MorphConfig`, `MorphingError`, `MorphResult` | `smhi2epw.morphing.<name>` |
| `DataPeriod`, `ENERGYPLUS_REQUIRED_FIELDS`, `EPW_COLUMNS`, `EPWHeader`, `EPWLocation`, `GroundTemperatures` | `smhi2epw.reader.<name>` |
| `tmy_references`, `TmyReference` | `smhi2epw.tmy.<name>` |
| `assess_tmy`, `MonthSelection`, `TmyResult` | `smhi2epw.typical_year.<name>` |

## Other changes

`ProcessingReport.solar_source` now names what most hours use. A year of supplied
STRÅNG DNI with a few Erbs fallback hours keeps `measured+strang_partition` (or
`strang`) instead of switching to the `+erbs` label. The fallback hours are counted in
the new `ProcessingReport.erbs_fallback_hours` (#63).

`read_epw` is about 2.4× faster (0.18 s to 0.07 s for an 8760-hour file). It converts
numeric fields with NumPy and checks calendar dates without a per-row loop. The frames,
dtypes and error messages are unchanged (#58).

The PyPI publish job in `release.yml` now runs in the GitHub environment `pypi`, like
the other EPSM packages, so PyPI's trusted publisher can be limited to that
environment and a reviewer can be required before publishing (#30).

Printing a `CompileResult` gives one line with the file, row count, station and
filled share, ending with the next step (`read_epw(result.path)`).
`MorphResult` and `BatchResult` printouts also end with a next step (#26).

`compile_epw` no longer raises pandas 4 deprecation warnings (`DatetimeIndex.dayofyear`,
`DataFrame.drop(inplace=True)`) (#43).

`read_epw` is now the shared EPW reader for the EPSM packages (#25).
`calendar_year=` indexes the rows by the hours of a chosen year and fails unless
the file covers it exactly. `require=` fails on missing values in named fields;
`ENERGYPLUS_REQUIRED_FIELDS` lists the ones EnergyPlus needs. The frame carries
the parsed header and the SHA-256 of the bytes it read. `read_epw_header` parses
location, ground temperatures and data periods without the hourly rows.
`attrs["header"]` now holds the header lines exactly as written. Top-level names
are imported on first use, so reading a file no longer loads pvlib or requests.
`read_epw` also accepts an open text stream, so a caller that already holds the
file's text parses exactly those bytes; `attrs["source_path"]` is then `None` (#34).

The gap-recovery method is frozen for this release as `smhi2epw-gap-recovery`
version 1 (#24). Every receipt records its name, version and parameters under
`recovery_method`, and a test pins the parameters. A new
[reproducibility guide](docs/reproducibility.rst) explains how to rebuild a file
byte for byte from the release and its raw cache, which the test suite checks.

`compile_tmy` builds a typical year from ten or more actual years with the
ISO 15927-4 method (#23): the most typical real month is picked for each
calendar month and the joins are smoothed. `assess_tmy` compares any typical
year with the record it should represent. See the
[typical-year guide](docs/typical_year.rst).

Each GitHub release now attaches `station-catalogue.json` and
`tmy-references-swe.json`, built from the released wheel, for tools that read
release files instead of running Python (#20).

- Automatic mode: solar outages longer than 3 hours go to the next source
  (STRÅNG for a measured-GHI outage, otherwise ERA5) instead of daily profiles.
  Their length is measured before fully dark hours are zeroed; previously night
  split a week-long outage into daytime pieces that were each filled by
  repeating a nearby day, so ERA5 was never reached.
- Automatic mode: general-weather outages longer than 48 hours skip assessed
  donors and go to ERA5. Strict mode keeps donors at any length.
- Both limits are set in `constants.py` and recorded in every receipt. They
  raise the gap-recovery method to `smhi2epw-gap-recovery` version 2; see
  `docs/weather_recovery.rst`.

# Release 1.4.0 — station catalogue and TMY references

`list_stations()` and `smhi2epw stations --json` describe available SMHI MetObs
stations: ID, name, position, elevation, active flag and per-parameter record
spans, as versioned JSON. `usable_years()` returns the years a station can
supply; its defaults follow AMY compilation and can be relaxed for recovery.
`tmy_references()` and `smhi2epw tmy --json` read Climate.OneBuilding.org's
station index at run time and list links to its TMYx files for a country,
without hosting them.

# Release 1.3.0 — batch weather and morphing

Generate AMY batches across locations and years with retained artifact and
provenance manifests. Optional SSP/RCP morphing uses the existing providers and
Future Weather Generator integration. Source calendars remain distinct from
future climate periods; missing tools and damaged outputs fail explicitly.
See the [morphing guide](docs/morphing.rst) for prerequisites and scientific limits.

# Release 1.2.0 — 15 October 2026

Weather acquisition, station selection, cache/recovery decisions and EPW publication. Library compilation no longer configures an output handler automatically.

Libraries emit through Python's standard logging without configuring output.
Instrumented operations accept optional keyword-only `log_context`; identifiers
stay separate from scientific inputs, saved models and cache keys. INFO shows
major stages; DEBUG adds decisions and timing. Standalone commands support
`--log-level`, including `OFF`, where the package provides a command.

The EPSM application configures the combined stderr and optional DEBUG JSONL
output with `configure_logging`; `enabled=False` disables both destinations.
Existing callers and supported older collaborator signatures remain supported.
No new mandatory dependency is introduced by the logging implementation.

The coordinated release was requested for manual review and local validation
because GitHub refused to start several hosted jobs due to account billing.
Hosted checks that did not run are not counted as passes. See the
[coordinated verification record](https://github.com/SB-Chalmers/epsm_development/blob/main/docs/logging-verification.md)
for exact tested revisions, executed checks and remaining limitations.
