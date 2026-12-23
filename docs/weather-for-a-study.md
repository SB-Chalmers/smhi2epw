# Weather for a study

This page is for researchers who need weather files for building simulations in
Sweden. It covers choosing between an actual and a typical year, building a file
for a site, reading any EPW with the shared reader, reusing files across a study,
and how well a typical year built here matches the record it comes from.

The steps that read or build from files on disk run as a test
(`tests/test_weather_for_a_study_doc.py`). Steps that download from SMHI are
shown but not run, because they need internet access.

## Actual or typical year

| | Actual year (AMY) | Typical year (TMY) |
| --- | --- | --- |
| What it is | One real calendar year, hour by hour | Twelve real months picked from many years (ISO 15927-4) |
| Use it for | Calibrating against metered energy, a specific year, events such as a heat wave | Expected energy use in an ordinary year, comparing renovation packages |
| Built with | `compile_epw`, `get_weather` | `compile_tmy` from ten or more actual years |

When you compare packages, run every package on the same file and record the
file's SHA-256 (see [Reuse files across a study](#reuse-files-across-a-study)).

## Build an actual year for a site

A station supplies temperature, humidity, pressure and wind. Coordinates, when
you give them, set the point for STRÅNG solar radiation and the EPW location.

<!-- not run: downloads from SMHI -->
```python
from smhi2epw import EPWConfig, compile_epw

result = compile_epw(
    EPWConfig(
        year=2021,
        path="gothenburg_2021.epw",
        station_id=71420,
        city="Gothenburg",
        latitude=57.7089,
        longitude=11.9746,
    )
)
print(result.report.warnings)
```

Each file comes with a JSON receipt next to it (`gothenburg_2021.epw.json`)
that names the sources used and every hour that had to be filled. Missing hours
are filled automatically from nearby SMHI stations or same-year ERA5 through
Open-Meteo. Read the receipt before you use a file, and read
[the method limitations](limitations.rst) before you use filled weather for
calibration or event analysis. Pass `weather_policy="strict"` to stop instead
of filling.

When you give coordinates only, the nearest station with data for the year is used. If it
is more than 25 km away, the log and the quality report say which one it is and how far.
Choose another with `station_id` if it does not represent the site.

To find a station near a site, `list_stations()` returns the SMHI station
catalogue. For many places or years in one call, use `compile_amy_batch`.

## Read an EPW

`read_epw` is the reader the whole EPSM platform uses, so a file that reads here
reads the same way in EPSM Core and EPSM RC. It works offline and on EPW files
from any source.

```python
from smhi2epw import read_epw, read_epw_header
from smhi2epw.reader import ENERGYPLUS_REQUIRED_FIELDS

header = read_epw_header("gothenburg_2021.epw")
print(header.location.city, header.location.latitude, header.declared_year)

weather = read_epw(
    "gothenburg_2021.epw",
    require=ENERGYPLUS_REQUIRED_FIELDS,
    calendar_year=2021,
)
print(round(weather["dry_bulb"].mean(), 1), "°C mean")
print(len(weather), "hours")
```

`require` fails if any field EnergyPlus needs has missing values.
`calendar_year` places the hours on a real calendar and fails if the file does
not cover that year exactly. That is how you put a typical year on the
simulation year you want: a TMY has no year of its own, so `declared_year` is
`None` for it.

## Reuse files across a study

A weather library is a folder that keeps each built file once. Every simulation
in a study asks the library for its weather, so all of them use the same bytes.
`get_weather` looks a request up and builds the file only when it is missing:

<!-- not run: builds from SMHI on the first call -->
```python
from smhi2epw import WeatherLibrary, get_weather
from smhi2epw.batch import WeatherLocation

library = WeatherLibrary("weather-library", create=True)
place = WeatherLocation("gothenburg", station_id=71420)
weather_file = get_weather(place, 2021, library=library)
```

With `mode="offline"` nothing is downloaded and a missing file is an error,
which suits compute jobs that read a shared library.

Files built elsewhere can be added too. They are filed under the
`legacy-import` recipe, so they never stand in for files the library builds
itself:

```python
from smhi2epw import WeatherLibrary
from smhi2epw.batch import WeatherLocation

library = WeatherLibrary("weather-library", create=True)
place = WeatherLocation("gothenburg", station_id=71420)
library.publish("gothenburg_2021.epw", location=place, year=2021)

weather_file = library.lookup(place, 2021, recipe="legacy-import")
print(weather_file.kind, weather_file.year)
print(weather_file.sha256[:12])  # record this with your results
```

For a file the library built itself, `weather_file.quality` summarises how much
was filled: the filled share of hours, ERA5 and nearby-station hours, the
longest gap and which variables were affected. See
[the weather library](weather_library.rst) for exports and read-only snapshots.

## Build a typical year

`compile_tmy` picks, for each month, the real month that best matches the
long-term distribution of temperature, solar radiation and humidity, then uses
wind speed to choose among the closest three (ISO 15927-4). It needs at least
ten complete actual years for one place.

```python
from smhi2epw import compile_tmy
from smhi2epw.typical_year import assess_tmy

years = [f"gothenburg_{year}.epw" for year in range(2010, 2021)]
tmy = compile_tmy(years, "gothenburg_tmy.epw")
print(tmy.selection_table()["year"].head(3))  # chosen year, by month

report = assess_tmy(tmy.path, years)
temperature = report[report["parameter"] == "dry_bulb"]
print(round(temperature["bias"].abs().mean(), 2), "K mean monthly bias")
```

`assess_tmy` works on any typical year, including ones from other sources. For
each month it gives the bias against the record and the Finkelstein–Schafer
statistic next to the best and median actual year. A good typical year has
small biases and statistics close to the best year. See
[typical years](typical_year.rst) for how months are chosen and joined.

## How good is a typical year from this package?

The method was checked on a real record: 15 actual years (2009–2023) for SMHI
station 71420 Göteborg A, with solar radiation from STRÅNG. All 15 years
compiled. Annual values of the typical year against the record:

| | Mean temp (°C) | Heating degree days, base 17 °C | GHI (kWh/m²) |
| --- | ---: | ---: | ---: |
| smhi2epw TMY, 2009–2023 | 9.21 | 2924 | 990 |
| Record mean, 2009–2023 | 9.26 | 2970 | 1006 |
| Single years, lowest to highest | 6.64 to 10.60 | 2525 to 3903 | 954 to 1081 |

The typical year is 1.5 % below the record's mean heating degree days and 1.6 %
below its mean solar radiation, well inside the spread of single years. The
largest monthly temperature biases were February (+2.2 K) and December
(+1.6 K), where ISO 15927-4's equal weighting of temperature, radiation and
humidity picked a month that was not the closest on temperature alone.
OneBuilding's TMYx for the same station weights temperature more heavily and
has a lower monthly temperature bias (0.39 K against 0.89 K). Full tables:
[issue #23](https://github.com/SB-Chalmers/smhi2epw/issues/23).

What this means for a study: a typical year represents the period it was built
from, so state that period. It is not a future climate; see
[morphing](morphing.rst) for that. It also inherits the filling of its source
years, so check their receipts.

## Use the file in EPSM

Pass the path wherever EPSM asks for weather, for example
`building.evaluate(packages, weather="gothenburg_tmy.epw")` or
`epsm.Portfolio(buildings, weather="gothenburg_tmy.epw")`. The
[EPSM tutorial](https://github.com/SB-Chalmers/epsm/blob/dev/docs/tutorial.md)
shows a full study.
