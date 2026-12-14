Reproducing a weather file
==========================

A weather file can be rebuilt byte for byte from three things: the smhi2epw
release, the raw provider responses it used, and its configuration. The
receipt written next to each EPW (``weather.epw.json``) records all three.

What the receipt records
------------------------

``package_version`` and ``pvlib_version``
   The installed versions.
``recovery_method``
   Name, version and parameters of the gap-recovery method
   (see :doc:`weather_recovery`).
``configuration``
   Every :class:`smhi2epw.EPWConfig` field used.
``raw_responses``
   URL and SHA-256 of every provider response the compilation read, with
   ``raw_response_receipts_complete`` saying whether the list is complete.
``source_code_sha256``
   SHA-256 of each module of the installed package.
``epw_sha256``
   SHA-256 of the EPW written.

Steps
-----

1. Install the release that made the file, from PyPI or its Git tag::

      pip install "smhi2epw==<package_version>"
      # or: pip install "git+https://github.com/SB-Chalmers/smhi2epw@v<package_version>"

   For the morphing extra, the ``constraints/`` folder pins tested dependency
   versions.
2. Keep the raw cache folder the file was built with (``cache_dir``, or
   ``raw/smhi`` in a weather library). Cached
   responses never expire unless ``cache_ttl`` is set, so archiving that folder
   alongside the study is enough to rebuild without the network.
3. Rebuild with the same configuration and the cache, without ``refresh``::

      smhi2epw 2021 rebuilt.epw --station 71420 --cache-dir path/to/cache

4. Compare ``sha256sum rebuilt.epw`` with ``epw_sha256`` in the original
   receipt, and the new receipt's ``source_code_sha256`` and
   ``recovery_method`` with the original's.

The test suite checks this end to end: it compiles from recorded provider
responses, then compiles again from the cache alone with every network request
refused, and requires identical EPW bytes.

Limits
------

* SMHI revises recent observations during quality control, and providers can
  change archived data. A rebuild *without* the original cache can therefore
  differ even with the same release; the receipt's response hashes show which
  inputs changed.
* A file built with ``refresh=True`` or a short ``cache_ttl`` read fresh
  responses; only the cache from that run reproduces it.
* Receipts from custom clients without compilation-scoped recording say so in
  ``raw_response_receipts_incomplete_reason``.
