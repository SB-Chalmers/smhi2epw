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

.. autodata:: smhi2epw.EPW_COLUMNS

.. autodata:: smhi2epw.ENERGYPLUS_REQUIRED_FIELDS

.. autofunction:: smhi2epw.read_epw_header

.. autoclass:: smhi2epw.EPWHeader
   :members:

.. autoclass:: smhi2epw.EPWLocation

.. autoclass:: smhi2epw.GroundTemperatures
   :members:

.. autoclass:: smhi2epw.DataPeriod

Typical years
-------------

.. autofunction:: smhi2epw.compile_tmy

.. autofunction:: smhi2epw.assess_tmy

.. autoclass:: smhi2epw.TmyResult
   :members:

.. autoclass:: smhi2epw.MonthSelection

Weather library
---------------

.. autofunction:: smhi2epw.get_weather

.. autoclass:: smhi2epw.WeatherLibrary
   :members: lookup, publish, search, pin, pins, export, raw_cache

.. autoclass:: smhi2epw.WeatherFile

.. autoexception:: smhi2epw.LibraryMiss

.. autodata:: smhi2epw.library.RECIPES
   :no-value:

Station catalogue and TMY references
------------------------------------

.. autofunction:: smhi2epw.list_stations

.. autofunction:: smhi2epw.usable_years

.. autoclass:: smhi2epw.StationCatalogue
   :members:

.. autoclass:: smhi2epw.CatalogueStation
   :members:

.. autofunction:: smhi2epw.tmy_references

.. autoclass:: smhi2epw.TmyReference
   :members:

Weather batches and morphing
----------------------------

.. autoclass:: smhi2epw.WeatherLocation
   :members:

.. autofunction:: smhi2epw.plan_amy_batch

.. autofunction:: smhi2epw.compile_amy_batch

.. autoclass:: smhi2epw.BatchResult
   :members:

.. autoclass:: smhi2epw.MorphConfig
   :members:

.. autofunction:: smhi2epw.morph_epw

.. autoclass:: smhi2epw.MorphResult
   :members:

.. autoclass:: smhi2epw.MorphingError
   :show-inheritance:

Station and diagnostics
-----------------------

.. autoclass:: smhi2epw.StationMeta
   :members:

.. autoclass:: smhi2epw.processing.ProcessingReport
   :members:

Exceptions
----------

.. autoclass:: smhi2epw.Smhi2EpwError
   :show-inheritance:

.. autoclass:: smhi2epw.IngestionError
   :show-inheritance:

.. autoclass:: smhi2epw.DataGapError
   :show-inheritance:

.. autoclass:: smhi2epw.ValidationError
   :show-inheritance:
