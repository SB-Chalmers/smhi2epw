Public API reference
====================

The symbols below form the supported application-facing interface.

.. automodule:: smhi2epw

Compiler
--------

.. autoclass:: smhi2epw.EPWConfig
   :members:

.. autoclass:: smhi2epw.compiler.CompileResult
   :members:

.. autofunction:: smhi2epw.compile_epw

Reader
------

.. autofunction:: smhi2epw.read_epw

.. autodata:: smhi2epw.reader.EPW_COLUMNS

.. autodata:: smhi2epw.reader.ENERGYPLUS_REQUIRED_FIELDS

.. autofunction:: smhi2epw.read_epw_header

.. autoclass:: smhi2epw.reader.EPWHeader
   :members:

.. autoclass:: smhi2epw.reader.EPWLocation

.. autoclass:: smhi2epw.reader.GroundTemperatures
   :members:

.. autoclass:: smhi2epw.reader.DataPeriod

Typical years
-------------

.. autofunction:: smhi2epw.compile_tmy

.. autofunction:: smhi2epw.typical_year.assess_tmy

.. autoclass:: smhi2epw.typical_year.TmyResult
   :members:

.. autoclass:: smhi2epw.typical_year.MonthSelection

Weather library
---------------

.. autofunction:: smhi2epw.get_weather

.. autoclass:: smhi2epw.WeatherLibrary
   :members: lookup, publish, search, pin, pins, export, raw_cache

.. autoclass:: smhi2epw.WeatherFile

.. autoexception:: smhi2epw.library.LibraryMiss

.. autodata:: smhi2epw.library.RECIPES
   :no-value:

Station catalogue and TMY references
------------------------------------

.. autofunction:: smhi2epw.list_stations

.. autofunction:: smhi2epw.catalogue.usable_years

.. autoclass:: smhi2epw.catalogue.StationCatalogue
   :members:

.. autoclass:: smhi2epw.catalogue.CatalogueStation
   :members:

.. autofunction:: smhi2epw.tmy.tmy_references

.. autoclass:: smhi2epw.tmy.TmyReference
   :members:

Weather batches and morphing
----------------------------

.. autoclass:: smhi2epw.batch.WeatherLocation
   :members:

.. autofunction:: smhi2epw.batch.plan_amy_batch

.. autofunction:: smhi2epw.compile_amy_batch

.. autoclass:: smhi2epw.batch.BatchResult
   :members:

.. autoclass:: smhi2epw.morphing.MorphConfig
   :members:

.. autofunction:: smhi2epw.morph_epw

.. autoclass:: smhi2epw.morphing.MorphResult
   :members:

.. autoclass:: smhi2epw.morphing.MorphingError
   :show-inheritance:

Station and diagnostics
-----------------------

.. autoclass:: smhi2epw.ingestion.StationMeta
   :members:

.. autoclass:: smhi2epw.processing.ProcessingReport
   :members:

Exceptions
----------

.. autoclass:: smhi2epw.Smhi2EpwError
   :show-inheritance:

.. autoclass:: smhi2epw.errors.IngestionError
   :show-inheritance:

.. autoclass:: smhi2epw.errors.DataGapError
   :show-inheritance:

.. autoclass:: smhi2epw.errors.ValidationError
   :show-inheritance:
