.. _cli_usage:

CLI Usage
=========

For explicit multi-file selection and independent or stacked table analysis,
see the :ref:`file_collections` pilot and its ``aidrin collection`` command.

Quick Start
-----------

.. code-block:: bash

   # Fast data quality assessment (completeness, duplicates, outliers)
   aidrin data-quality /path/to/sample_dataset.csv

   # List all available metrics
   aidrin list

   # Run a single metric
   aidrin run completeness /path/to/sample_dataset.csv

   # Run a batch of metrics from a YAML config
   aidrin batch /path/to/my_project/batch_config.yaml

   # Full AI Data Readiness Report (JSON; optional PDF)
   aidrin readiness-report /path/to/sample_dataset.csv -o report.json

----

Processing Various File Formats
-------------------------------

Most formats (CSV, Parquet, Excel, JSON, NPZ) load as a single table with no extra options. The
formats below need a few extra notes: some hold several arrays or trees that you choose from, and
PDC keeps its data on a running server rather than in a file.

The repository ships samples of these formats in ``examples/sample_data/``, so you can try any of
them directly:

.. code-block:: bash

   aidrin data-quality examples/sample_data/csv/adult.csv
   aidrin data-quality examples/sample_data/parquet/adult.parquet
   aidrin data-quality examples/sample_data/xlsx/adult.xlsx
   aidrin data-quality examples/sample_data/json/adult.json
   aidrin data-quality examples/sample_data/npz/adult.npz

HDF5 and Zarr
~~~~~~~~~~~~~

HDF5 and Zarr files typically contain multiple arrays as datasets. A file that holds a single
table, such as one written by pandas, loads directly. Otherwise, select compatible 1D arrays with
``--selected-keys`` (comma-separated paths):

.. code-block:: bash

   aidrin inventory examples/sample_data/h5/adult.h5
   aidrin data-quality examples/sample_data/h5/adult.h5

   aidrin run completeness /path/to/store.zarr --selected-keys age,income
   aidrin summarize /path/to/file.h5 --selected-keys S1/X,S1/Y

Local web upload does not accept ``.zarr`` directories; use the CLI or library. Multi-dimensional
grids are not auto-flattened, so select 1D (or a single 2D) arrays only. Unsure whether an HDF5/Zarr
file is really one table? Run ``aidrin inventory <file>`` first (see :ref:`cli_inventory`). See
:ref:`cli_installation` to install Zarr support.

.. _cli_pdc:

PDC (Proactive Data Containers)
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

`Proactive Data Containers (PDC) <https://github.com/hpc-io/pdc>`_ is a high-performance, natively
parallel, object-centric data management framework that supports flexible, scalable and efficient
data movement across diverse memory and storage systems. PDC maintains data with an *object*
abstraction. PDC servers manage data movement between memory and storage layers. They also manage
extensive object metadata to identify the data objects and describe them with user-defined
attributes. Users operate on objects directly rather than worrying about data stored in files.

PDC has three main abstractions: ``objects``, ``containers``, and ``regions``. *Objects* store the
data, *containers* are a metadata abstraction for grouping related objects, and *regions* are
subsets of *objects*. PDC uses the Message Passing Interface (MPI) for data movement in parallel
environments.

Processing PDC data with AIDRIN
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

AIDRIN reads data objects through a small JSON descriptor with the ``.pdc`` extension that names
those objects. The following example names three objects belonging to a container named
``census``:

.. code-block:: json

   {
       "objects": ["age", "income", "score"],
       "container": "census",
       "pdc_tmpdir": "/path/to/pdc_tmp"
   }

``objects`` is required. ``container`` is optional and only checked for existence.
``pdc_tmpdir`` is the directory holding the server's ``server.cfg``, which ``pdc_server`` writes
there when it starts. Use the same ``PDC_TMPDIR`` the server was started with; you do not need to
create the file yourself. A relative path is resolved against the descriptor's directory. If
``pdc_tmpdir`` is omitted, AIDRIN uses the ``PDC_TMPDIR`` environment variable, falling back to
PDC's own default ``./pdc_tmp``. AIDRIN checks for a reachable server there before connecting and
reports an error if there is none.

Installing PDCpy and running AIDRIN
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

AIDRIN reads the objects with `PDCpy <https://github.com/hpc-io/PDCpy>`_, PDC's official Python
interface. PDCpy compiles against your PDC installation, so install it with ``PDC_DIR`` and
``MERCURY_DIR`` set and PDC's ``lib`` directory on ``LD_LIBRARY_PATH``. PDC does not support
Windows. Objects become columns under the same rules as Zarr: one object of up to 2 dimensions,
or 1D objects of equal length. Use ``--selected-keys`` to choose objects from the descriptor.

.. code-block:: bash

   export PDC_DIR=/path/to/pdc/install MERCURY_DIR=/path/to/mercury/install
   export LD_LIBRARY_PATH=$PDC_DIR/lib:$MERCURY_DIR/lib:$LD_LIBRARY_PATH
   pip install PDCpy
   aidrin inventory /path/to/census.pdc
   aidrin data-quality /path/to/census.pdc --selected-keys age,income

Trying the bundled adult dataset with PDC
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

To try it on the bundled adult dataset, start a PDC server, load the dataset's numeric columns
into it, then read them back through the ``adult.pdc`` descriptor next to the script. The
``pdc_server`` binary comes with your PDC build (see the build instructions in the
`PDC repository <https://github.com/hpc-io/pdc>`_). Start it in its own terminal and leave it
running, using the same ``PDC_TMPDIR`` in both terminals:

.. code-block:: bash

   # Terminal 1: start the server (it writes server.cfg into PDC_TMPDIR)
   export PDC_TMPDIR=/path/to/pdc_tmp
   mpiexec -n 1 $PDC_DIR/bin/pdc_server

   # Terminal 2: load the sample and run AIDRIN against it
   export PDC_TMPDIR=/path/to/pdc_tmp
   python examples/sample_data/pdc/load_adult.py
   aidrin data-quality examples/sample_data/pdc/adult.pdc

Logging and limitations
^^^^^^^^^^^^^^^^^^^^^^^

PDC's own log output goes to stderr, limited to warnings and errors; set ``PDC_DEBUG=1`` to see
its full INFO logging as well.

``.pdc`` descriptors work only in the CLI and the library. The local web upload does not offer
them. Only one PDC client can run per host at a time unless it is launched with MPI (each non-MPI
client binds port 8000), so do not read from PDC in two AIDRIN processes on the same machine at
once. If your own Python code initializes PDCpy before calling AIDRIN, AIDRIN refuses to read
through that connection, since PDCpy cannot report which server it is connected to; let AIDRIN
connect instead.

ROOT
~~~~

ROOT (``.root``) files are supported via ``uproot`` (a core dependency). A single-TTree file
loads like any other tabular format. Array-valued branches (per-event sequences such as
``vector<float>``) cannot be represented as tabular columns: they are excluded from metrics,
and the exclusion is disclosed in the summarize output (a ``dropped_columns`` entry, also
printed by ``--summary``) and in the web readiness report:

.. code-block:: bash

   aidrin summarize examples/sample_data/root/sample.root --summary
   aidrin data-quality examples/sample_data/root/sample.root
   aidrin run completeness examples/sample_data/root/sample.root

----

Sample Dataset
--------------

All examples on this page use a single CSV file. You can also find ready-to-use sample
datasets in ``examples/sample_data/`` in the repository.

For the following example, run the following Python snippet
once to generate a synthetic datasets yourself — then substitute ``/path/to/sample_dataset.csv`` with the
actual path where you saved it:

.. code-block:: python

   import pandas as pd

   data = {
       "age":          [34, 28, 42, 31, 25, 34, 38, 45, 29, 33],
       "income":       [75000, 45000, 95000, 55000, 35000, 75000, 85000, 950000, 42000, None],
       "credit_score": [720, 650, 780, 690, 600, 720, 750, 800, 620, 700],
       "education":    ["bachelor","high_school","master","bachelor","high_school",
                        "bachelor","bachelor","master","bachelor","bachelor"],
       "gender":       ["male","female","male","female","male","male","female","male","female","male"],
       "ethnicity":    ["white","hispanic","asian","black","white","white","asian","white","hispanic","black"],
       "zipcode":      [43201, 43201, 43202, 43202, 43203, 43201, 43203, 43204, 43204, 43205],
       "diagnosis":    ["diabetes","hypertension","diabetes","hypertension","asthma",
                        "diabetes","hypertension","asthma","diabetes","hypertension"],
       "approved":     [1, 0, 1, 1, 0, 1, 1, 1, 0, 0],
   }
   pd.DataFrame(data).to_csv("/path/to/sample_dataset.csv", index=False)

The dataset intentionally includes one duplicate row (rows 1 and 6), one missing
``income`` value (row 10), and one income outlier (row 8) so that completeness,
duplicity, and outlier metrics return non-trivial results.



----

Commands
--------

``aidrin list``
~~~~~~~~~~~~~~~

Lists all available metrics grouped by category.

.. code-block:: bash

   aidrin list

   # Filter by category
   aidrin list --category data-quality

``aidrin data-quality``
~~~~~~~~~~~~~~~~~~~~~~~

Runs the three core data quality metrics (completeness, duplicity, and outliers) in one shot and
prints a compact summary.

.. code-block:: bash

   aidrin data-quality /path/to/sample_dataset.csv

   # Output full per-feature JSON instead of summary
   aidrin data-quality /path/to/sample_dataset.csv --detail

   # Override the format inferred from the file extension
   aidrin data-quality /path/to/data --file-type .parquet

   # Write the JSON report to a file (in addition to stdout)
   aidrin data-quality /path/to/sample_dataset.csv -o /path/to/reports/data_quality.json

``aidrin summarize``
~~~~~~~~~~~~~~~~~~~~

Describes the numerical and categorical features of a dataset: dtypes, ranges,
and cardinality. Useful for deciding which columns to feed to other metrics.

.. code-block:: bash

   aidrin summarize /path/to/sample_dataset.csv

   # Human-readable table instead of JSON
   aidrin summarize /path/to/sample_dataset.csv --summary

   # Cap how many features are described
   aidrin summarize /path/to/sample_dataset.csv --max-features 20

   # Write the JSON report to a file (in addition to stdout, even with --summary)
   aidrin summarize /path/to/sample_dataset.csv -o /path/to/reports/summary.json

.. _cli_inventory:

``aidrin inventory``
~~~~~~~~~~~~~~~~~~~~

Classifies an HDF5 (``.h5``), ROOT (``.root``) or Zarr (``.zarr``) file's on-disk layout and
lists its datasets/arrays/trees, without reading the file as a table. For a PDC descriptor
(``.pdc``, see :ref:`cli_pdc`) it lists the shape and type of each object the descriptor names.
Every other supported format (CSV, Parquet, Excel, JSON, NumPy) is always read as a single table
and has no ambiguous layout to vet, so ``inventory`` only applies to HDF5/ROOT/Zarr/PDC.

.. code-block:: bash

   aidrin inventory /path/to/file.h5
   aidrin inventory /path/to/file.root
   aidrin inventory /path/to/store.zarr
   aidrin inventory /path/to/census.pdc

   # Write the JSON report to a file (in addition to stdout)
   aidrin inventory /path/to/file.h5 -o /path/to/reports/inventory.json

The ``type`` field in the output is one of:

.. list-table::
   :header-rows: 1
   :widths: 25 75

   * - Layout
     - Meaning
   * - ``empty``
     - No readable datasets/arrays.
   * - ``single_dataset``
     - One dataset/array; ``run``/``data-quality``/``summarize`` auto-read it.
   * - ``multi_dataset``
     - Incompatible or grouped layout; an explicit ``--selected-keys`` choice is required.
   * - ``legacy``
     - Multiple datasets/arrays that share a compatible shape and are auto-read as columns of
       one table. Always sanity-check the dataset list for this layout — an incidental shape
       match does not guarantee the datasets represent one table (e.g. unrelated simulation
       fields on a shared mesh).

If a file's layout is ``multi_dataset``, ``run``, ``data-quality``, and ``summarize`` refuse to
guess and exit non-zero, naming the layout and pointing back at ``aidrin inventory``:

.. code-block:: bash

   $ aidrin data-quality /path/to/ragged.h5
   Error: .h5 store '/path/to/ragged.h5' has layout 'multi_dataset' and needs an explicit
   dataset selection. Run `aidrin inventory /path/to/ragged.h5` to see the dataset/array list,
   then pass --selected-keys (CLI) or selected_keys=[...] (library) with compatible paths.

   $ aidrin data-quality /path/to/ragged.h5 --selected-keys a,b
   {...}

.. _cli_fair:

``aidrin fair``
~~~~~~~~~~~~~~~

Scores a metadata file against the FAIR principles. It reads only the metadata, never a
dataset, and runs locally (``aidrin remote fair`` is rejected). ``--standard`` defaults to
``auto``, which detects the standard; or name it: ``croissant`` (Croissant 1.0/1.1),
``rocrate`` (RO-Crate 1.2 ``ro-crate-metadata.json``), ``dcat-us-3.0`` (one DCAT-US 3.0 dataset record),
``dcat-us-1.1`` (Project Open Data) or ``datacite`` (DataCite 4.x JSON, including DataCite REST
API responses). The JSON output leaves out the chart; see :ref:`web_usage` for the checks.

.. code-block:: bash

   aidrin fair /path/to/croissant.json
   aidrin fair /path/to/crate/ro-crate-metadata.json
   aidrin fair /path/to/metadata.json --standard dcat-us-1.1

   # Per-principle table with the checks that failed
   aidrin fair /path/to/datacite.json --standard datacite --summary

   # Write the JSON report to a file (in addition to stdout, even with --summary)
   aidrin fair /path/to/metadata.json --standard dcat-us-1.1 -o /path/to/reports/fair.json

``--summary`` prints, for example:

.. code-block:: text

   BUTTER-E.json (DCAT-US 1.1 (Project Open Data)): 20/26 FAIR checks passed
     Findable         5/6  missing: theme
     Accessible       6/6
     Interoperable    2/6  missing: conformsTo, references, language, temporal
     Reusable         7/8  missing: rights

.. _cli_readiness_report:

``aidrin readiness-report``
~~~~~~~~~~~~~~~~~~~~~~~~~~~

Builds the **AI Data Readiness Report** for a tabular dataset: the same five
automated sections as the web report (Dataset Overview, Data Quality, Impact on
AI, Fairness & Bias, Data Governance). JSON goes to stdout only when neither
``-o``/``--output`` nor ``--pdf-out`` is set. With ``-o``, JSON is written to
that file; with ``--pdf-out``, a PDF is written (and stdout stays silent even
without ``-o``). Optional FAIR appendix via ``--fair-metadata`` (same engine and
``--fair-standard`` values as :ref:`cli_fair`). FAIR is omitted when no metadata
path is given; missing FAIR never blocks the PDF. For HDF5/Zarr multi-array
stores use ``--selected-keys`` (same as ``summarize`` / ``data-quality``); for
formats the built-in readers do not cover, pass ``--loader``.

This command is **local-only** (``aidrin remote readiness-report`` is rejected).
PDF export uses the shared ``aidrin.report.pdf`` templates and WeasyPrint (no
``web`` package import). PDF export needs WeasyPrint's native libraries; see
:ref:`web_installation` if rendering fails. By default, noisy
WeasyPrint/fontTools logs during ``--pdf-out`` are suppressed; pass
``-v``/``--verbose`` to keep them.

.. code-block:: bash

   # JSON to stdout only when no -o / --pdf-out is given
   aidrin readiness-report /path/to/sample_dataset.csv
   aidrin readiness-report /path/to/sample_dataset.csv -o /path/to/reports/readiness.json

   # Scorecard PDF (default) or full PDF with section charts (no JSON on stdout)
   aidrin readiness-report /path/to/sample_dataset.csv \
     --pdf-out /path/to/reports/readiness.pdf
   aidrin readiness-report /path/to/sample_dataset.csv \
     -o /path/to/reports/readiness.json \
     --pdf-out /path/to/reports/readiness-full.pdf \
     --pdf-mode full

   # Optional FAIR appendix (Croissant, RO-Crate, DCAT-US, or DataCite metadata)
   aidrin readiness-report /path/to/sample_dataset.csv \
     --fair-metadata /path/to/metadata.json \
     --fair-standard auto \
     -o /path/to/reports/readiness.json \
     --pdf-out /path/to/reports/readiness.pdf

   # Include chart payloads in the JSON (large); PDF full mode builds charts itself
   aidrin readiness-report /path/to/sample_dataset.csv --viz -o /path/to/reports/readiness-viz.json

   # HDF5 / Zarr: pick arrays; or use a custom loader for unsupported formats
   aidrin readiness-report /path/to/store.h5 --selected-keys age,income -o /path/to/reports/readiness.json
   aidrin readiness-report /path/to/data.nc --loader ./loaders/nc.py:to_table -o /path/to/reports/readiness.json

``aidrin run``
~~~~~~~~~~~~~~

Runs a single metric. Use ``aidrin run <metric> -h`` to see required arguments for that metric.

.. code-block:: bash

   # General form
   aidrin run <metric-name> /path/to/sample_dataset.csv [metric-specific args]

   # Shortcut: omit the "run" subcommand
   aidrin <metric-name> /path/to/sample_dataset.csv [metric-specific args]

Examples:

.. code-block:: bash

   # Data quality (no extra args needed)
   aidrin run completeness /path/to/sample_dataset.csv
   aidrin run duplicity /path/to/sample_dataset.csv
   aidrin run outliers /path/to/sample_dataset.csv

   # Validate paths stored in manifest columns against files on this machine
   aidrin run file-reference-validation /path/to/manifest.csv "path,image_path" \
     --base-dir /data/project --max-results 100

   # Match complete target names with a regular expression
   aidrin run file-reference-validation /path/to/manifest.csv '.*_path' \
     --target-match regex --base-dir /data/project

   # Data structure (no arguments needed)
   aidrin run constant-feature-count /path/to/sample_dataset.csv
   aidrin run max-pairwise-correlation /path/to/sample_dataset.csv
   aidrin run skewness /path/to/sample_dataset.csv
   aidrin run kurtosis /path/to/sample_dataset.csv

   # Audit existing unit metadata and emit the canonical sidecar on stdout
   aidrin run variable-unit-validation /path/to/sample_dataset.csv

   # Apply resolutions from a sidecar and revalidate it
   aidrin run variable-unit-validation /path/to/sample_dataset.csv \
     --unit-metadata-file /path/to/sample_dataset.units.json

   # Data quality (completeness family — arguments are passed as named --flags)
   aidrin run row-level-completeness /path/to/sample_dataset.csv --required-columns "income,credit_score"
   aidrin run duplicity-by-features /path/to/sample_dataset.csv --duplicate-columns "income,credit_score"
   aidrin run feature-coverage-ratio /path/to/sample_dataset.csv --threshold 0.9
   aidrin run null-count-trend /path/to/sample_dataset.csv --batch-column zipcode
   # temporal-completeness needs a datetime column; --frequency is one of: ms, s, min, h, D, W, ME, QE, YE (default D)
   aidrin run temporal-completeness /path/to/timeseries.csv --timestamp-column timestamp --frequency D

   # Custom criteria outliers with simple valid-value rule shorthand
   aidrin run outliers-custom /path/to/sample_dataset.csv \
     --rule "score >= 0 && score <= 1"

   # Custom criteria outliers with inline valid-value rules JSON for compound rules
   aidrin run outliers-custom /path/to/sample_dataset.csv \
     '[{"id":"valid-age","target":"age","target_type":"column","criteria":{"type":"range","min":0,"max":120}}]' \
     --max-outliers 100

   # Custom criteria outliers with a reusable JSON rules file
   aidrin run outliers-custom /path/to/sample_dataset.csv \
     --rules-file examples/custom_outlier_rules.json

   # Impact on AI
   aidrin run correlations /path/to/sample_dataset.csv "age,income,credit_score"
   aidrin run feature-relevance /path/to/sample_dataset.csv "gender,education" "age,income,credit_score" approved

   # Fairness & bias
   aidrin run class-imbalance /path/to/sample_dataset.csv approved
   aidrin run statistical-rates /path/to/sample_dataset.csv approved gender
   aidrin run representation-rate /path/to/sample_dataset.csv "gender,ethnicity"

   # Data governance / privacy
   aidrin run k-anonymity /path/to/sample_dataset.csv "age,zipcode,gender"
   aidrin run l-diversity /path/to/sample_dataset.csv "age,zipcode" diagnosis
   aidrin run t-closeness /path/to/sample_dataset.csv "age,zipcode" diagnosis
   aidrin run entropy-risk /path/to/sample_dataset.csv "age,zipcode,gender"
   aidrin run hipaa-compliance /path/to/sample_dataset.csv "age,zipcode,diagnosis"
   aidrin run differential-privacy /path/to/sample_dataset.csv "age,income" 1.0

   # Write the JSON report to a file (in addition to stdout)
   aidrin run completeness /path/to/sample_dataset.csv -o /path/to/reports/completeness.json

For custom criteria outliers, ``--rule``, ``rules-json``, and ``--rules-file``
describe expected valid values. Values that do not satisfy those conditions are
flagged as outliers. A rules file is a UTF-8 JSON array using the same rule
objects accepted inline; see ``examples/custom_outlier_rules.json``. Supply
exactly one rule source. Repeat ``--rule`` to add multiple simple column rules.
The shorthand supports same-target conditions joined by ``&&``. Use inline JSON
or a rules file for ``OR``, ``NOT``, nested criteria, HDF5 targets, or regex
target matching. Set ``"target_match": "regex"`` to apply one rule to every
target whose complete name matches ``target``; each resolved target has its own
summary and preview rows. Use
``--max-outliers 0`` or ``--max-export-rows 0`` when you want unlimited preview
or export rows.

To check same-row consistency between numeric columns, use a JSON ``compare``
condition. For a dataset containing ``lower`` and ``upper`` columns:

.. code-block:: bash

   aidrin run outliers-custom /path/to/bounds.csv \
     --rules-file examples/cross_variable_outlier_rules.json

The example requires ``lower <= upper``. Comparisons use an exact
``other_target`` column name and support ``<``, ``<=``, ``>``, ``>=``, ``==``, and
``!=``, including inside nested boolean criteria. They accept finite numbers and
numeric strings in tabular files. Missing operands follow ``allow_missing``;
other unusable operands are outliers. Use JSON rather than the ``--rule``
shorthand for comparisons. The same file can be selected through the web
inspector's **Select JSON file** option. See :ref:`python_api` for the Python
API and detailed operand and result semantics.

File-reference validation accepts a comma-separated target list for exact matching.
With ``--target-match regex``, the target argument is one complete regular-expression
pattern, so commas inside quantifiers such as ``{1,3}`` are preserved. Use a list in
the Python API or batch configuration when multiple regex patterns are needed.
Relative references are resolved from ``--base-dir``, or from the manifest's
directory when that option is omitted. A valid reference must resolve to a regular
file on the machine running AIDRIN. The result includes complete/partial scan counts,
occurrence-level invalid reasons, and one metadata record per resolved file with
size, owner when available, creation time when supported by the operating system,
and modification time. ``--scan-limit`` is unlimited when omitted or set to ``0``;
``--max-results 0`` returns unlimited detail records.

The CLI, batch runner, and headless Python API intentionally do not apply the
web server's configured root allowlist. They run with the invoking account's
filesystem permissions and can inspect any path that account can access.

``differential-privacy`` always writes the noised data to disk unless told not to. By default it
writes ``./noisy/noisy_data.csv`` relative to the current directory and echoes the resolved path
back as ``"Noisy file path"`` in the result; ``--noisy-output <path>`` writes there instead, and
``--no-noisy-output`` skips the write entirely:

.. code-block:: bash

   aidrin run differential-privacy /path/to/sample_dataset.csv "age,income" 1.0 \
     --noisy-output /path/to/reports/noisy.csv

   aidrin run differential-privacy /path/to/sample_dataset.csv "age,income" 1.0 --no-noisy-output

Options available on all ``run`` subcommands:

.. list-table::
   :header-rows: 1
   :widths: 25 75

   * - Flag
     - Description
   * - ``-v``, ``--verbose``
     - Show progress output while the metric runs
   * - ``-o``, ``--output``
     - Path to write the JSON report to (in addition to stdout)

``aidrin batch``
~~~~~~~~~~~~~~~~

Runs a set of metrics defined in a JSON or YAML config file. Useful for reproducible pipelines.

.. code-block:: bash

   aidrin batch /path/to/my_project/batch_config.yaml
   aidrin batch /path/to/my_project/batch_config.yaml -v          # verbose
   aidrin batch /path/to/my_project/batch_config.yaml --viz       # keep visualization data

Results are printed as JSON to stdout, and can also be written to a file with ``-o``/``--output``:

.. code-block:: bash

   aidrin batch /path/to/my_project/batch_config.yaml -o /path/to/reports/results.json

A shell redirect (``> results.json``) also works, but the path is then invisible to any tool
that only records the command line, rather than a recorded argument of the run — prefer
``-o``/``--output`` when that matters.

**Config file format (YAML):**

.. code-block:: yaml

   file-path: /path/to/sample_dataset.csv
   file-type: .csv

   metrics:
     - completeness
     - duplicity
     - outliers
     - class-imbalance

   target-column: approved

For HDF5/Zarr multi-array stores, add ``selected-keys`` (list or comma-separated string)
with compatible 1D paths, for example ``selected-keys: [age, income]``.

For a file manifest, batch configuration accepts dashed or underscored forms and
list or comma-separated targets:

.. code-block:: yaml

   file-path: /path/to/manifest.csv
   metrics:
     - file-reference-validation
   path-targets:
     - .*_path
   target-match: regex
   base-dir: /data/project
   max-results: 100
   scan-limit: 0

Variable-unit validation accepts either a complete inline sidecar or a sidecar
file resolved on the execution host. See :ref:`variable_unit_validation` for
the canonical schema and audit-and-repair workflow:

.. code-block:: yaml

   file-path: /path/to/sample_dataset.csv
   metrics:
     - variable-unit-validation
   unit-metadata-file: /path/to/sample_dataset.units.json

**Example** — fairness analysis on the sample dataset:

.. code-block:: yaml

   # /path/to/my_project/fairness_config.yaml

   file-path: /path/to/sample_dataset.csv
   file-type: .csv

   metrics:
     - statistical-rates
     - representation-rate
     - class-imbalance

   target-column: approved
   sensitive-attribute-column: ethnicity
   columns:
     - gender
     - ethnicity

.. code-block:: bash

   aidrin batch /path/to/my_project/fairness_config.yaml -o fairness_results.json

.. _cli_add_custom_module:

``aidrin add-custom-module``
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Scaffolds a new custom metric module in a directory of your choice. Custom metrics live
entirely outside the AIDRIN package — you own the file.

.. code-block:: bash

   aidrin add-custom-module my_audit --dir /path/to/my_project

This creates ``/path/to/my_project/my_audit.py`` with a ``metric()`` and a ``remedy()`` method.
Edit those methods to add your logic, then run by passing the file path directly. The dataset
may be CSV, Parquet, Excel, HDF5, JSON, or NPZ — the format is detected from the file extension,
or set explicitly with ``--file-type``:

.. code-block:: bash

   aidrin run custom /path/to/my_project/my_audit.py /path/to/sample_dataset.csv metric    # run the metric
   aidrin run custom /path/to/my_project/my_audit.py /path/to/sample_dataset.csv remedy    # run the remedy
   aidrin run custom /path/to/my_project/my_audit.py /path/to/sample_dataset.parquet metric --file-type parquet

The remedy output is always saved as a CSV, regardless of the input format, to a ``remedy_data/``
folder next to the module file (``/path/to/my_project/remedy_data/my_audit_remedy.csv``).

``aidrin add-custom-loader``
~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Scaffolds a trusted user data loader that returns a ``pandas.DataFrame``. Use this for
formats AIDRIN does not read natively yet (for example ROOT ``.root`` files via
``uproot``), or when you need a custom reshape before metrics run.

.. code-block:: bash

   aidrin add-custom-loader my_ingest --dir /path/to/my_project/loaders

This creates ``/path/to/my_project/loaders/my_ingest.py`` with a ``load(path, **kwargs)``
stub. Implement the body so it returns a non-empty DataFrame, then pass the loader on any
read command:

.. code-block:: bash

   aidrin run completeness /path/to/store.zarr --loader /path/to/my_project/loaders/my_ingest.py:load
   aidrin summarize /path/to/sample.root --loader ./examples/custom_loaders/root_ttree_loader.py:load
   aidrin data-quality /path/to/data.nc --loader ./loaders/nc.py:to_table

Batch YAML accepts the same contract:

.. code-block:: yaml

   file-path: /path/to/sample.root
   loader: ./examples/custom_loaders/root_ttree_loader.py:load
   metrics:
     - completeness

Library API:

.. code-block:: python

   from aidrin.headless.api import run_metric, summarize_dataset

   run_metric("completeness", "sample.root", loader="loaders/root_ttree_loader.py:load")
   summarize_dataset("sample.root", loader="loaders/root_ttree_loader.py:load")

**Security:** loader scripts execute in-process with full Python access (same trust model as
custom metrics and the agentic ``paths.data_loader``). Only run trusted scripts. The web
interface's Custom Loader tab is off by default; see :ref:`web_installation`.

**Errors:** failures always name the loader file, dataset file, and cause (missing file,
import error, exception inside ``load``, or non-DataFrame return). They never look like a
silent built-in reader miss.

**ROOT note:** AIDRIN's built-in ``rootReader`` is still a stub. Until a real ROOT reader
ships, use a custom loader with ``uproot`` (install it yourself). See
``examples/custom_loaders/root_ttree_loader.py``.

Exit codes
~~~~~~~~~~

``run``, the bare metric form, ``batch``, ``summarize`` and ``data-quality`` exit
**1** when the run fails, so scripts and CI can check the exit code. A failed
local run still prints its JSON (with ``Error`` and ``ErrorType`` keys) to stdout,
and to the ``-o`` file if given, and also writes ``Error: <ErrorType>: <message>``
to stderr. A failed ``aidrin remote`` run writes only the stderr line: it leaves
stdout empty and does not create the ``-o`` file (see :doc:`remote`).
In summary mode (``data-quality`` without ``--detail``, ``summarize --summary``)
the error JSON is printed instead of the summary.

For example, a column name that is missing from the dataset or an invalid
coverage threshold is a validation error and exits **1**.

Two kinds of result exit **0**:

- A metric that cannot score the input returns a plain ``{"Error": ...}`` with no
  ``ErrorType`` (for example, "No numerical features found in the dataset"). That
  is a valid answer, not a failed run.
- In ``batch``, a failure inside one metric shows up under that metric's key in
  the JSON; the batch itself still succeeds. A ``batch`` exits 1 only when the
  whole run fails.

Bad arguments exit **2**.

----

Available Metrics
-----------------

``aidrin list`` prints the current catalogue, grouped by category, with the
required arguments for each metric:

.. code-block:: bash

   aidrin list
   aidrin list --category data-governance

For the equivalent web interface and Python library names, see
:ref:`metric_names`. For what each metric measures, see :ref:`web_usage`.

----

Headless Python API
-------------------

All CLI metrics are also available as a Python API for use in notebooks or scripts:

.. code-block:: python

   from aidrin.headless import (
       run_metric,
       run_data_quality,
       run_batch_metrics,
       run_readiness_report,
       run_readiness_report_pdf,
   )
   from aidrin.headless import HeadlessConfig

   # Single metric
   result = run_metric("completeness", "/path/to/sample_dataset.csv")

   # Full readiness report (same sections as ``aidrin readiness-report``)
   report = run_readiness_report("/path/to/sample_dataset.csv")
   pdf_bytes = run_readiness_report_pdf(
       "/path/to/sample_dataset.csv",
       mode="scorecard",
       fair_metadata="/path/to/metadata.json",
   )

   # Custom criteria outliers
   result = run_metric(
       "outliers-custom",
       "/path/to/sample_dataset.csv",
       rules_json='[{"id":"valid-age","target":"age","target_type":"column","criteria":{"type":"range","min":0,"max":120}}]',
       max_outliers=100,
   )

   # File references stored in selected columns
   result = run_metric(
       "file-reference-validation",
       "/path/to/manifest.csv",
       path_targets=["path", "image_path"],
       target_match="exact",
       base_dir="/data/project",
       max_results=100,
   )

   # Fast data quality bundle
   result = run_data_quality("/path/to/sample_dataset.csv")

   # Batch from config
   config = HeadlessConfig.from_file("/path/to/my_project/batch_config.yaml")
   result = run_batch_metrics(config)

The custom outlier rules in CLI and Python calls define valid values; values
that fail the rule are reported in the outlier preview/export rows.

For the per-metric functional API (``from aidrin import calculate_completeness``),
see :ref:`python_api`.

----

.. _agentic_integration:

Agentic Evaluation (ADROIT: Agentic Data Readiness via Orchestrated Intelligent Toolkit)
-------------------------------------------------------------------------------------------

The **agentic evaluation** component extends the AIDRIN CLI with a question-answering layer for
domain-aware data readiness assessment. Where the ``aidrin`` CLI runs quantitative, metric-driven
evaluations, the agentic component lets you pose natural-language questions about your data against
a body of domain literature — papers, regulatory documents, standards — and receive evidence-backed
answers along with actionable remediation recommendations.

.. note::

   The agentic component is an optional extra (``aidrin[agentic]``) because it requires LLM API
   access and additional dependencies not needed for standard CLI or web interface use.
   See :ref:`cli_installation` for installation instructions.


How It Works
~~~~~~~~~~~~

Each question is processed through a five-stage pipeline:

1. **Data Profiler** — loads the dataset and computes compact summary statistics (row/column
   counts, means, missing-value ratios, top categories) to give the LLM structural context about
   the data.

2. **Vector Retriever** — searches a pre-built FAISS vector index of your domain literature (PDFs,
   text files) to retrieve the most relevant passages for each question. When retrieval is
   disabled, the LLM answers from its own knowledge and the dataset profile alone.

3. **Code Executor** — uses the retrieved passages and dataset profile to prompt an LLM to write
   executable Python/pandas code, then runs that code directly against the dataset. A self-healing
   loop automatically repairs failing code, up to a configurable number of attempts
   (``executor.max_attempts``).

4. **Complexity Scorer** — classifies each query as ``easy``, ``moderate``, or ``hard`` based on
   three dimensions: profile dependency, domain-knowledge dependency, and code complexity.

5. **Remediation Generator** — synthesises concrete, domain-grounded remediation recommendations
   for each finding, citing the same domain literature used during retrieval.

Multiple questions are processed in parallel via a configurable thread pool
(``retrieval.max_workers``). Results are printed to stdout and optionally written to a JSON file.


Commands
~~~~~~~~

Two subcommands are available under ``aidrin agentic``:

.. code-block:: bash

   # Build (or rebuild) the vector index from your domain literature
   aidrin agentic build-index -c /path/to/my_project/config.yaml

   # Run the full evaluation pipeline
   aidrin agentic run -c /path/to/my_project/config.yaml -o /path/to/my_project/results.json

   # Run without rebuilding the index (use an existing one)
   aidrin agentic run -c /path/to/my_project/config.yaml --skip-vector -o results.json

All paths in ``config.yaml`` are resolved relative to the config file itself, so your project
directory can live anywhere on disk.

.. list-table::
   :header-rows: 1
   :widths: 25 75

   * - Flag
     - Description
   * - ``-c`` / ``--config``
     - Path to the YAML config file **(required)**
   * - ``-o`` / ``--output``
     - Path to write JSON results (optional; results are always printed to stdout regardless)
   * - ``--skip-vector``
     - Skip rebuilding the vector index and use the existing one (``run`` only)
   * - ``-v`` / ``--verbose``
     - Print vector build progress to stderr

.. warning::

   **The embedding model must not change between** ``build-index`` **and** ``run``.

   If a different ``llm.embedding_model`` is set in the config when ``run`` is executed,
   AIDRIN will raise an error immediately. To switch models, re-run ``build-index`` with the new model before calling ``run``.


Quickstart: UCI Power Consumption Dataset
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

This end-to-end example uses the
`UCI Individual Household Electric Power Consumption
<https://archive.ics.uci.edu/dataset/235/individual+household+electric+power+consumption>`_
dataset — a real-world time-series dataset of ~2 million minute-level household energy readings.

Step 1: Add the dataset
^^^^^^^^^^^^^^^^^^^^^^^

The repository includes a ready-to-use example project at
``examples/agentic/power_consumption/``. Download
``household_power_consumption.zip`` from the UCI link above, extract it, and place the ``.txt``
file in the ``data/`` subdirectory:

Step 2: Add domain literature
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

Download papers that cite the dataset (published 2016–2026) in the link above. Create a
``sources/`` directory inside the example project and place the PDFs there. It is not
included in the repository:

.. code-block:: bash

   mkdir -p examples/agentic/power_consumption/sources

Your example project directory should then look like this:

.. code-block:: text

   examples/agentic/power_consumption/
   ├── config.yaml          ← pre-configured, ready to use
   ├── loader.py            ← handles the semicolon-separated .txt format
   ├── data/
   │   ├── metadata.txt                          ← included in repo
   │   └── household_power_consumption.txt       ← add this
   └── sources/
       ├── paper1.pdf                            ← add one or more PDFs here
       └── ...

Step 3: Configure your provider and API key
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

The agentic pipeline is built around **one provider for the whole run — OpenRouter or LBL
CBORG, never both**. A single ``llm`` block sets the endpoint, the chat model, and the
embedding model; every stage (retrieval, execution, complexity scoring, remediation, and
``build-index``) uses that same ``base_url``/``model``/``embedding_model``, so there's nothing
to configure per stage.

Pick one provider and export the matching key:

.. code-block:: bash

   # OpenRouter
   export OPENROUTER_API_KEY="sk-or-..."

   # — or — LBL CBORG
   export CBORG_API_KEY="sk-cborg-..."

AIDRIN infers which key to use from ``llm.base_url`` — ``OPENROUTER_API_KEY`` if it points at
``openrouter.ai``, ``CBORG_API_KEY`` if it points at ``cborg.lbl.gov``. The included
``config.yaml`` is pre-configured for OpenRouter; switch ``llm.base_url`` (and, if needed,
``llm.model``/``llm.embedding_model`` to names available on that provider) to use CBORG instead:

.. code-block:: yaml

   # examples/agentic/power_consumption/config.yaml

   llm:
     base_url: "https://openrouter.ai/api/v1"   # or "https://api.cborg.lbl.gov"
     model: "openai/gpt-oss-120b"                  # chat backend for every stage below
     embedding_model: "openai/text-embedding-3-large"   # used by build-index + retrieval

   paths:
     data_loader: "./loader.py:load_dataset"
     metadata_csv: "./data/metadata.txt"

   profiling:
     full_summary: false

   vector_store:
     sources:
       - ./sources
     chunk_size: 1000
     chunk_overlap: 200
     vector_store_name: power_consumption_index

   retrieval:
     enabled: true
     max_workers: 4
     top_k: 3
     question:
       - "Which European Union regulation is cited as requiring that the consequences of profiling be informed to the data subject? Return the name of the regulation as a string."
       - "Return True if more than 80% of the data is resampled to align with the widely adopted industry standards for smart meter technology to reduce behavioral noise. Return False if not."

   executor:
     enabled: true
     max_attempts: 5
     temperature: 0.0

   complexity_scorer:
     enabled: true

   remediation:
     enabled: true
     context_chars: 3000

Step 4: Build the vector index
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

Run this once. Re-run only when your literature changes:

.. code-block:: bash

   aidrin agentic build-index -c examples/agentic/power_consumption/config.yaml

Step 5: Run the pipeline
^^^^^^^^^^^^^^^^^^^^^^^^

.. code-block:: bash

   aidrin agentic run \
     -c examples/agentic/power_consumption/config.yaml \
     -o examples/agentic/power_consumption/results.json

On subsequent runs, skip rebuilding the index with ``--skip-vector``:

.. code-block:: bash

   aidrin agentic run \
     -c examples/agentic/power_consumption/config.yaml \
     --skip-vector \
     -o examples/agentic/power_consumption/results.json

Results are printed to stdout and written to ``examples/agentic/power_consumption/results.json``. Each result includes the question,
the answer, the retrieved passages that informed it, the generated code (if applicable), a
complexity classification, and remediation recommendations.


Using Your Own Dataset
~~~~~~~~~~~~~~~~~~~~~~

Follow the same steps, substituting your own dataset and literature.

Step 1: Set up your project directory
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

.. code-block:: text

   ~/my_project/
   ├── config.yaml
   ├── loader.py
   ├── data/
   │   ├── my_data.csv          # your dataset
   │   └── metadata.txt         # column-level descriptions (plain text or CSV)
   └── sources/                 # domain literature to index (PDF or TXT)
       ├── reference.pdf
       └── standards.txt

Step 2: Define your custom data loader
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

Implement ``loader.py`` in your project directory with a function ``load_dataset`` that returns a ``pandas.DataFrame`` of your dataset.
This gives you full control over loading logic, and support for any file format.:

.. code-block:: python

   # ~/my_project/loader.py
   import pandas as pd
   from pathlib import Path

   def load_dataset() -> pd.DataFrame:
       return pd.read_csv(Path(__file__).parent / "data/my_data.csv")

Then reference it in ``config.yaml`` via ``paths.data_loader`` (see Step 4). For datasets that
require more complex loading — multiple files, Parquet, HDF5, etc. — replace the body of
``load_dataset`` with whatever logic you need; the only requirement is that it returns a
``pandas.DataFrame``.

Step 3: Add domain literature
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

Place your domain literature (PDFs, text files) in ``sources/`` and your dataset in ``data/``.

Step 4: Configure your provider and write a config file
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

As in the quickstart above, pick **one** provider — OpenRouter or CBORG, not both — and export
the matching key:

.. code-block:: bash

   export OPENROUTER_API_KEY="sk-or-..."
   # — or —
   export CBORG_API_KEY="sk-cborg-..."

Then create ``config.yaml``. The single ``llm`` block (``base_url``/``model``/``embedding_model``)
is used by every stage — retrieval, execution, complexity scoring, remediation, and
``build-index``:

.. code-block:: yaml

   # ~/my_project/config.yaml

   llm:
     base_url: "https://openrouter.ai/api/v1"   # or "https://api.cborg.lbl.gov"
     model: "openai/gpt-oss-120b"
     embedding_model: "openai/text-embedding-3-large"

   paths:
     data_loader: "./loader.py:load_dataset"   # module:function relative to config dir
     metadata_csv: "./data/metadata.txt"

   profiling:
     full_summary: false

   vector_store:
     sources:
       - ./sources
     chunk_size: 1000
     chunk_overlap: 200
     vector_store_name: my_project_index # name for the FAISS index that will be created

   retrieval:
     enabled: true
     max_workers: 8
     top_k: 3
     question:
       - "Does the age feature satisfy the HIPAA Safe Harbor de-identification standard?"

   executor:
     enabled: true
     max_attempts: 5
     temperature: 0.0

   complexity_scorer:
     enabled: true

   remediation:
     enabled: true
     context_chars: 3000

Step 5: Build the index and run
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

.. code-block:: bash

   aidrin agentic build-index -c ~/my_project/config.yaml
   aidrin agentic run -c ~/my_project/config.yaml -o ~/my_project/results.json

Grouped time-series auditing
----------------------------

See :ref:`grouped_time_series` for numeric elapsed-time and datetime examples,
sequence parameters, output fields, and scope.
