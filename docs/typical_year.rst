Typical years (ISO 15927-4)
===========================

:func:`smhi2epw.compile_tmy` builds a typical meteorological year from actual
years that smhi2epw has already compiled for one place. It follows
ISO 15927-4:2005, *Hourly data for assessing the annual energy use for heating
and cooling*, which picks whole real months rather than averaging hours, so
the typical year keeps realistic day-to-day weather.

.. code-block:: python

   from smhi2epw import EPWConfig, compile_epw, compile_tmy
   from smhi2epw.typical_year import assess_tmy

   paths = []
   for year in range(2010, 2024):
       config = EPWConfig(year, f"goteborg_{year}.epw", station_id=71420)
       paths.append(compile_epw(config).output_path)

   result = compile_tmy(paths, "goteborg_tmy.epw")
   print(result.selection_table())
   report = assess_tmy(result.output_path, paths)

Method
------

For each calendar month, and for each of three primary parameters (dry-bulb
temperature, global horizontal irradiance and relative humidity):

1. Daily means are taken for every day of that month in every year.
2. The long-term cumulative distribution ranks all ``N`` daily means of the
   month from all years: ``Phi(x) = K(x) / (N + 1)``, where ``K(x)`` counts the
   daily means not greater than ``x``.
3. Each single month ranks its own ``n`` daily means: the ``k``-th smallest has
   ``F = k / (n + 1)``.
4. The Finkelstein-Schafer statistic ``FS = sum |F - Phi|`` over the days of
   that month measures how far the single month is from the long-term
   distribution.
5. Years are ranked by ``FS`` for each parameter, smallest first, and the
   three ranks are added.
6. Of the three years with the lowest total rank, the one whose mean wind speed
   for the month is closest to the mean over all years is chosen.

Ties keep the earlier year, so the same inputs always give the same file.

Joining months
--------------

Months taken from different years meet with a jump, and the standard asks for
the hours either side of each join to be smoothed. Here the 16 hours around
each such join (8 before and 8 after) of dry-bulb temperature, dew point, relative humidity, pressure and
wind speed are replaced by a straight line between the hour before and the
hour after that window. Solar fields, wind direction, sky cover and the other
fields are kept as observed: solar fields because a join falls at midnight,
wind direction because it is circular. Dry bulb and dew point are interpolated
with the same weights, so dew point never rises above dry bulb. Relative
humidity is interpolated on its own and can differ slightly from the value the
interpolated temperatures imply. Consecutive months from the same year are
left untouched.

The output file
---------------

The typical year always has 8760 hours. A leap year's 29 February counts in the
statistics but is not written. The EPW year column keeps each month's source
year, the data period is ``1/1`` to ``12/31`` without years (so
:attr:`smhi2epw.reader.EPWHeader.declared_year` is ``None``), the location source is
``SMHI-TMY``, and ``COMMENTS 1`` names the method, the year range and the year
chosen for each month. ``COMMENTS 2`` is copied from the first input because it
carries the data attribution. Design conditions, typical and extreme periods
and ground temperatures are left empty.

The file is written to a temporary name and then published. By default an
existing file is never replaced; pass ``overwrite=True`` to replace it. The
written file is read back with :func:`smhi2epw.read_epw` before the result is
returned.

Inputs and limits
-----------------

* Inputs must be complete single actual years for one place (latitude and
  longitude within ``location_tolerance_deg``, 0.1 degree by default), with no
  missing values in the fields used.
* ISO 15927-4 asks for at least ten years of data, so ``min_years`` is 10 by
  default. Lower it only for teaching or tests.
* A typical year inherits the quality of its inputs. Months that relied heavily
  on gap recovery (see :doc:`weather_recovery`) can still be picked. Check the
  provenance of the source years before using the result.
* A typical year represents the period it was built from. It is not a
  projection; use :doc:`morphing` for future climates.

Checking a typical year
-----------------------

:func:`smhi2epw.typical_year.assess_tmy` compares any typical year, from this package or
elsewhere, with the actual years it should represent. For each month and for
temperature, irradiance, humidity and wind speed it reports the typical-year
mean, the record's mean, lowest and highest monthly means, the bias, and the
``FS`` statistic of the typical month next to the best and median ``FS`` among
the actual years. A well-built typical year has small biases and ``FS`` values
near the record's best.

The test suite checks the method on synthetic records where the answer is
known: the central year is picked when years differ only by an offset, wind
speed decides among equally ranked years, the leap day is used but not written,
joins are linear and keep dew point below dry bulb, unchanged months keep their
source text, and the written file passes the reader's validation.

References
----------

* ISO 15927-4:2005. *Hygrothermal performance of buildings — Calculation and
  presentation of climatic data — Part 4: Hourly data for assessing the annual
  energy use for heating and cooling.* International Organization for
  Standardization.
* Finkelstein, J. M., and Schafer, R. E. (1971). Improved goodness-of-fit
  tests. *Biometrika*, 58(3), 641--645.
