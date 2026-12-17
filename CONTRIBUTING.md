# Contributing to AIDRIN

Welcome to the AIDRIN contributor community! This guide explains how to set up a development environment, follow repository conventions, run checks locally, and submit pull requests.

> [!IMPORTANT]
> Contributions to AIDRIN are accepted under the project's BSD license terms in [LICENSE.txt](LICENSE.txt). All participants must also follow the [Code of Conduct](CODE_OF_CONDUCT.md).

## Table of Contents

- [Getting Started](#getting-started)
- [Prerequisites](#prerequisites)
- [Setting Up Your Development Environment](#setting-up-your-development-environment)
- [Repository Structure](#repository-structure)
- [Development Conventions](#development-conventions)
- [Contributing Changes](#contributing-changes)
- [Use of AI Tools](#use-of-ai-tools)
- [Testing](#testing)
- [Linting, Formatting, and Pre-commit](#linting-formatting-and-pre-commit)
- [Documentation](#documentation)
- [Security](#security)
- [Checklist for Contributors](#checklist-for-contributors)
- [Getting Help](#getting-help)

---

## Getting Started

We welcome contributions of all kinds: bug fixes, tests, documentation improvements, and new data-readiness metrics or readers.

> [!NOTE]
> This file is the quick-reference contributor guide at the repository root. For Sphinx-rendered developer notes and optional-feature architecture details, see [docs/source/contributing.rst](docs/source/contributing.rst). For agent and contributor technical guardrails, see [AGENTS.md](AGENTS.md).

Before writing code:

1. Browse open [GitHub Issues](https://github.com/idtlab/AIDRIN/issues) to check whether your bug, question, or feature is already being tracked.
2. Read the [Code of Conduct](CODE_OF_CONDUCT.md) and review [AGENTS.md](AGENTS.md) for codebase invariants and conventions.

---

## Prerequisites

### Required Tools

- **Python 3.11, 3.12, or 3.13:** AIDRIN requires Python `>=3.11` (see [pyproject.toml](pyproject.toml)).
- **Git:** For version control and fork-based pull requests.
- **Package manager:** Either **`uv`** (lockfile-managed via `uv.lock`) or **Conda + `pip`** (tested in CI).

### Optional Tools and Dependencies

Depending on the area you are modifying:

- **Node.js and `npx`:** Required for Prettier formatting checks and syntax checks when modifying `web/static/css` or `web/static/js`.
- **`pre-commit`:** Recommended to run whitespace, line-ending, and spelling checks locally before committing.
- **Optional feature extras / dependency groups:** `globus`, `zarr`, `telemetry`, `mlflow`, `llm`, `mcp`, `agentic`, and `docs` (defined in [pyproject.toml](pyproject.toml)).
- **WeasyPrint native libraries (`pango`, `cairo`, `glib`):** Needed only to execute real `pdf_render` rendering tests; all other test runs mock WeasyPrint.
- **Redis:** Needed only if running the live web application with asynchronous Celery tasks. The `pytest` suites themselves run completely offline without Redis.

---

## Setting Up Your Development Environment

1. **Fork and clone the repository:**

   Fork `idtlab/AIDRIN` on GitHub, then clone your fork and add `upstream`:

   ```bash
   git clone https://github.com/<your-username>/AIDRIN.git
   cd AIDRIN
   git remote add upstream https://github.com/idtlab/AIDRIN.git
   ```

2. **Create an isolated environment and install development dependencies:**

   - **Using `uv` (recommended when working against `uv.lock`):**

     ```bash
     uv sync --group dev
     ```

     Add `--group <extra>` (for example `agentic`, `mcp`, `mlflow`, `zarr`, or `docs`) if you are working on an optional feature. Note that CI runs `uv lock --check` and `uv sync --locked` (see [.github/workflows/uv.yml](.github/workflows/uv.yml)), so keep `uv.lock` in sync if you change dependencies in [pyproject.toml](pyproject.toml).

   - **Using Conda and `pip`:**

     ```bash
     conda create -n aidrin-env python=3.11 -y
     conda activate aidrin-env
     python -m pip install -e ".[dev]"
     ```

     To install optional extras in editable mode, pass them alongside or separately, for example:

     ```bash
     pip install -e ".[llm,globus,telemetry]"
     ```

> [!NOTE]
> The published `aidrin` PyPI distribution packages `aidrin*` only (`aidrin/`, CLI, and MCP server). The `web/` and `worker/` packages are excluded from the wheel (`pyproject.toml`), so running or testing the Flask web interface requires a source checkout.

---

## Repository Structure

- **`aidrin/`:** Published Python package:
  - `structured_data_metrics/`: Readiness metrics across completeness, correlations, fairness, privacy, HIPAA, and structure.
  - `file_handling/`: Dataset parsing, arrow caching, file-reference policy, and format readers (`readers/`).
  - `headless/`: Programmatic headless API (`api.py`, `METRIC_REGISTRY`), CLI (`cli.py`), and headless readiness PDF runner (`readiness_pdf.py`).
  - `report/`: Report builder, chart helpers, and WeasyPrint PDF renderer (`report/pdf/`).
  - `agentic/`: Optional LLM + RAG remediation and profiling pipeline.
  - `compute/`: Remote execution client and Globus Compute helpers.
  - `custom_metrics/`: Custom metric and remedy base classes (`customDR_*.py` runtime outputs are git-ignored).
  - `mcp/`: MCP server (`aidrin-mcp`).
  - `telemetry/`: OpenTelemetry and MLflow integrations.
  - `skill/`: Bundled agent skill assets and references.
- **`web/`:** Flask web application (`routes/`, Jinja `templates/`, CSS/JS in `static/`, plus `globus.py`, `llm.py`, and `telemetry.py`).
- **`worker/`:** Celery worker application and scheduled cleanup tasks (`make_celery.py`, `tasks.py`).
- **`tests/`:** Offline `unit/` and `integration/` pytest suites, plus shared `fixtures/`.
- **`docs/`:** Sphinx source documentation (`docs/source/*.rst`) and build configuration.
- **`demos/`**, **`examples/`:** Demo YAML configs and sample datasets.
- **`docker/`**, **`hpc/`:** Container Compose definitions and HPC helper scripts.
- **`.github/`:** Issue templates (`.github/ISSUE_TEMPLATE/`), PR template ([.github/pull_request_template.md](.github/pull_request_template.md)), and CI workflows.

---

## Development Conventions

### Python Style and Docstrings

- **PEP 8 / Flake8:** Follow PEP 8 with the project limit (`max-line-length = 150`) configured in [tox.ini](tox.ini).
- **Docstrings:** Document public modules, functions, and classes using NumPy-style docstrings as outlined in [docs/source/contributing.rst](docs/source/contributing.rst):
  - **L1 (mandatory):** Summary, parameters, return values, raised exceptions, and TODOs.
  - **L2 (optional):** Notes on algorithms, data structures, or non-obvious logic.

### Frontend Formatting

- CSS and JavaScript files in `web/static/css` and `web/static/js` are checked with Prettier in CI ([.github/workflows/prettier.yml](.github/workflows/prettier.yml)).
- Reformat only lines you change; avoid whole-file reformatting on untouched lines.

### Commit Messages

- Write plain, human, present-tense commit subjects (for example, `Fix NaN crash in outlier summary`).
- Do not include "Generated with..." footers, robot emoji, em dashes, or AI `Co-authored-by:` trailers (see [AGENTS.md](AGENTS.md)).

### Surgical Changes

- Keep diffs focused on the issue being fixed. Do not edit untouched code, silence linters, or weaken existing assertions to make checks pass.
- When adding a new metric, place it in `aidrin/structured_data_metrics/`, register it in `aidrin/headless/api.py` (`METRIC_REGISTRY`) and `web/routes/`, add unit tests in `tests/unit/`, and update `docs/source/metric_names.rst` (checked by `tests/unit/test_docs_metric_names.py`).

---

## Contributing Changes

### Workflow

1. **Start from an issue:**
   Check existing issues or open a new one using the matching template in [.github/ISSUE_TEMPLATE/](.github/ISSUE_TEMPLATE/):
   - [Bug Report](.github/ISSUE_TEMPLATE/bug_report.md)
   - [Feature Request](.github/ISSUE_TEMPLATE/feature_request.md)
   - [Installation Problem](.github/ISSUE_TEMPLATE/install_problem.md)
   - [Question](.github/ISSUE_TEMPLATE/question.md)

2. **Create a branch from `develop`:**
   ```bash
   git fetch upstream
   git checkout -b fix/issue-<number> upstream/develop
   ```
   Do not create branches directly in `idtlab/AIDRIN` without prior discussion.

3. **Implement and test your changes:**
   - Add unit tests in `tests/unit/` or integration tests in `tests/integration/` for bug fixes and new behavior.
   - Update documentation under `docs/` whenever public APIs, CLI flags, metrics, or user workflows change.

4. **Verify locally:**
   Run `pytest`, `flake8`, and (if editing JS/CSS/HTML) Prettier and `node --check` before opening a pull request.

5. **Open a pull request targeting `develop`:**
   - Use [.github/pull_request_template.md](.github/pull_request_template.md) and link the issue (for example, `Closes #<number>`).
   - Check only the proposal and checklist boxes that genuinely apply.
   - State the exact commands you ran locally and what passed, failed, or was skipped.
   - Keep your branch up to date with `develop`.

### Review and Merging Rules

- PRs targeting `develop` require **1 maintainer approval**.
- PRs targeting `main` require **2 maintainer approvals**.
- Default merge strategy is **Squash and Merge** (long-lived feature branches stay in sync via merge commits rather than rebases; see [AGENTS.md](AGENTS.md)).
- PRs must pass all required CI checks (`tests`, `lint`, `prettier`, `build-docs`, and `uv` lock checks where applicable).

---

## Use of AI Tools

AI coding assistants may be used to help with research, drafting, refactoring, tests, and documentation, subject to full human accountability:

- **Human ownership:** You are responsible for every line in your pull request. Read [AGENTS.md](AGENTS.md), understand how the change works, and be ready to explain and revise it during review without relying on the tool.
- **Verify every claim:** Treat AI output as untrusted until verified against actual code and test runs. Do not cite untested commands, flags, metrics, or behavior.
- **Disclose assistance honestly:** If AI tools helped shape the changes or PR text, mention it clearly in the pull request description.
- **Clean git history:** Reserve `Co-authored-by:` strictly for human co-authors, and omit automated "Generated with..." footers or promotional tool links.

---

## Testing

AIDRIN's test suites run offline without a Celery broker, Redis server, or running Flask instance (`tests/integration/` runs Celery tasks eagerly). See [docs/source/testing.rst](docs/source/testing.rst) for module-by-module details.

Run from the repository root:

```bash
PYTHONPATH=. pytest tests/
```

Targeted suites:

```bash
PYTHONPATH=. pytest tests/unit/ -v
PYTHONPATH=. pytest tests/integration/ -v
PYTHONPATH=. pytest tests/unit/test_data_quality.py -v
```

Coverage across all three packages (`aidrin`, `web`, `worker`), matching CI in [.github/workflows/tests.yml](.github/workflows/tests.yml):

```bash
PYTHONPATH=. pytest tests/unit/ --cov=aidrin --cov=web --cov=worker --cov-report=term-missing
PYTHONPATH=. pytest tests/integration/ --cov=aidrin --cov=web --cov=worker --cov-append --cov-report=term-missing
```

Notes on environment-specific skips:

- Optional extra tests (for example `zarr`, `mlflow`, `agentic`, `mcp`, `globus`, and `telemetry`) skip automatically when those optional dependencies are absent.
- Tests marked `pdf_render` (`tests/integration/test_readiness_pdf_render.py`) skip locally unless WeasyPrint's native `pango`, `cairo`, and `glib` libraries are installed.
- `tests/unit/test_pdc_live.py` skips unless `PDC_TMPDIR` points to a running `pdc_server`; both PDC test modules skip on Windows.

---

## Linting, Formatting, and Pre-commit

Run Python linting from the repository root (matching [.github/workflows/lint.yml](.github/workflows/lint.yml)):

```bash
flake8 --config=tox.ini aidrin/ web/ worker/
```

If you edit files under `web/static/css` or `web/static/js`, verify Prettier formatting and JavaScript syntax (matching [.github/workflows/prettier.yml](.github/workflows/prettier.yml)):

```bash
npx --yes prettier@3 --check web/static/css web/static/js
node --check web/static/js/inspector.js
node --check web/static/js/main.js
```

Install and run pre-commit hooks ([.pre-commit-config.yaml](.pre-commit-config.yaml)) to catch trailing whitespace, missing end-of-file newlines, mixed line endings, and spelling issues:

```bash
pip install pre-commit
pre-commit install
pre-commit run --all-files
```

---

## Documentation

Sphinx documentation sources live under `docs/source/` with [docs/source/index.rst](docs/source/index.rst) as the master index.

To build the HTML documentation locally with warnings treated as errors (matching [.github/workflows/docs.yml](.github/workflows/docs.yml)):

```bash
pip install -r docs/requirements.txt
cd docs
make html SPHINXOPTS="-W --keep-going"
```

On Windows, run `make.bat html` inside `docs/`.

---

## Security

Do **not** report security vulnerabilities in public GitHub issues or pull requests.

Please report vulnerabilities privately following [SECURITY.md](SECURITY.md) via [GitHub private vulnerability reporting](https://github.com/idtlab/AIDRIN/security/advisories/new) or by emailing `security@aidrin.org`.

---

## Checklist for Contributors

Before submitting your pull request, verify:

- [ ] Your branch is created from `develop` in your fork and targets `develop`.
- [ ] The PR is linked to an existing GitHub issue (`Closes #<number>`).
- [ ] [.github/pull_request_template.md](.github/pull_request_template.md) sections and checkboxes are completed accurately.
- [ ] Tests cover bug fixes or new functionality, and `PYTHONPATH=. pytest tests/` passes locally.
- [ ] `flake8 --config=tox.ini aidrin/ web/ worker/` reports zero issues.
- [ ] Prettier and `node --check` pass if `web/static/css` or `web/static/js` files changed.
- [ ] Documentation under `docs/` (including `docs/source/metric_names.rst` for new metrics) is updated where needed.
- [ ] You understand every line changed, followed [AGENTS.md](AGENTS.md) commit rules, and disclosed AI assistance if used.

---

## Getting Help

- **Documentation:** [AIDRIN Read the Docs](https://aidrin.readthedocs.io/en/latest/) and [docs/source/contributing.rst](docs/source/contributing.rst)
- **Issues & Questions:** [GitHub Issues](https://github.com/idtlab/AIDRIN/issues)
- **Testing Reference:** [docs/source/testing.rst](docs/source/testing.rst)
- **Community Standards:** [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md)

Thank you for contributing to AIDRIN!
