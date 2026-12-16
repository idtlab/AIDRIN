# Changelog

All notable changes to AIDRIN are documented here. This project loosely follows
[Keep a Changelog](https://keepachangelog.com/) conventions.

## [2026.12.1] - 2026-12-16

### Added

- **PDC (Proactive Data Containers) input.** A `.pdc` JSON descriptor names
  objects on a running [PDC](https://github.com/hpc-io/pdc) server, and AIDRIN
  reads them with [PDCpy](https://github.com/hpc-io/PDCpy), installed
  separately against the local PDC build. Objects map to columns like Zarr
  arrays, `--selected-keys` picks
  objects, and `aidrin inventory` lists their shapes and types. CLI and
  library only. `examples/sample_data/pdc/` loads the adult sample into a PDC
  server, and `tests/unit/test_pdc_live.py` runs against a real server when one
  is available. See the PDC section of the CLI usage docs.
- **Multi-file workspace and cross-file data quality** (#335). The web
  Inspector accepts several files at once, more can be added later, and the
  top bar switches the active file. Batch Overview summarizes the workspace
  and removes individual files, and a Globus directory can be imported in one
  step. Completeness, duplicity and outliers can run on all or selected files,
  either independently or stacked into one table when the files share columns
  and dtypes. The same collection runner is available as `aidrin collection
  <config.json>`, `run_collection_metrics` in the Python API, and the
  `run_file_collection` MCP tool. Single-file checks still use the active
  file. See the file collections docs.
- **Grouped time series analysis** (#336). A new Data Quality check audits
  the timestamps of each series, identified by file or by columns such as
  station and component, against an expected sample interval. It reports
  gaps, backward jumps, repeated timestamps, and unexpected row counts or
  time spans, with the row positions involved. Nothing is sorted, filled or
  repaired. In the web app it works on one file or a multi-file selection,
  stacked or independent, and suggests the time column, format and interval
  from a preview. Also available as `aidrin run grouped-time-series`, through
  `run_metric("grouped_time_series", ...)`, and the `run_aidrin_metric` MCP
  tool. Synthetic examples are in `examples/grouped_time_series/`. See the
  grouped time series docs.

### Changed (breaking)

- **CLI exits 1 when a run fails** (#296). `aidrin run`, the bare metric form,
  `batch`, `summarize` and `data-quality` used to exit 0 even when the result
  carried `ErrorType` (a validation or processing error). They now exit 1 and
  write `Error: <ErrorType>: <message>` to stderr. The error JSON is still
  printed to stdout (and to `-o`), and summary modes print it instead of an
  empty summary. A plain `{"Error": ...}` result (the metric cannot score the
  input) and a per-metric error inside `batch` still exit 0. Scripts that
  relied on the old always-0 exit code need updating.

### Fixed

- **NaN no longer crashes the readiness PDF, `summarize` or outliers** (#348).
  All three failed with `cannot convert float NaN to integer`.
  `aidrin readiness-report --pdf-out` now renders a non-finite KPI score as
  "N/A" with an unknown status. `aidrin summarize` handles all-null
  categorical columns, common in JSON and Parquet, and reports `freq: 0` for
  them. The outliers metric leaves numerical columns with no values out of
  its scores and lists them under `"Columns without values"`, so they no
  longer turn the overall score into NaN; if no column can be scored, it
  returns an error. The web and PDF readiness reports note which columns
  were skipped.

### Security

- **HDF5 reads no longer run code from untrusted files** (#344,
  GHSA-3r7g-mq96-7hhc). PyTables unpickles certain HDF5 attributes and object
  values automatically, so opening a crafted `.h5` file could execute
  arbitrary code. AIDRIN now reads them with a restricted unpickler that
  rebuilds only value types (dates, timezones, pandas date offsets, numpy
  scalars and PyTables filters) and refuses and logs anything else. No fixed
  `tables` release exists yet (3.11.1 is the latest); upgrade once 3.12 ships.

## [2026.11.1] - 2026-11-13

### Added

- **`aidrin readiness-report` CLI** (and headless
  `run_readiness_report` / `run_readiness_report_pdf`): build the AI Data
  Readiness Report as JSON (stdout only if neither `-o` nor `--pdf-out`) and
  optional PDF (`--pdf-out`, `--pdf-mode scorecard|full`), with optional FAIR appendix via
  `--fair-metadata` / `--fair-standard` (same engine as `aidrin fair`).
  Local-only; PDF needs WeasyPrint system libraries. PDF templates, print CSS,
  and overview chart helpers live in ``aidrin.report.pdf`` / ``aidrin.report.charts``
  (shared with the web app), so ``--pdf-out`` does not import the ``web`` package.

## [2026.10.1] - 2026-10-28

### Changed (breaking)

- **FAIR metadata assessment: DCAT-US 1.1 and DataCite scores change.** Both
  standards are now scored by one checker,
  `aidrin.structured_data_metrics.fair_metadata.calculate_fair_compliance`,
  which replaces `FAIRness_dcat.py` and `FAIRness_datacite.py`.

  **DCAT-US 1.1** (labelled "DCAT" before; the check was always DCAT-US 1.1 /
  Project Open Data, not W3C DCAT): the old matcher flattened nested keys and
  matched by suffix. Object-valued `publisher` and `contactPoint` always
  failed, and `title`, `description` and `format` could be taken from a
  distribution instead of the dataset. Dataset-level keys are now read from
  the top level only, and `downloadURL`, `accessURL`, `mediaType` and `format`
  from `distribution[]`. On the bundled samples, BUTTER-E goes from 18/26 to
  20/26 and EGS_Collab_Experiment from 17/26 to 19/26.

  **DataCite** (now 4.x, checked against 4.7): REST API responses
  (`data.attributes`) are unwrapped instead of failing every check; the DOI is
  read from `doi` or a DOI-typed `identifiers` entry; `contributors` moves from
  Accessible to Reusable; Accessible now checks `url`/`contentUrl` and access
  rights; checks move from 10/1/1/7 to 8/2/4/8. New `Conformance` (mandatory
  properties) and `Structure` (ORCID, ROR, publisher, subject and funder
  identifiers) sections are added. REST bookkeeping fields (`xml`, view and
  citation counts) no longer appear in the report.

  Principle values are now short summaries (a publisher's name, a keyword
  list, "7/7 distributions") rather than raw objects.

- **Completeness — `Overall Completeness` is now column-wise.** The
  `completeness` metric's `Overall Completeness` value changed from a *row-wise*
  score (the fraction of rows with no missing value in any column) to a
  *column-wise* score (the mean of the per-column non-missing rates, equivalently
  `1 - df.isnull().mean().mean()`).

  **Why:** the row-wise definition counted a row as incomplete if *any* single
  cell was missing, so the score collapsed toward `0` on wide datasets even when
  every column was individually near-complete — misleading for the per-column
  scores the metric reports. The column-wise definition is the mean of those
  per-column scores and degrades gracefully.

  **Impact:** any consumer reading `result["Overall Completeness"]` will see a
  different (generally higher) number when missing values are scattered across
  columns. The two are equal only when the dataset is fully complete or when
  every missing cell falls in the same rows.

  Example — two columns each 50% complete, missing in *different* rows:
  - before (row-wise): `0.0`
  - after (column-wise): `0.5`

  The interim keys `Overall Completeness (row-wise)` and
  `Overall Completeness (column-wise)` (present briefly on this branch) were
  removed in favor of the single `Overall Completeness` key.

### Added

- **DCAT-US 3.0 support in the FAIR metadata assessment.** Single DCAT-US 3.0
  dataset records (GSA's JSON Schema) are detected and scored, with
  `Conformance` for the four required properties. Versioning and series
  properties are shown under `Other`, unscored. A DCAT catalog is rejected
  with a message to upload one dataset record.

- **RO-Crate support in the FAIR metadata assessment.** RO-Crate 1.2
  `ro-crate-metadata.json` files are detected and scored on the root data
  entity (found through the descriptor's `about`), with `Conformance` (the
  1.2 MUSTs and SHOULDs) and `Structure` (typed Files, ORCID and ROR
  identifiers, provenance actions). Web-only checks are reported as
  `Not applicable` for local crates instead of failing. Other versions are
  assessed with the 1.2 rules and labelled as such.

- **Croissant support and auto-detection in the FAIR metadata assessment.**
  MLCommons Croissant 1.0 and 1.1 files (from Hugging Face, Kaggle, OpenML)
  are scored for FAIR, with `Conformance` (the nine required properties),
  `Structure` (checksums, typed fields, record-set keys) and a `RAI
  Documentation` section that lists the 20 Responsible AI properties as
  declared or not, without scoring them. The standard is now detected by
  default (`auto` in the web form, `aidrin fair`, the library and MCP), and
  every result reports it under `Standard`. The web form accepts `.jsonld`.

- **FAIR metadata assessment from the CLI, Python library and MCP server.** The
  FAIR check was web-only. It is now `aidrin fair <metadata.json> --standard
  dcat-us-1.1|datacite [--summary] [-o path]` (local-only),
  `aidrin.calculate_fair_compliance(path_or_dict, standard)`, and the MCP tool
  `check_fair_compliance`. It reads only the metadata file, never a dataset.

- **New data-quality completeness metrics** (CLI, Python library, batch, MCP,
  Globus, and web UI):
  - `row_level_completeness` — % of rows whose *required* columns are all
    non-null (param: `required_columns`).
  - `feature_coverage_ratio` — % of features whose non-null rate meets a
    threshold (param: `threshold`, default `0.9`).
  - `temporal_completeness` — % of expected time intervals present (params:
    `timestamp_column`, `frequency` default `"D"`). Computes present/expected
    counts arithmetically (grid-flooring for fixed offsets, period bucketing for
    anchored offsets like `W`/`ME`/`QE`/`YE`) rather than materializing the full
    interval set — correct for anchored frequencies and safe for fine ones
    (`s`/`ms`/… no longer hang on long spans).
  - `null_count_trend` — null counts grouped by a batch column, to spot quality
    regressions (params: `batch_column`, optional `target_columns`).
  - `duplicity_by_features` — duplicate rows computed using only selected
    feature columns, with counts, percentage, and the largest duplicate groups
    (param: `duplicate_columns`).

- **New "Data Structure" pillar** (CLI, Python library, batch, MCP, Globus, and
  web UI), under a new `data-structure` category with a matching web panel:
  - `constant_feature_count` — count of columns with a single distinct
    value, along with each constant column's value (no params). Null is
    treated as a value like any other, so an all-null column counts as
    constant.
  - `max_pairwise_correlation` — strongest absolute pairwise (Pearson)
    correlation between features, flagging redundant/collinear columns; returns
    the max, the most-correlated pair, the top pairs, and a heatmap.
  - `skewness` — per-feature skewness (distribution asymmetry) with a bar chart.
  - `kurtosis` — per-feature excess kurtosis (Fisher's definition; tail
    heaviness) with a bar chart.

  All four are available in the web UI under the "Data Structure" sidebar tab.
  `max_pairwise_correlation`, `skewness`, and `kurtosis` operate on the
  numeric, non-constant columns.

- **`-o`/`--output` on `run`, `batch`, `data-quality`, and `summarize`.**
  Previously only `agentic run` could write its JSON report to a file; the
  other commands only wrote to stdout, so a report path had to come from a
  shell redirect (`aidrin data-quality f.csv --detail > audit/pre.json`) —
  invisible to any tool that records the command line, and therefore not a
  recorded output of the run. `-o`/`--output` writes the same result to disk
  (creating parent directories as needed) while still printing to stdout,
  with the same semantics as `agentic run -o`.

- **`aidrin inventory <file>`** classifies an HDF5/Zarr file's on-disk layout
  (`empty` / `single_dataset` / `multi_dataset` / `legacy`) and lists its
  datasets/arrays, without reading the file as a table. Useful before trusting
  `data-quality`/`run`/`summarize` on a structured file whose datasets might
  not actually represent one table (e.g. simulation fields on a mesh that
  happen to share a length). `run`, `data-quality`, and `summarize` now also
  refuse (non-zero exit, naming the layout and pointing at `aidrin inventory`)
  instead of silently flattening an HDF5 file classified `multi_dataset` when
  no `--selected-keys` was given — previously only Zarr refused this way; HDF5
  returned an empty result silently.

### Fixed

- **Datasets with array-valued columns no longer break the summary or
  duplicity.** Object columns holding arrays/lists/dicts — routine in parquet,
  HDF5 and JSON (e.g. a per-node measurement array) — are unhashable, and
  `nunique()` / `value_counts()` / `duplicated()` all hash. This raised
  `TypeError: unhashable type: 'numpy.ndarray'`, which surfaced as a failed web
  summary ("An internal error occurred") and made the `duplicity` metric — and
  therefore the whole `aidrin data-quality` bundle — unusable on such files.

  Normalization now lives in a shared helper,
  `aidrin/file_handling/hashable_utils.py` (`make_hashable`, `hashable_series`,
  `hashable_frame`, `safe_nunique`), used by both the duplicity metric and the
  web summary route. Values are converted to nested tuples, which preserves
  equality so distinct-counting and duplicate detection stay correct.
  `duplicity._make_hashable` remains as an alias for backwards compatibility.

- **`differential-privacy`'s noisy CSV write is now visible and controllable.**
  `add_laplace_noise`/`return_noisy_stats` wrote `noisy/noisy_data.csv`
  relative to the process's working directory on every run, with no CLI
  option and no mention of the path in the result — silent for any tool that
  only records the command. The result now always includes the resolved
  `"Noisy file path"` when a file is written, and `aidrin run
  differential-privacy` gained `--noisy-output <path>` (write there instead)
  and `--no-noisy-output` (skip the write). The library default
  (`save_output=True`, writing to `./noisy/noisy_data.csv`) is unchanged for
  existing callers.

- **The agent skill's metrics index no longer contradicts its own
  reference entry.** `reference/metrics.md` listed `differential-privacy` as
  "(currently unavailable)" in the category index while documenting its full
  syntax and a working example further down — an agent that only read the
  index would skip a metric the CLI actually runs.
