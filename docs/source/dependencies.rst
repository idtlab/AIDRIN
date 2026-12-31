.. _dependencies:

Dependencies by Integration and Feature
=======================================

The table below lists the main packages used by each AIDRIN integration and feature.
``pip install aidrin`` installs the core dependencies together. **Base install** means that
the packages are included in this installation, whether or not you use that particular feature.
Optional integrations add their packages to the core ones.

Install an optional extra with, for example, ``pip install "aidrin[zarr]"`` or, from a
source checkout, ``pip install -e ".[zarr]"``. ``uv sync --extra zarr`` installs it in a source checkout managed by uv.

In the **Declared in** column, **Core**, **Extra** and **uv group** refer to
``dependencies``, ``[project.optional-dependencies]`` and ``[dependency-groups]`` in
``pyproject.toml``, respectively. Exact version constraints are in that file.

.. list-table::
   :header-rows: 1
   :widths: 16 23 20 27 14

   * - Integration / feature
     - Python packages
     - Declared in
     - System / external requirements
     - Required / optional

   * - CLI and Python library
     - ``pandas``, ``numpy``, ``pyyaml``
     - Core
     - Python >= 3.11
     - Required

   * - CSV, JSON and NumPy input
     - ``pandas``, ``numpy``
     - Core
     - None
     - Base install

   * - Excel ``.xlsx`` and ``.xlsm``
     - ``pandas``, ``openpyxl``
     - Core
     - None
     - Base install

   * - Excel ``.xls`` and ``.xlsb``
     - ``xlrd`` for ``.xls``; ``pyxlsb`` for ``.xlsb``. Both are used by pandas
     - Not declared; install separately
     - None
     - Optional

   * - Parquet input and web frame cache
     - ``pandas``, ``pyarrow``
     - Core
     - Writable disk space for the frame cache
     - Base install

   * - HDF5 input
     - ``h5py``, ``tables``, ``pandas``, ``numpy``
     - Core
     - None
     - Base install

   * - ROOT input
     - ``uproot``, ``pandas``, ``numpy``
     - Core
     - None
     - Base install

   * - Zarr input
     - ``zarr>=3.0.8,<3.2``
     - Extra ``zarr``; uv group ``zarr``
     - For Globus, install on the remote endpoint that reads the data
     - Optional

   * - PDC input (CLI and library)
     - ``PDCpy`` (import ``pdc``)
     - Not declared; install separately
     - Running PDC server; PDC and Mercury libraries. Build PDCpy against the same PDC installation with ``PDC_DIR`` and ``MERCURY_DIR`` set, and add the libraries to ``LD_LIBRARY_PATH``. Not supported on Windows
     - Optional

   * - Custom data loaders and custom metrics
     - ``pandas``, plus any packages used by the custom script
     - Core
     - None; install the custom script's own dependencies
     - Optional

   * - FAIR metadata assessment
     - Python standard library (``json``); ``matplotlib``
     - Core
     - None
     - Base install

   * - Metrics and plots
     - ``pandas``, ``numpy``, ``scipy``, ``scikit-learn``, ``dython``, ``matplotlib``, ``seaborn``
     - Core
     - The Linux Docker images include ``libgomp1`` for the numeric stack
     - Base install

   * - Variable-unit validation
     - ``pint``, ``h5py``, ``pyarrow``, ``tables``
     - Core
     - None
     - Base install

   * - HIPAA identifier detection
     - ``pgeocode``, ``pandas``
     - Core
     - Network access to download GeoNames postal-code data if it is not already cached
     - Base install

   * - PDF reports
     - ``weasyprint``, ``jinja2``, ``markupsafe``
     - Core; Jinja2 and MarkupSafe are installed through Flask
     - WeasyPrint native libraries, including Pango, HarfBuzz and gdk-pixbuf. See :ref:`web_installation`
     - Base install (PDF export needs system libraries)

   * - Self-hosted web interface
     - ``flask``, ``celery``, ``redis``, ``werkzeug``
     - Core; Werkzeug is installed through Flask
     - Source checkout (the PyPI package does not include ``web`` or ``worker``), Redis server and a Celery worker
     - Optional

   * - Local Docker Compose deployment
     - Core packages plus ``llm``, ``globus`` and ``telemetry`` extras; ``gunicorn`` for serving
     - ``pyproject.toml``; ``gunicorn`` is installed by ``docker/local/Dockerfile``
     - Docker and Docker Compose. The image includes the system libraries; Compose starts Redis and Jaeger
     - Optional

   * - HPC container on NERSC Perlmutter
     - None on the host
     - ``docker/NERSC/Dockerfile``
     - Shifter and the AIDRIN container image. See :ref:`hpc`
     - Optional

   * - Globus Compute
     - ``globus-compute-sdk``, ``globus-sdk``
     - Extra ``globus``
     - Globus account and a running Globus Compute endpoint (``globus-compute-endpoint``) with ``aidrin`` installed and access to the dataset. The web interface also needs ``GLOBUS_CLIENT_ID``
     - Optional

   * - OpenTelemetry tracing
     - ``opentelemetry-api``, ``opentelemetry-sdk``, ``opentelemetry-instrumentation-flask``, ``opentelemetry-exporter-otlp``
     - Extra ``telemetry``
     - Optional OTLP collector. Set ``OTEL_EXPORTER_OTLP_ENDPOINT`` to export to it; otherwise traces print to the console
     - Optional

   * - MLflow tracking, including AmSC
     - ``mlflow-skinny>=3.15,<4``
     - Extra ``mlflow``; uv group ``mlflow``
     - MLflow tracking server. Set ``MLFLOW_TRACKING_URI`` and ``AIDRIN_MLFLOW_ENABLED=1``. AmSC also needs an API key. Hosting your own tracking server requires the full ``mlflow`` package
     - Optional

   * - Web explanations of metric results
     - ``openai``
     - Extra ``llm``
     - OpenAI-compatible API, such as OpenAI, Azure OpenAI, Ollama or vLLM, and a key accepted by that API
     - Optional

   * - Question answering and literature retrieval
     - ``openai``, ``langchain-openai``, ``langchain-community``, ``langchain-text-splitters``, ``faiss-cpu``, ``pymupdf``
     - Extra ``agentic``; uv group ``agentic``
     - OpenRouter or LBL CBORG access, with ``OPENROUTER_API_KEY``, ``CBORG_API_KEY`` or ``llm.api_key``
     - Optional

   * - MCP server
     - ``mcp>=2.0,<3.0``, ``openai``, ``langchain-openai``, ``langchain-community``, ``langchain-text-splitters``, ``faiss-cpu``, ``pymupdf``
     - Extra ``mcp``; uv group ``mcp``
     - An MCP client such as Claude Code. Literature retrieval additionally needs the LLM provider configuration above
     - Optional

   * - APPFL
     - No additional packages in AIDRIN
     - None
     - APPFL, which uses AIDRIN to assess datasets. See :doc:`appfl_integration`
     - Optional

   * - Development and tests
     - ``pytest``, ``flake8``, ``pytest-cov``, ``pypdf``, ``jsonschema``
     - Extra ``dev``; uv group ``dev``
     - PDF rendering tests need the WeasyPrint native libraries
     - Optional

   * - Building the documentation
     - ``sphinx``, ``sphinx-rtd-theme``
     - Extra ``docs``; uv group ``docs``; ``docs/requirements.txt``
     - None
     - Optional
