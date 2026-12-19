.. _usage:
.. _web_usage:

Web Application Usage
=====================

Overview
--------

AIDRIN can be used as a web application at `aidrin.org <https://aidrin.org>`_ or installed locally (see :ref:`Web Application Installation <web_installation>`). Both share the same codebase, but the web application is hosted on a server, eliminating the need to manage dependencies or background services like Redis, Celery, or Flask. The web interface provides a user-friendly way to evaluate datasets across six dimensions of data readiness for AI: **Data Quality**, **Impact of Data on AI**, **Fairness and Bias**, **Data Governance**, **Understandability and Usability**, and **Data Structure**. Each dimension includes specific metrics to assess dataset readiness.

Web Application Workflow
~~~~~~~~~~~~~~~~~~~~~~~~

To use the AIDRIN web application:

1. **Upload a Data File**:
   - Navigate to the inspector page at `demo.aidrin.org <https://demo.aidrin.org/inspector>`__, or ``http://127.0.0.1:5000/inspector`` if running locally.
   - Upload a dataset (e.g., CSV file like ``adult.csv``) via the web interface. You can download the sample dataset from the `UCI Machine Learning Repository <https://archive.ics.uci.edu/ml/datasets/adult>`_.
   - The file is processed server-side.

2. **Select a Data Readiness Dimension**:
   - From the homepage, choose one of the six dimensions to evaluate.
   - Each dimension offers specific metrics, detailed below.

3. **Choose Metrics and Configure Parameters**:
   - Select the desired metrics for the chosen dimension.
   - Specify any required parameters (e.g., column names for analysis).
   - AIDRIN processes the dataset and generates results.

4. **View Results and Download Report**:
   - Results include downloadable data summary statistics and visualizations (e.g., histograms, bar charts, heatmaps).
   - A JSON report summarizing the results is available for download.
   - Return to the homepage to select another dimension or upload a new dataset.

5. **Tell AIDRIN What You Plan to Do (Optional)**:
   - After a dataset loads, a modal asks what you are preparing it for and suggests which checks matter most. See `Intent & Recommendations`_ below.

6. **AI Explanations (Optional)**:
   - With the ``llm`` extra installed, each metric result can carry a short AI-generated interpretation. See `AI Explanations`_ below.

Data Readiness Dimensions and Metrics
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Below are the six dimensions, their associated metrics, the methods used, and the outputs generated.

Data Quality
^^^^^^^^^^^^

Evaluates the quality of the dataset through metrics that assess completeness, duplicates, and outliers,
as well as row-level completeness, feature coverage, temporal completeness, and null-count trends.

- **Column-Level Completeness**:

  - **Method**: Calculates the proportion of non-missing values in the dataset. The overall completeness score is the column-wise average of the per-column non-missing rates. (The underlying metric id / CLI command is still ``completeness``.)
  - **Parameters**: None (uses entire dataset).
  - **Result**: A chart with values ranging from 0 (all values missing) to 1 (no missing values) for each column in the dataset, and an overall completeness score.

- **Row-Level Completeness**:

  - **Method**: Computes the percentage of rows whose *required* columns are all non-null.
  - **Parameters**: Required columns (the columns that must all be populated for a row to count as complete).
  - **Result**: The percentage of complete rows, alongside the complete and total row counts.

- **Feature Coverage Ratio**:

  - **Method**: Computes the percentage of features whose non-null rate meets or exceeds a threshold.
  - **Parameters**: Coverage threshold in [0, 1] (default 0.9).
  - **Result**: A bar chart of feature coverage and the percentage of features meeting the threshold.

- **Temporal Completeness**:

  - **Method**: Computes the percentage of expected time intervals present between the earliest and latest timestamps at a chosen frequency.
  - **Parameters**: Timestamp column and frequency (one of ``ms, s, min, h, D, W, ME, QE, YE``; default ``D``).
  - **Result**: A timeline chart of present vs. missing intervals, with the percentage present and the expected/present counts.

- **Null Count Trend**:

  - **Method**: Counts total null cells per batch, grouped by a batch column, to spot quality regressions across batches.
  - **Parameters**: Batch column, and optional target columns (defaults to all other columns).
  - **Result**: A chart of null counts per batch.

- **Duplicates**:

  - **Method**: Identifies duplicate rows by comparing all column values. The duplicity score is the proportion of duplicate rows in the dataset.
  - **Parameters**: None (uses entire dataset).
  - **Result**: A duplicity score (0 for no duplicates).

- **Duplicates by Selected Features**:

  - **Method**: Identifies duplicate rows by comparing only the selected feature columns, rather than the whole row.
  - **Parameters**: Features to compare.
  - **Result**: Duplicate row count and percentage, plus the top 10 largest duplicate groups with their feature values and row counts.


- **Outliers**:

  - **Method**: Uses the Interquartile Range (IQR) method, calculating Q1 (first quartile), Q3 (third quartile), and IQR (Q3 - Q1). Outliers are values below `Q1 - 1.5 * IQR` or above `Q3 + 1.5 * IQR`. The outlier score is the proportion of outliers per numerical column, with an overall score averaged across columns.
  - **Parameters**: None (applies to all numerical columns).
  - **Result**: Bar chart of outlier scores per numerical column and an overall outlier score.

- **Custom Criteria Outliers**:

  - **Method**: Evaluates user-defined valid-value criteria against selected columns or HDF5 datasets. Values that do not satisfy those criteria are flagged as outliers. Criteria can use numeric ranges, regular expressions, same-row column comparisons, missing-value handling, and nested ``and``/``or``/``not`` conditions.
  - **Parameters**: Choose either manually entered rules or a JSON file containing the same top-level rules array used by the CLI and MCP server, plus maximum preview/export rows, optional scan limit, and whether to stop scanning after the preview limit is reached. Rules use exact target matching by default. The exact-name picker is searchable. In the manual editor, choose **Regex** and enter a **Target pattern** to apply a rule to every complete column or HDF5-dataset name that matches it. The target category is inferred from the loaded file; it is shown only if the file exposes more than one category. JSON rules use ``"target_match": "regex"``. Rules from either source can be saved as a reusable JSON file; the browser reads the selected source file without uploading it.
  - **Result**: Per-rule counts, compact outlier preview rows with locations and values, downloadable CSV export rows, and HDF5 aggregate summaries when applicable. A regex target produces separate results for each resolved target. Comparison violations include both operand values in previews and exports.

  In **Define conditions**, select a target and choose **Range**, **Regex**, or
  **Compare columns** for each condition. For example, select ``lower``, choose
  **Compare columns**, select **Less than or equal to**, and choose ``upper`` as
  the **Comparison column**. The summary shows ``lower <= upper``. Comparisons
  require exact column names within the same parsed table and compatible units;
  units are not converted. Finite numeric strings are accepted. Non-numeric or
  infinite operands are invalid even inside **Any** or **No** groups. Missing
  operands follow **Allow missing values**. HDF5 datasets retain Range/Regex
  controls; column comparisons are unavailable for them.

  **All**, **Any**, and **No** combine conditions as ``and``, ``or``, and
  ``not(or(...))`` respectively. **Save rules to JSON** downloads the canonical
  rules array from either manual or file mode for reuse by the web inspector,
  Python API, CLI, and MCP server. The source file is read in the browser.

  To edit an existing file, choose **Select JSON file**, select the file, then
  click **Edit file in builder**. This replaces the current manual rules after
  validating every rule. Flat All/Any groups, single conditions, and No groups
  can be edited. More deeply nested groups or advanced fields are refused with
  a visible message; the selected file and existing manual rules remain intact.
  Continue in file mode to run or save those rules without dropping any fields.

Impact of Data on AI
^^^^^^^^^^^^^^^^^^^^

Assesses how dataset features influence AI through correlation and feature relevance analysis.

- **Correlation Analysis**:

  - **Method**: For numerical columns, runs a normality check using the Shapiro–Wilk test (α = 0.05) on up to 5000 sampled rows; if the test does not reject normality it computes Pearson's correlation coefficient; otherwise it uses Spearman's rank correlation (both ranging from -1 to 1). When SciPy is unavailable, a skewness/kurtosis heuristic is used as a fallback. For categorical columns, it uses Theil's U statistic to measure association.
  - **Parameters**: Select columns for analysis (numerical and/or categorical).
  - **Result**: Heatmap visualization of correlation coefficients.

- **Feature Relevance**:

  - **Method**: Encodes categorical features using one-hot encoding and uses numerical features as-is. Computes the Pearson correlation coefficient between each feature and the target column.
  - **Parameters**: Select a target column (e.g., `'income'`) and features to analyze.
  - **Result**: Bar chart of feature importance scores relative to the target column.

Fairness and Bias
^^^^^^^^^^^^^^^^^

Evaluates potential biases in the dataset, particularly for classification tasks, through class imbalance and demographic metrics.

- **Class Imbalance**:

  - **Method**: Measures the distance between the actual class distribution and a perfectly balanced distribution using an imbalance degree score. You can select the distance metric from the provided options (e.g., Euclidean distance). Also you will have to specify the target column for analysis.
  - **Parameters**: Target column name (e.g., `'income'`). Distance metric (e.g., `'euclidean'`).
  - **Result**: Pie chart of class distribution. JSON report with imbalance degree score.

- **Representation Rates**:

  - **Method**: Calculates the proportion of each group (defined by a sensitive attribute) in the dataset.
  - **Parameters**: Sensitive attribute column (e.g., `'sex'`).
  - **Result**: Bar chart of representation rates.

- **Statistical Rates**:

  - **Method**: Computes proportions of groups (defined by a sensitive attribute) across class labels.
  - **Parameters**: Sensitive attribute column (e.g., `'sex'`) and class label column (e.g., `'income'`).
  - **Result**: Bar chart of proportions subdivided by class labels.

- **Conditional Demographic Disparity**:

  - **Method**: Measures disparity in outcomes across demographic groups, conditioned on other variables, to identify potential bias.
  - **Parameters**: Sensitive attribute column and class label column.
  - **Result**: Bar chart of disparity scores.

Data Governance
^^^^^^^^^^^^^^^

Focuses on privacy preservation through metrics that assess anonymity and disclosure risk.

- **k-Anonymity**:

  - **Method**: Calculates the minimum group size (k) sharing the same quasi-identifier values. A higher k indicates lower re-identification risk.
  - **Parameters**: List of quasi-identifier columns (e.g., `['sex', 'race']`).
  - **Result**: Histogram of equivalence class sizes.

- **l-Diversity**:

  - **Method**: Quantifies the diversity of sensitive attribute values within groups defined by quasi-identifiers. A higher l value indicates better protection against attribute disclosure.
  - **Parameters**: Quasi-identifier columns (e.g., `['sex']`) and sensitive column (e.g., `'race'`).
  - **Result**: Histogram of l-diversity values.

- **t-Closeness**:

  - **Method**: Measures the distance between the distribution of a sensitive attribute in a group and the overall dataset distribution. A lower t value indicates better privacy.
  - **Parameters**: Quasi-identifier columns (e.g., `['sex']`) and sensitive column (e.g., `'sex'`).
  - **Result**: Histogram of t-closeness values.

- **Entropy Risk**:

  - **Method**: Measures the uncertainty in identifying individuals based on quasi-identifiers. A higher entropy value indicates lower re-identification risk.
  - **Parameters**: Quasi-identifier columns (e.g., `['sex']`).
  - **Result**: Bar chart of entropy values.

- **Single Attribute Risk Score**:

  - **Method**: Markov-model risk score computed per evaluated column against an identifier column, estimating how far each attribute alone narrows down an individual.
  - **Parameters**: An ID column, and the columns to evaluate.
  - **Result**: Per-column risk scores with a visualization.

- **Multiple Attribute Risk Score**:

  - **Method**: As above, but over combinations of the evaluated columns, capturing risk that only appears when attributes are considered together.
  - **Parameters**: An ID column, and the columns to evaluate.
  - **Result**: Combined risk scores with a visualization.

- **Differential Privacy**:

  - **Method**: Adds calibrated noise to the selected columns and reports how the summary statistics shift, so you can judge the utility cost of a given privacy budget.
  - **Parameters**: Columns to noise, and the privacy budget (epsilon; the panel defaults to 0.1). A smaller epsilon means more noise and stronger privacy.
  - **Result**: Before-and-after statistics for each column with a visualization. The noised dataset is also written to ``noisy/noisy_data.csv`` on the server.

- **HIPAA Compliance**:

  - **Method**: Scans datasets for the presence of 8 out of 18 key HIPAA-regulated identifiers as defined under the `Safe Harbor method <https://www.accountablehq.com/post/what-are-the-18-hipaa-identifiers-a-clear-guide-with-examples>`_. This includes detection of direct and indirect identifiers that could enable re-identification of individuals.
  - **Identifiers Detected**: Social Security Numbers (SSNs), email addresses, phone and fax numbers, IP addresses, URLs, Vehicle Identification Numbers (VINs), and medical or account identifiers. Additionally, US postal codes are identified using geographic validation powered by `pgeocode <https://pgeocode.readthedocs.io/en/latest/>`_.
  - **Parameters**: Configuration of columns to scan or exclude.
  - **Result**: Flagged records with detected identifiers, including counts and classification by identifier type.

Understandability and Usability
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

This dimension checks whether dataset variables have usable unit metadata and
evaluates dataset metadata for compliance with the **FAIR principles** —
*Findable*, *Accessible*, *Interoperable*, and *Reusable*.

Unit Metadata Audit and Repair
''''''''''''''''''''''''''''''

- **Method**: Audits every logical variable for a Pint-recognized unit, dimensionless ``1``, or an explicit not-applicable resolution. Native HDF5/Parquet metadata and trailing name annotations, including compact suffixes such as ``vp_m_per_s``, are preserved as observations; user resolutions can correct them without changing the dataset.
- **Parameters**: Open **Unit Metadata Audit** under Understandability. Review every unresolved, invalid, ambiguous, or conflicting variable; select **Has a physical unit**, **Dimensionless**, or **No unit applies**; and validate the edited sidecar. For a recognized physical quantity, choose from the matching common units; unrecognized variable names show the full common-unit list. Free-form entry accepts Pint-compatible expressions. Suggestions do not assign units automatically. A complete canonical sidecar can also be imported.
- **Result**: Separate classification coverage, applicable-unit coverage, and metadata-validity scores; deterministic per-variable findings; and a complete downloadable ``.units.json`` sidecar, including unresolved variables. Results use green for valid or dimensionless variables, amber for missing or ambiguous metadata, red for invalid, conflicting, or overridden mismatches, and neutral styling for not-applicable variables. Mismatch messages state whether the scale or physical dimension differs; source values are not converted.

This checks metadata syntax and coverage only. It does not infer units from
values, validate expected physical dimensions, convert data, or prove that a
syntactically valid unit is correct. See :ref:`variable_unit_validation` for
supported metadata, resolution behavior, ``g`` ambiguity, and Globus compatibility.

FAIR Compliance Report
'''''''''''''''''''''''

The **FAIR Compliance Report** analyzes your dataset's metadata file (in **Croissant**, **RO-Crate**,
**DCAT-US 3.0**, **DCAT-US 1.1** or **DataCite JSON** format) and provides a detailed assessment against the FAIR criteria.

How it Works
''''''''''''''

1. Open the **FAIR Assessment** panel from the sidebar of the `inspector page <https://demo.aidrin.org/inspector>`__.
2. Upload your metadata file (``.json`` or ``.jsonld``). **Metadata type** defaults to *Detect
   automatically*; choose a standard explicitly if detection picks the wrong one or fails.
3. The system evaluates the file against the FAIR principles and generates a structured report.
   The report's **Standard** section names the standard used and whether it was detected.

Detection reads what the file declares: Croissant files carry ``conformsTo`` (or a ``cr`` context)
naming their Croissant version; an RO-Crate has an ``ro-crate-metadata.json`` entity in its
``@graph`` or an RO-Crate context; DataCite JSON uses ``titles`` and ``creators``, including REST API
responses; DCAT-US 1.1 files carry ``accessLevel``, ``bureauCode`` or a Project Open Data
``conformsTo``; a DCAT-US 3.0 record has ``title`` with ``contactPoint`` or ``distribution`` and none
of the 1.1 keys. A file that matches none of these is reported as undetected.

A check passes when the element is present and not empty. Dataset-level elements are read from the
top level of the file only, so a title or description on a distribution never stands in for the
dataset's own. Elements written with a namespace prefix (``dct:title``) or as a full IRI match their
plain name.

FAIR Principles and Criteria: Croissant
''''''''''''''''''''''''''''''''''''''''

`Croissant <https://docs.mlcommons.org/croissant/docs/croissant-spec.html>`__ 1.0 and 1.1 are the
MLCommons JSON-LD metadata formats for machine-learning datasets, published by Hugging Face, Kaggle and
OpenML. MLCommons offers syntax validation for Croissant but no FAIR assessment; this mapping is
AIDRIN's, with each check tied to an F-UJI FAIRsFAIR metric.

**Findable** (FsF-F1-01D, FsF-F2-01M)
    - ``name``, ``description``, ``keywords``, ``url``, ``version``, ``citeAs``
    - ``identifier`` or ``sameAs``

**Accessible** (FsF-A1-01M, FsF-A1-03D)
    - ``isAccessibleForFree`` or ``conditionsOfAccess``
    - ``contentUrl`` and ``encodingFormat`` *(distribution)*

**Interoperable** (FsF-I1-01M, FsF-R1.3-01M)
    - ``conformsTo``, ``@context``, ``recordSet``

**Reusable** (FsF-R1.1-01M, FsF-R1.2-01M, FsF-R1-01MD)
    - ``license``, ``creator``, ``publisher``, ``datePublished``, ``dateModified``
    - provenance: ``wasDerivedFrom`` or ``wasGeneratedBy``
    - ``dataType`` on the fields of each ``recordSet``

The Croissant report also shows:

- **Conformance**: which of the nine properties Croissant requires (``@context``, ``@type`` of
  Dataset, ``conformsTo``, ``name``, ``description``, ``license``, ``url``, ``creator``,
  ``datePublished``) are present.
- **Structure**: FileObjects with a checksum (``sha256`` or ``md5``), fields with a ``dataType``, and
  RecordSets with a ``key``.
- **RAI Documentation**: the 20 properties of the `Croissant Responsible AI vocabulary
  <https://docs.mlcommons.org/croissant/docs/croissant-rai-spec.html>`__ (data collection, labeling,
  biases, limitations, sensitive information and so on), each shown as declared, with its text, or
  *Not declared*. They are reported, never scored: the values are free text that AIDRIN cannot verify.

FAIR Principles and Criteria: RO-Crate
'''''''''''''''''''''''''''''''''''''''

`RO-Crate 1.2 <https://www.researchobject.org/ro-crate/specification/1.2/>`__ packages research data
with its metadata in an ``ro-crate-metadata.json`` file (JSON-LD on schema.org). It is used by workflow
systems and repositories such as WorkflowHub, and by the Workflow Run Crate profiles. Upload the
``ro-crate-metadata.json`` itself; zipped crates are not read. Other RO-Crate versions are assessed
with the 1.2 rules, and the report says so.

The checks run on the crate's root data entity, found through the metadata descriptor's ``about``
(the root's ``@id`` is often ``./`` but need not be).

**Findable** (FsF-F1-01D, FsF-F2-01M)
    - ``name``, ``description``, ``keywords``
    - ``identifier`` or ``cite-as``

**Accessible** (FsF-A1-01M, FsF-A1-03D)
    - ``conditionsOfAccess``
    - web-based crates only (the root ``@id`` is an absolute URI that is not a persistent
      identifier such as a DOI): ``url`` or ``distribution``, and a download location on File
      entities, either ``contentUrl`` or an absolute ``@id``. For an attached crate these are
      listed under **Not applicable** and left out of the score.

**Interoperable** (FsF-I1-01M, FsF-R1.3-01M)
    - the metadata descriptor's ``conformsTo`` names a versioned RO-Crate
    - ``conformsTo`` on the root (the profiles the crate follows)
    - ``encodingFormat`` on File entities

**Reusable** (FsF-R1.1-01M, FsF-R1.2-01M)
    - ``license``, ``author``, ``publisher``, ``funder``, ``datePublished``
    - provenance: a ``CreateAction`` or ``UpdateAction`` with an ``object``

The RO-Crate report also shows:

- **Conformance**: the 1.2 requirements (MUST: a ``CreativeWork`` metadata descriptor, a root entity
  found through ``about``, a root ``@type`` including ``Dataset``, and ``datePublished`` as one ISO 8601
  date) and recommendations (SHOULD: a versioned ``conformsTo``, root ``name``, ``description`` and
  ``license``, and ``cite-as`` when the ``identifier`` is a DOI), each with what is missing.
- **Structure**: Files with ``encodingFormat`` and ``contentSize``, people with an ORCID, organizations
  with a ROR, and actions with both ``agent`` and ``instrument``.

FAIR Principles and Criteria: DCAT-US 3.0
''''''''''''''''''''''''''''''''''''''''''

`DCAT-US 3.0 <https://resources.data.gov/resources/dcat-us3/>`__ is the current US federal data
catalog schema (GSA), based on W3C DCAT 3 and published as JSON Schema with plain keys. Upload one
dataset record; a whole catalog (a ``dataset`` array) is rejected with a message saying so.
``bureauCode``, ``programCode`` and ``accessLevel`` are not part of 3.0 and are not scored.

**Findable**
    - ``identifier``, ``title``, ``description``, ``keyword``, ``theme``, ``landingPage``

**Accessible**
    - ``accessRights``, ``issued``, ``modified``
    - ``accessURL`` or ``downloadURL``, and ``mediaType`` *(distribution)*

**Interoperable**
    - ``conformsTo``, ``spatial``, ``temporal``, ``qualifiedRelation``
    - ``format`` *(distribution)*

**Reusable**
    - ``license`` on the dataset or a distribution
    - ``rights``, ``publisher``, ``contactPoint``, ``version``
    - provenance: ``wasGeneratedBy`` or ``provenance``
    - ``checksum`` *(distribution)*

**Conformance** reports the four properties DCAT-US 3.0 requires of a dataset: ``title``,
``description``, ``contactPoint`` and ``identifier``. DCAT 3 versioning and series properties
(``hasVersion``, ``previousVersion``, ``inSeries`` and so on) appear under **Other**, unscored.

FAIR Principles and Criteria: DCAT-US 1.1
''''''''''''''''''''''''''''''''''''''''''

`DCAT-US 1.1 <https://resources.data.gov/resources/dcat-us/>`__ (Project Open Data) is the metadata
schema of US federal data catalogs. Elements marked *(distribution)* pass when at least one entry of
``distribution`` carries them, and the report shows how many do.

**Findable**
    - ``identifier``
    - ``title``
    - ``description``
    - ``keyword``
    - ``theme``
    - ``landingPage``

**Accessible**
    - ``accessLevel``
    - ``downloadURL`` *(distribution)*
    - ``mediaType`` *(distribution)*
    - ``accessURL`` *(distribution)*
    - ``issued``
    - ``modified``

**Interoperable**
    - ``conformsTo``
    - ``references``
    - ``language``
    - ``format`` *(distribution)*
    - ``spatial``
    - ``temporal``

**Reusable**
    - ``license``
    - ``rights``
    - ``publisher``
    - ``description``
    - ``format`` *(distribution)*
    - ``programCode``
    - ``bureauCode``
    - ``contactPoint``

FAIR Principles and Criteria: DataCite
'''''''''''''''''''''''''''''''''''''''

`DataCite Metadata Schema 4.x <https://schema.datacite.org/>`__ JSON, either as exported by your
repository or as returned by the `DataCite REST API <https://support.datacite.org/docs/api-get-doi>`__
(the ``data.attributes`` wrapper is removed automatically). DataCite does not publish a FAIR mapping;
this one follows the F-UJI assessment tool's DataCite mapping and
`Habermann (2024) <https://doi.org/10.5281/zenodo.12168626>`__.

**Findable**
    - identifier: ``doi``, or an ``identifiers`` entry whose ``identifierType`` is ``DOI``
    - ``creators``, ``titles``, ``publisher``, ``publicationYear``, ``subjects``, ``alternateIdentifiers``
    - ``descriptions`` with ``descriptionType`` ``Abstract``

**Accessible**
    - ``url`` or ``contentUrl`` (registration fields: present in REST API responses, usually absent from schema exports)
    - an access-rights entry in ``rightsList`` (``rightsUri`` starting with ``info:eu-repo/semantics/``)

**Interoperable**
    - ``types.resourceTypeGeneral``
    - ``relatedIdentifiers`` with ``relationType``
    - ``subjects`` with ``valueUri``
    - ``language``

**Reusable**
    - a license: a ``rightsList`` entry with a ``rightsUri`` other than the access-rights entry
    - ``contributors``, ``fundingReferences``, ``dates``, ``version``, ``formats``, ``sizes``, ``relatedItems``

The DataCite report also shows:

- **Conformance**: how many of the six mandatory properties (Identifier, Creator, Title, Publisher,
  PublicationYear, ResourceType) are present.
- **Structure**: creators with an ORCID, affiliations with a ROR identifier, a publisher identifier,
  subjects with a ``valueUri``, and funders with a ``funderIdentifier``. The REST API returns
  affiliations and the publisher as plain names unless the record is requested with
  ``?affiliation=true&publisher=true``; for plain names these rows read *not assessable* instead of 0.

Output
''''''

The system returns:

- **FAIR compliance scores** for each principle with visualizations.
- A breakdown of present and missing metadata elements.

.. note::

   AIDRIN focuses on the completeness and structure of your metadata.
   It does **not** validate the factual accuracy of the content.

Data Structure
^^^^^^^^^^^^^^

Assesses structural and distributional properties of the dataset. The four
statistical metrics require no parameters; the latter three operate on the
numeric, non-constant columns. Referenced-file validation uses selected
path-bearing targets and filesystem settings.

- **Referenced Files** (local deployments only):

  - **Method**: Resolves paths stored in selected string-valued columns or HDF5 datasets and checks whether they identify regular files on the AIDRIN web server. Valid files include size, owner when available, creation time when the operating system exposes one, and modification time.
  - **Parameters**: Search for and select exact path-bearing targets, or choose **Regex** to match complete target names. Also select an administrator-configured filesystem root, an optional relative base subdirectory, and a detail-record cap. Suggested target names appear first but are never selected automatically. Both regex workflows preview their matching targets before submission.
  - **Result**: Complete or partial scan counts, per-target summaries, invalid-reference locations and reasons, and deduplicated file metadata. A warning appears when the administrator scan cap prevents a complete scan.

  This control is disabled until an administrator configures at least one root.
  Set ``AIDRIN_FILE_REFERENCE_ALLOWED_ROOTS`` to a JSON array of absolute,
  existing directories and optionally set a positive web scan cap (default
  ``10000``):

  .. code-block:: bash

     export AIDRIN_FILE_REFERENCE_ALLOWED_ROOTS='["/data/project","/data/shared"]'
     export AIDRIN_FILE_REFERENCE_WEB_SCAN_LIMIT=10000

  AIDRIN does not fall back to the process working directory or filesystem root
  when this allowlist is unset. The local Docker Compose stack uses ``["/app"]``
  for development testing; production deployments should allow only the
  directories that contain referenced data.

  The selected base directory must remain inside its configured root, and every
  referenced file must remain inside one of the configured roots after resolving
  symbolic links. Paths are checked on the web server, not on the browser's
  computer. Globus datasets cannot use this local filesystem check; use CLI or
  MCP on the host that can access the referenced files instead.

- **Constant Feature Count**:

  - **Method**: Counts columns that have a single distinct value. Null is treated as a value like any other: a column that is entirely null counts as constant, and a column with one real value plus some nulls does not (it has two distinct values — the value and null).
  - **Parameters**: None (uses entire dataset).
  - **Result**: The count of constant columns, the total column count, and the constant columns with their single value (``null`` for an all-null column).

- **Max Pairwise Correlation**:

  - **Method**: Computes the absolute Pearson correlation matrix over numeric
    features and reports the single strongest pair. Values near 1.0 indicate
    redundant (near-collinear) features.
  - **Parameters**: None.
  - **Result**: The maximum correlation, the most-correlated pair, the top pairs,
    and an absolute-correlation heatmap.

- **Skewness**:

  - **Method**: Per-feature skewness (distribution asymmetry). Values far from 0
    indicate long-tailed, asymmetric distributions.
  - **Parameters**: None.
  - **Result**: Per-column skewness, the most-skewed feature, and a bar chart.

- **Kurtosis**:

  - **Method**: Per-feature excess kurtosis (Fisher's definition; normal = 0).
    Positive values mean heavier tails / more outliers than a normal distribution.
  - **Parameters**: None.
  - **Result**: Per-column excess kurtosis, the most-extreme feature, and a bar chart.

Notes
~~~~~

- **Local vs. Web Application**:
  - The local installation requires setting up Redis, Celery, and Flask (see :ref:`Web Application Installation <web_installation>`). The web application at `aidrin.org <https://aidrin.org>`_ handles these server-side, offering a no-setup alternative.
  - Both use the same codebase, ensuring identical functionality. The web application is ideal for users who prefer a browser-based interface.

- **File Formats**: The web application supports CSV, Excel, JSON, NumPy (``.npz``),
  HDF5 (``.h5``), Parquet (``.parquet``), and ROOT (``.root``) files for data uploads, and
  DCAT-US 1.1/DataCite JSON for metadata
  in the Understandability and Usability dimension. ROOT files use ``uproot``
  (installed with AIDRIN). Files with
  a single TTree load automatically. For multi-tree files, Data Overview shows a
  tree picker: select one tree and click **Load selected tree**. Metrics run on
  that tree. Use **Change dataset selection** to choose a different tree
  without uploading the file again.
  For HDF5 files, fill-value
  sentinels (``_FillValue``, ``missing_value``, and the HDF5 native fill value) are
  automatically converted to ``NaN`` so that all metrics — completeness, outliers,
  feature relevance, and privacy — operate on accurately marked missing data.  See
  the ``calculate_completeness`` note in :ref:`python_api` for the full
  sentinel-resolution order.
  Custom Criteria Outliers can evaluate tabular columns, JSON/NetCDF-style column
  targets discovered by the inspector, and native HDF5 datasets.
- **Visualizations**: Generated downloadable plots (e.g., histograms, bar charts, heatmaps) are displayed in the web interface.
- **JSON Reports**: Each dimension's analysis generates a downloadable JSON report containing all metrics, statistics, and visualization data (where applicable).

----

Remote Datasets (Globus)
------------------------

AIDRIN can run metrics on a remote machine via `Globus Compute
<https://www.globus.org/compute>`_, so large datasets never have to be
transferred to the AIDRIN server. Only the results travel back.

This is optional. Install the extra to enable it:

.. code-block:: bash

   pip install "aidrin[globus]"

**One-time setup**

For **local** web use on ``localhost`` or ``127.0.0.1``, you can sign in without
setting any Globus environment variables. AIDRIN ships a public native OAuth
client ID in ``web/aidrin_globus_defaults.py`` (PKCE; no client secret in the
repository). @idtlab/aidrin maintainers register that app and update the
bundled ID; see ``examples/globus/web-oauth-local-app.rst``.

For **hosted AIDRIN** and **other self-hosted** deployments on a non-local
hostname, register an application at
`Globus Developers <https://app.globus.org/settings/developers>`_ and set the
client ID before starting the server:

   .. code-block:: bash

      export GLOBUS_CLIENT_ID=<your-client-id>

   Set ``GLOBUS_CLIENT_SECRET`` as well if you registered a confidential client.
   Optionally set ``GLOBUS_REDIRECT_URI`` when the public callback URL differs
   from the default ``/globus/callback`` on this server.

   These variables apply only to **web** sign-in (OAuth redirect flow).
   ``aidrin remote`` and MCP remote runs authenticate with the Globus SDK's
   native login and shared token cache; they do not use ``GLOBUS_CLIENT_ID``.

   Scheduler-backed endpoints may need longer than the default 30 seconds to
   start a worker for the compatibility probe. Configure the server timeout in
   seconds before starting AIDRIN, for example:

   .. code-block:: bash

      export AIDRIN_GLOBUS_ENDPOINT_PROBE_TIMEOUT=900

**Set up an endpoint on the machine holding your data**

.. code-block:: bash

   pip install globus-compute-endpoint aidrin

   globus-compute-endpoint configure aidrin-endpoint
   globus-compute-endpoint start aidrin-endpoint

   # Copy the UUID; you will paste it into the web interface
   globus-compute-endpoint list

Stop an endpoint with ``globus-compute-endpoint stop <name>``. For local
testing you can run an endpoint on the same machine under a different name.

The endpoint machine needs ``aidrin`` installed, network access to
authenticate with Globus, and the dataset reachable at the path you enter.

For file-reference validation, the endpoint must expose a **Globus Compute worker**
with ``AIDRIN_FILE_REFERENCE_ALLOWED_ROOTS`` and
``AIDRIN_FILE_REFERENCE_WEB_SCAN_LIMIT`` configured in ``worker_init``. The
worker reads paths already visible on its filesystem; Globus Connect and Globus
Transfer are not used. Direct Python API calls and local CLI or MCP runs check
the host running those interfaces. ``aidrin remote`` commands and MCP calls
with ``endpoint`` or ``profile`` check the selected Compute endpoint instead;
those headless remote runs do not use this web worker-root policy.

**Running a remote analysis**

1. Select the **Remote (Globus)** tab.
2. Click **Sign in with Globus**, which redirects to Globus Auth.
3. Paste the Globus Compute endpoint UUID.
4. Enter the file path as it exists on the remote machine, e.g.
   ``/home/user/data/adult.csv``.
5. Choose the file type and click **Load Remote Dataset**.
6. Run metrics as usual. Computation happens on the endpoint; only results
   come back.

Intent & Recommendations
-------------------------

After a dataset loads, AIDRIN asks what you plan to do with it — train or
fine-tune a model, run inference, publish or archive the dataset, and so on
— and suggests which readiness checks are worth running for that goal.

This runs nothing. It computes no metric, reads no additional data, and
scores nothing; it is advisory only. Its entire output is a prioritised list
of which checks to look at and why, each with a link that jumps straight to
the relevant panel and highlights the specific checkbox.

**Setup**

1. When the modal opens, select one or more goals (e.g. *Training or
   fine-tuning a model*, *Publishing, sharing, or archiving*) and optionally
   describe your plan in a few words. Alternatively, tick *Other / load a
   custom profile* to skip the goals and load a profile file you saved
   earlier (see **Custom profiles** below) instead.
2. Click **Get recommendations**, or **Skip** to dismiss it for this session.
3. Recommendations appear grouped into **Check these first** (critical) and
   **Worth checking** (recommended), each with a short rationale and a link
   to its panel.
4. Revisit your goal any time from the **Intent & Recommendations** panel's
   **Change goal** card, which repeats the same goal checklist and notes box
   inline and updates the recommendations above without reopening the modal.
   The same card's action row also has a **Build profile** button, next to
   **Update recommendations**, that opens the profile-builder page described
   below.

**Custom profiles**

A profile is an explicit list of checks (with a critical/recommended
priority each) saved to a JSON file, for cases the curated goal list does
not cover, or to reuse the same check list across datasets.

- **Build one** on the profile-builder page: click **Build profile** in the
  Intent & Recommendations panel's **Change goal** card, tick any of the 29
  readiness checks (grouped by pillar) with a priority for each, and click
  **Download profile JSON** to save the file. Metrics already recommended
  for your current goal start pre-ticked. This page has no sidebar entry —
  it is reached only from that button, and its own **Back to Intent &
  Recommendations** control returns you to the panel above.
- **Load one** from the intent modal: tick *Other / load a custom profile*
  and choose the file. It is read in your browser and never uploaded; the
  resulting recommendations show *From: Custom profile – <name>* on each
  card. Loading a profile is only available from this modal — not from the
  profile-builder page.

The file itself is a small JSON object::

    {
      "profile_version": 1,
      "aidrin_version": "|AIDRIN_VERSION|",
      "name": "Lab intake QC",
      "critical": ["completeness", "row_level_completeness"],
      "recommended": ["outliers"]
    }

``profile_version`` is the file-format compatibility gate: AIDRIN rejects a
file whose ``profile_version`` it does not recognise. ``aidrin_version`` is
informational only — which AIDRIN release produced the file — and never
blocks a load; if it differs from the version you are running, AIDRIN loads
the profile anyway and shows a small note about the difference.

**Without an LLM**

Recommendations come from a fixed, hand-curated mapping of goals to metrics
built into AIDRIN, so this feature needs no API key and no network access.
It works the same whether or not the ``llm`` extra is installed.

**With an LLM connected**

With the same OpenAI-compatible connection used for `AI Explanations`_
(configured via the sparkle icon), the model — not the curated map — decides
the checks: it is given the same catalog of available checks, your stated
goal and notes, the dataset's structure, and the curated mapping as a
starting point it may agree with, extend, trim, or reprioritise. Its own
selection is what you see, with a short explanation of why each check
matters for your stated goal.

Because the model has more context than a fixed mapping — your goals, your
free-text notes, and the dataset's actual shape — it may leave out checks
the curated map would have included, including compliance-flavoured checks
such as HIPAA Compliance or k-Anonymity for a publishing goal, if it judges
them unnecessary for your situation. A check it omits simply does not
appear; there is no guaranteed-minimum set layered underneath its choice.
The dataset's structure can still veto a pick the model makes (for example,
a categorical-only check is dropped for a dataset with no categorical
columns), but that is the only floor.

If the model is unavailable, unreachable, or its reply cannot be used at
all, AIDRIN silently falls back to the curated list described above — the
feature never depends on the LLM being reachable.

----

AI Explanations
---------------

AIDRIN can annotate each metric result with a short plain-language
interpretation, generated by any OpenAI-compatible API (OpenAI, Azure OpenAI,
Ollama, vLLM, and similar).

This is optional. Install the extra to enable it:

.. code-block:: bash

   pip install "aidrin[llm]"

When the ``openai`` package is absent the feature is hidden entirely, with no
overhead.

**Setup**

1. Click the sparkle icon in the top-right toolbar to open the AI settings.
2. Enter the API base URL, API key, and model name.
3. Click **Test** to verify the connection, then **Save**.

Every metric result then shows an **AI Explanation** callout beneath it.

- **API Base URL**: base URL of the OpenAI-compatible API. Defaults to
  ``https://api.openai.com/v1``; for Ollama use ``http://localhost:11434/v1``.
- **API Key**: stored in the server-side Flask session only. It is never
  exposed to client-side JavaScript or written to logs.
- **Model**: the model identifier, e.g. ``gpt-4o-mini`` or ``llama3``.

**What is sent to the model**

- The metric name and description, as context
- The metric scores and values, as JSON
- The plot image as a base64 PNG, if the model supports vision

If the model does not support vision, AIDRIN retries automatically with
text-only input. The model name appears in the explanation callout so it is
always clear what produced the text.

.. note::

   To try this without an API key, run Ollama locally:

   .. code-block:: bash

      ollama serve
      ollama pull llama3

   Then set the base URL to ``http://localhost:11434/v1``, the API key to any
   non-empty string, and the model to ``llama3``.

----

.. _web_usage_custom_metrics:

Custom Metrics and Remedies
----------------------------

This section explains how to define custom metrics and remediation logic for your uploaded dataset
using the **CustomDR** class inside the CodeMirror editor. Custom metrics work with any file
format AIDRIN supports (CSV, Excel, JSON, NumPy ``.npz``, HDF5, Parquet). After uploading a
dataset, you will navigate to a page where you can write Python code that extends the platform's
data-review logic.

Workflow
~~~~~~~~

1. Navigate to the file upload page and upload a dataset.
2. In the left sidebar, click the **Custom Metrics** tab (a standalone top-level tab, alongside Data Overview and the metric pillars — it is not nested inside another category).
3. A CodeMirror Python editor appears, preloaded with an editable ``CustomDR`` class that inherits from ``BaseDRAgent`` and contains two methods:
   - ``metric()``: returns a dictionary of metric results.
   - ``remedy()``: returns a modified dataset, as a **pandas DataFrame**, based on your remediation logic.
4. Write or modify your code inside the editor.
5. Press **Save** to store your custom logic on the server (temporary, 1-hour expiration). **Submit stays disabled — and shows "Unsaved changes" — until you Save**; it always runs the last saved version, not whatever is currently typed in the editor.
6. If you want a downloadable remedied dataset, check the **Apply Remedy** box *before* clicking Submit — it is unchecked by default on every run, and ``remedy()`` will not run at all if it is left unchecked, even if you implemented it.
7. Press **Submit** to execute your ``metric()`` function, and (if Apply Remedy was checked) your ``remedy()`` function.

The platform will display your computed metric dictionary, any remediated dataset to download (if remedy was applied), and any errors raised by your code — including the specific line number for a syntax error, or which of ``metric()``/``remedy()`` raised an exception.

Understanding the ``CustomDR`` Base Class
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Below is the template initially shown in CodeMirror:

.. code-block:: python

    from aidrin.custom_metrics.base_dr import BaseDRAgent
    from typing import Any
    import pandas as pd

    class CustomDR(BaseDRAgent):
        def __init__(self, dataset: Any, **kwargs):
            super().__init__(dataset, **kwargs)

        def metric(self, **kwargs):
            """
            Implement your custom metric logic here.
            """

            # IMPLEMENT YOUR METRIC LOGIC BELOW
            # Example: Calculating the total number of missing cells in the entire DataFrame

            # df: pd.DataFrame = self.dataset
            # return {
            #   "total_missing_cells": df.isna().sum().to_dict()
            # }

            return {"message": "Placeholder metric. Implement your logic here."}

        def remedy(self, **kwargs) -> pd.DataFrame:
            """
            Applies custom remediation logic based on the calculated metrics.
            Access metric results via kwargs.get("metric_results", {}).
            """

            # IMPLEMENT YOUR REMEDIATION LOGIC BELOW
            # metric_results = kwargs.get("metric_results", {})
            # For example, filling null values with a default value

            # df_remedied: pd.DataFrame = self.dataset.copy()
            # df_remedied.fillna(0, inplace=True)
            # return df_remedied

            return self.dataset

The goal is to replace the placeholder logic with your own custom metric and remediation steps.

Implementing ``metric()``: Requirements and Tips
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Your ``metric()`` method:

- Must return a **dictionary** whose keys are metric names and values are computed results.
- Receives the dataset through ``self.dataset``.
- May accept additional keyword arguments (depending on future UI extensions).
- Should not mutate the dataset; all transformations belong in ``remedy()``.

Example: Compute missing values, row count, and column datatypes.

.. code-block:: python

    def metric(self, **kwargs):
        df = self.dataset

        return {
            "row_count": len(df),
            "column_count": df.shape[1],
            "missing_values": df.isna().sum().to_dict(),
            "dtypes": df.dtypes.apply(lambda x: str(x)).to_dict(),
        }

Implementing ``remedy()``: Requirements and Tips
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

The ``remedy()`` method receives the ``metric_results`` dictionary returned by ``metric()``.
Use this method when you want to apply data-cleaning or transformation logic based on your computed metrics. Or, you can modify the dataset directly without relying on ``metric_results``.

You must return the updated dataset at the end of ``remedy()``.

Full Practical Example: A Combined Metric and Remedy Class
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

The example below shows both ``metric()`` and ``remedy()`` implemented in a realistic workflow.

.. code-block:: python

    from aidrin.custom_metrics.base_dr import BaseDRAgent
    import pandas as pd
    from typing import Dict, Union, Any

    class CustomDR(BaseDRAgent):
        """
        An agent focused on detecting and removing duplicate rows.
        """

        def __init__(self, dataset: Any, **kwargs):
            super().__init__(dataset, **kwargs)

        def metric(self, **kwargs) -> Dict[str, int]:
            """
            Calculates the total count of duplicate rows.
            """
            df: pd.DataFrame = self.dataset
            duplicate_rows_count: int = df.duplicated().sum()

            return {
                "duplicate_rows_total": duplicate_rows_count,
            }

        def remedy(self, metric_results: Dict[str, Any]) -> pd.DataFrame:
            """
            Removes duplicate rows using the calculated metric results.
            """
            # Create a copy for safe modification to prevent side effects on the original state.
            df_remedied: pd.DataFrame = self.dataset.copy()

            duplicate_count = metric_results.get("duplicate_rows_total", 0)

            if duplicate_count > 0:
                df_remedied.drop_duplicates(inplace=True)

            return df_remedied

How the System Uses Your CustomDR Class
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

When you click **Submit**:

1. Your code is dynamically loaded and executed in an isolated environment.
2. The system creates an instance of your ``CustomDR`` class.
3. The system calls your ``metric()`` method to compute metrics.
4. If **Apply Remedy** is checked, the system calls your ``remedy()`` method to get the modified dataset.
5. Metrics and (optionally) the remedied data preview are displayed on the results section of the page.
   The remedied dataset is always saved as CSV for download, regardless of the original file's
   format, since formats like JSON/NPZ/HDF5 don't round-trip losslessly back to their original
   structure.

Best Practices for Writing Custom Metrics
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

- **Do not mutate the dataset inside ``metric()``.**
  All modifications belong in ``remedy()``.
- Work on a **copy** of ``self.dataset`` in ``remedy()`` to avoid side effects.
- Always return the modified dataset at the end of ``remedy()``.

Data and Code Storage Rules
~~~~~~~~~~~~~~~~~~~~~~~~~~~

- Your custom metric code is stored temporarily for **1 hour**.
- The (optional) remedied dataset is also stored for **1 hour**.
- After expiration, all artifacts are safely removed.

Grouped Time Series
-------------------

At the bottom of the Data Quality checklist, select **Check grouped time series**.
Use **One series per file** for files that each contain one sequence. If a file
contains several series, choose **Identify series by columns** and select the
columns that distinguish them, such as station and channel.

The Inspector preselects the **Time column** when it finds one clear match in
the active file or in a bounded preview of the selected files. You can change
the selection or choose the column yourself when there is no clear match.
If a selected file cannot be previewed, you can enter exact time and series
column names manually.
**Time format** defaults to **Auto-detect**, which recognizes numbers and
ISO-style dates such as ``2026-01-31`` or ``2026-01-31T09:30:00Z``. You can
select **Numeric time** or **Date and time** manually. Use full year-month-day
dates for text timestamps. Use the column's units for numeric time and seconds
for dates and times. Independent checks detect the
format for each file, using the same expected interval you enter.

The Inspector also tries to fill **Expected time between samples** from a small
sample within each file. **(Detected from data)** identifies a preselected time
column or format. **(Estimated from data)** identifies an inferred interval, with
its units shown beside the field. You can change any value, and a manual entry
takes precedence. Detection samples up to six files and 256 rows
per file. CSV and Parquet have bounded previews. Other formats can use a sample
from a table already opened in the Inspector. If the sample is unavailable,
inconsistent, or too slow, enter the interval manually.

Choose the files, analysis mode, and series identifiers for your check. Under
**Advanced options**, enter known timing variation, expected row count or span,
and adjust the finding detail limit as needed.

The summary above **Submit** shows the file scope, series grouping, time column,
and interval. If a setting needs attention, the form shows the message beside
it and moves focus there on submission.

The results table shows one row per series, with rows checked, valid timestamps,
observed span, and a plain-language result. Shared span units appear in the column
header. When units vary, they appear beside each span. Expand **More finding
details** to see additional recorded findings for a series. Data row numbers in
the table start at 1 and refer to the stacked table when rows are stacked.
**Download JSON** exports the structured findings, full timestamp precision,
and zero-based row positions. The check preserves input order. See
:ref:`grouped_time_series` for interpretation and limitations.
