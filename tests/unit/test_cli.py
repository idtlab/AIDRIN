"""Unit tests for the aidrin CLI (aidrin.headless.cli).

Covers argument parsing, helper utilities, and command dispatch using
sys.argv patching + stdout capture — no subprocess or network required.
"""

import importlib.util
import io
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd

# ---------------------------------------------------------------------------
# pkg_resources stub (mirrors other unit test files)
# ---------------------------------------------------------------------------

if "pkg_resources" not in sys.modules:
    _pkg = types.ModuleType("pkg_resources")

    class _FakeDist:
        version = "0.0.0"

    _pkg.get_distribution = lambda _name: _FakeDist()
    sys.modules["pkg_resources"] = _pkg


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _write_csv(df: pd.DataFrame) -> str:
    tmp = tempfile.NamedTemporaryFile(suffix=".csv", delete=False, mode="w")
    df.to_csv(tmp.name, index=False)
    tmp.close()
    return tmp.name


def _clean(path: str) -> None:
    try:
        os.unlink(path)
    except OSError:
        pass


def _write_json(value) -> str:
    tmp = tempfile.NamedTemporaryFile(suffix=".json", delete=False, mode="w")
    json.dump(value, tmp)
    tmp.close()
    return tmp.name


def _sample_df(n: int = 60) -> pd.DataFrame:
    rng = np.random.default_rng(42)
    return pd.DataFrame(
        {
            "age": rng.integers(20, 70, size=n),
            "income": rng.integers(20_000, 100_000, size=n),
            "sex": rng.choice(["M", "F"], size=n),
            "label": rng.choice(["<=50K", ">50K"], size=n),
        }
    )


def _run_cli(*argv: str) -> tuple[str, str, int]:
    """Invoke main() with the given argv, returning (stdout, stderr, exit_code)."""
    from aidrin.headless.cli import main

    out_buf = io.StringIO()
    err_buf = io.StringIO()
    exit_code = 0
    with patch("sys.argv", ["aidrin", *argv]), \
         patch("sys.stdout", out_buf), \
         patch("sys.stderr", err_buf):
        try:
            main()
        except SystemExit as exc:
            exit_code = exc.code if isinstance(exc.code, int) else 1
    return out_buf.getvalue(), err_buf.getvalue(), exit_code


# ===========================================================================
# Helper-function unit tests
# ===========================================================================


class TestParseList(unittest.TestCase):

    def setUp(self):
        from aidrin.headless.cli import _parse_list
        self._parse_list = _parse_list

    def test_none_returns_none(self):
        self.assertIsNone(self._parse_list(None))

    def test_empty_string_returns_none(self):
        self.assertIsNone(self._parse_list(""))

    def test_single_item(self):
        self.assertEqual(self._parse_list("age"), ["age"])

    def test_multiple_items(self):
        self.assertEqual(self._parse_list("age,income,sex"), ["age", "income", "sex"])

    def test_whitespace_stripped(self):
        self.assertEqual(self._parse_list(" age , income "), ["age", "income"])


class TestFmt(unittest.TestCase):

    def setUp(self):
        from aidrin.headless.cli import _fmt
        self._fmt = _fmt

    def test_float_formatted_to_4dp(self):
        self.assertEqual(self._fmt(0.123456789), "0.1235")

    def test_integer_as_string(self):
        self.assertEqual(self._fmt(42), "42")

    def test_string_passthrough(self):
        self.assertEqual(self._fmt("N/A"), "N/A")


class TestRoundFloats(unittest.TestCase):

    def setUp(self):
        from aidrin.headless.cli import _round_floats
        self._round_floats = _round_floats

    def test_rounds_top_level_float(self):
        self.assertEqual(self._round_floats(3.141592653), 3.1416)

    def test_rounds_nested_dict(self):
        result = self._round_floats({"a": 1.23456789, "b": "x"})
        self.assertAlmostEqual(result["a"], 1.2346, places=4)
        self.assertEqual(result["b"], "x")

    def test_rounds_list_elements(self):
        result = self._round_floats([1.11111, 2.22222])
        self.assertAlmostEqual(result[0], 1.1111, places=4)

    def test_integers_unchanged(self):
        self.assertEqual(self._round_floats(7), 7)

    def test_deeply_nested(self):
        data = {"outer": {"inner": 0.999999}}
        result = self._round_floats(data)
        self.assertAlmostEqual(result["outer"]["inner"], 1.0, places=4)


# ===========================================================================
# list command
# ===========================================================================


class TestListCommand(unittest.TestCase):

    def test_list_exits_zero(self):
        _, _, code = _run_cli("list")
        self.assertEqual(code, 0)

    def test_list_returns_valid_json(self):
        stdout, _, _ = _run_cli("list")
        data = json.loads(stdout)
        self.assertIsInstance(data, (dict, list))

    def test_list_contains_known_metrics(self):
        stdout, _, _ = _run_cli("list")
        text = stdout.lower()
        self.assertIn("completeness", text)
        self.assertIn("duplicity", text)
        self.assertIn("outliers", text)
        self.assertIn("outliers-custom", text)
        self.assertIn("file-reference-validation", text)

    def test_list_category_filter(self):
        stdout, _, _ = _run_cli("list", "--category", "data-quality")
        data = json.loads(stdout)
        self.assertIsInstance(data, (dict, list))


# ===========================================================================
# data-quality command
# ===========================================================================


class TestDataQualityCommand(unittest.TestCase):

    def setUp(self):
        self.csv = _write_csv(_sample_df())

    def tearDown(self):
        _clean(self.csv)

    def test_data_quality_exits_zero(self):
        _, _, code = _run_cli("data-quality", self.csv)
        self.assertEqual(code, 0)

    def test_data_quality_summary_contains_expected_sections(self):
        stdout, _, _ = _run_cli("data-quality", self.csv)
        self.assertIn("Completeness", stdout)
        self.assertIn("Duplicity", stdout)
        self.assertIn("Outliers", stdout)

    def test_data_quality_detail_returns_valid_json(self):
        stdout, _, _ = _run_cli("data-quality", self.csv, "--detail")
        data = json.loads(stdout)
        self.assertIsInstance(data, dict)

    def test_data_quality_detail_contains_expected_keys(self):
        stdout, _, _ = _run_cli("data-quality", self.csv, "--detail")
        data = json.loads(stdout)
        for key in ("completeness", "duplicity", "outliers"):
            self.assertIn(key, data, f"Missing key: {key}")

    def test_data_quality_detail_completeness_score_in_range(self):
        stdout, _, _ = _run_cli("data-quality", self.csv, "--detail")
        data = json.loads(stdout)
        score = data["completeness"].get("Overall Completeness")
        self.assertIsNotNone(score)
        self.assertGreaterEqual(score, 0.0)
        self.assertLessEqual(score, 1.0)


# ===========================================================================
# run <metric> command
# ===========================================================================


class TestRunCommand(unittest.TestCase):

    def setUp(self):
        self.csv = _write_csv(_sample_df())

    def tearDown(self):
        _clean(self.csv)

    def test_run_completeness_exits_zero(self):
        _, _, code = _run_cli("run", "completeness", self.csv)
        self.assertEqual(code, 0)

    def test_run_completeness_returns_json(self):
        stdout, _, _ = _run_cli("run", "completeness", self.csv)
        data = json.loads(stdout)
        self.assertIn("Overall Completeness", data)

    def test_run_duplicity_exits_zero(self):
        _, _, code = _run_cli("run", "duplicity", self.csv)
        self.assertEqual(code, 0)

    def test_run_duplicity_returns_json(self):
        stdout, _, _ = _run_cli("run", "duplicity", self.csv)
        data = json.loads(stdout)
        self.assertIn("Duplicity scores", data)

    def test_run_outliers_exits_zero(self):
        _, _, code = _run_cli("run", "outliers", self.csv)
        self.assertEqual(code, 0)

    def test_run_outliers_returns_json(self):
        stdout, _, _ = _run_cli("run", "outliers", self.csv)
        data = json.loads(stdout)
        self.assertIn("Outlier scores", data)

    def test_run_outliers_custom_returns_json(self):
        rules = json.dumps([{
            "id": "age-range",
            "target": "age",
            "target_type": "column",
            "criteria": {"type": "range", "min": 20, "max": 60},
        }])
        stdout, _, code = _run_cli(
            "run",
            "outliers-custom",
            self.csv,
            rules,
            "--max-outliers",
            "0",
        )
        self.assertEqual(code, 0)
        data = json.loads(stdout)
        self.assertIn("Rule summaries", data)
        self.assertEqual(data["Rule summaries"]["age-range"]["preview_limit"], 0)

    def test_run_outliers_custom_accepts_rule_shorthand(self):
        stdout, _, code = _run_cli(
            "run",
            "outliers-custom",
            self.csv,
            "--rule",
            "age >= 20 && age <= 60",
            "--max-outliers",
            "0",
        )
        self.assertEqual(code, 0)
        data = json.loads(stdout)
        self.assertIn("age-1", data["Rule summaries"])
        self.assertEqual(data["Rule summaries"]["age-1"]["preview_limit"], 0)

    def test_run_outliers_custom_rejects_mixed_target_shorthand(self):
        _, stderr, code = _run_cli(
            "run",
            "outliers-custom",
            self.csv,
            "--rule",
            "age >= 20 && income <= 100000",
        )
        self.assertNotEqual(code, 0)
        self.assertIn("same target", stderr)

    def test_run_outliers_custom_accepts_rules_file(self):
        rules_path = _write_json([{
            "id": "age-range",
            "target": "age",
            "target_type": "column",
            "criteria": {"type": "range", "min": 20, "max": 60},
        }])
        try:
            stdout, _, code = _run_cli(
                "run",
                "outliers-custom",
                self.csv,
                "--rules-file",
                rules_path,
            )
        finally:
            _clean(rules_path)
        self.assertEqual(code, 0)
        self.assertIn("age-range", json.loads(stdout)["Rule summaries"])

    def test_run_outliers_custom_compares_columns_from_rules_file(self):
        csv_path = _write_csv(pd.DataFrame({"lower": [1, 3], "upper": [2, 2]}))
        rules_path = str(Path(__file__).resolve().parents[2] / "examples" / "cross_variable_outlier_rules.json")
        try:
            stdout, stderr, code = _run_cli("run", "outliers-custom", csv_path, "--rules-file", rules_path)
        finally:
            _clean(csv_path)
        self.assertEqual(code, 0, stderr)
        result = json.loads(stdout)
        self.assertEqual(result["Rule summaries"]["ordered-bounds"]["outlier"], 1)
        self.assertEqual(result["Outlier export"]["ordered-bounds"][0]["reference_values"], {"upper": 2})

    def test_run_outliers_custom_rejects_rules_file_with_rule(self):
        rules_path = _write_json([])
        try:
            _, stderr, code = _run_cli(
                "run",
                "outliers-custom",
                self.csv,
                "--rules-file",
                rules_path,
                "--rule",
                "age >= 20",
            )
        finally:
            _clean(rules_path)
        self.assertNotEqual(code, 0)
        self.assertIn("exactly one custom-outlier rule source", stderr)

    def test_run_correlations_exits_zero(self):
        _, _, code = _run_cli("run", "correlations", self.csv, "age,income,sex")
        self.assertEqual(code, 0)

    def test_shortcut_metric_name(self):
        """aidrin completeness <file> maps to aidrin run completeness <file>."""
        _, _, code = _run_cli("completeness", self.csv)
        self.assertEqual(code, 0)

    # --- hipaa-compliance wiring ------------------------------------------

    def test_run_hipaa_compliance_exits_zero(self):
        _, _, code = _run_cli("run", "hipaa-compliance", self.csv, "age,income,sex")
        self.assertEqual(code, 0)

    def test_run_hipaa_compliance_no_phi_returns_empty(self):
        # age (2-digit) and sex (M/F) match no PHI pattern. NB: income is
        # deliberately excluded — 5-digit incomes can match the postal-code
        # candidate regex and validate as real ZIPs (a detector false positive).
        stdout, _, _ = _run_cli("run", "hipaa-compliance", self.csv, "age,sex")
        self.assertEqual(json.loads(stdout), {})

    def test_run_hipaa_compliance_detects_phi(self):
        csv = _write_csv(pd.DataFrame({
            "contact": ["a@b.com", "c@d.org"],
            "age": [30, 40],
        }))
        try:
            stdout, _, code = _run_cli("run", "hipaa-compliance", csv, "contact")
            self.assertEqual(code, 0)
            data = json.loads(stdout)
            self.assertIn("contact", data)
            self.assertIn("EMAIL_ADDRESS", data["contact"]["potential_types_detected"])
        finally:
            _clean(csv)

    def test_shortcut_multiword_metric(self):
        """aidrin hipaa-compliance <file> ... routes to `run` (guards the
        multi-word shortcut fix: the old code passed underscore form to the
        dash-only `run` subparser and errored)."""
        _, _, code = _run_cli("hipaa-compliance", self.csv, "age,income,sex")
        self.assertEqual(code, 0)

    def test_shortcut_underscore_form_resolves(self):
        """Underscore shortcut form also resolves after dash normalization."""
        _, _, code = _run_cli("hipaa_compliance", self.csv, "age,income,sex")
        self.assertEqual(code, 0)


class TestDifferentialPrivacyNoisyOutput(unittest.TestCase):
    """--noisy-output / --no-noisy-output for `aidrin run differential-privacy`."""

    def setUp(self):
        self.csv = _write_csv(_sample_df())

    def tearDown(self):
        _clean(self.csv)

    def test_noisy_output_writes_to_given_path_and_reports_it(self):
        import tempfile
        tmp_dir = tempfile.mkdtemp()
        target = os.path.join(tmp_dir, "custom", "noisy.csv")

        stdout, stderr, code = _run_cli(
            "run", "differential-privacy", self.csv, "age,income", "0.5",
            "--noisy-output", target,
        )

        self.assertEqual(code, 0, msg=stderr)
        payload = json.loads(stdout)
        self.assertTrue(os.path.exists(target))
        self.assertEqual(payload["Noisy file path"], os.path.realpath(target))

    def test_no_noisy_output_skips_writing(self):
        stdout, stderr, code = _run_cli(
            "run", "differential-privacy", self.csv, "age,income", "0.5",
            "--no-noisy-output",
        )

        self.assertEqual(code, 0, msg=stderr)
        payload = json.loads(stdout)
        self.assertEqual(
            payload["Noisy file saved"], "Skipped (readiness report preview only)"
        )
        self.assertNotIn("Noisy file path", payload)


# ===========================================================================
# hipaa summary line (_summarize_metric)
# ===========================================================================


class TestSummarizeHipaa(unittest.TestCase):

    def _capture(self, metric_name: str, result: dict) -> str:
        from aidrin.headless.cli import _summarize_metric
        buf = io.StringIO()
        with patch("sys.stdout", buf):
            _summarize_metric(metric_name, result)
        return buf.getvalue()

    def test_no_phi_message(self):
        out = self._capture("hipaa_compliance", {})
        self.assertIn("No PHI detected", out)

    def test_findings_printed(self):
        out = self._capture("hipaa_compliance", {
            "contact": {
                "total_flags": 2,
                "potential_types_detected": ["EMAIL_ADDRESS"],
                "examples": ["a@b.com"],
            },
        })
        self.assertIn("contact", out)
        self.assertIn("2 flag", out)
        self.assertIn("EMAIL_ADDRESS", out)


# ===========================================================================
# run_metric metric-name resolution (dash / underscore)
# ===========================================================================


class TestRunMetricNameResolution(unittest.TestCase):

    def setUp(self):
        self.csv = _write_csv(_sample_df())

    def tearDown(self):
        _clean(self.csv)

    def test_hipaa_in_registry(self):
        from aidrin.headless.api import METRIC_REGISTRY
        self.assertIn("hipaa_compliance", METRIC_REGISTRY)

    def test_dash_form_resolves(self):
        from aidrin.headless.api import run_metric
        result = run_metric(
            "hipaa-compliance", self.csv, columns="age,income,sex", save_images=False
        )
        self.assertIsInstance(result, dict)

    def test_underscore_form_resolves(self):
        from aidrin.headless.api import run_metric
        result = run_metric(
            "hipaa_compliance", self.csv, columns="age,income,sex", save_images=False
        )
        self.assertIsInstance(result, dict)

    def test_dash_and_underscore_equivalent(self):
        from aidrin.headless.api import run_metric
        dash = run_metric("hipaa-compliance", self.csv, columns="age", save_images=False)
        under = run_metric("hipaa_compliance", self.csv, columns="age", save_images=False)
        self.assertEqual(dash, under)

    def test_missing_columns_raises(self):
        from aidrin.headless.api import run_metric
        with self.assertRaises(ValueError):
            run_metric("hipaa-compliance", self.csv, save_images=False)


class TestFileReferenceValidationInterfaces(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.base_dir = self.temp_dir.name
        self.target_path = os.path.join(self.base_dir, "artifact.bin")
        with open(self.target_path, "wb") as handle:
            handle.write(b"aidrin")
        self.csv = os.path.join(self.base_dir, "manifest.csv")
        pd.DataFrame({"file_path": ["artifact.bin", "missing.bin"]}).to_csv(self.csv, index=False)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_cli_forwards_targets_base_dir_and_caps(self):
        stdout, stderr, code = _run_cli(
            "run",
            "file-reference-validation",
            self.csv,
            "file_path",
            "--base-dir",
            self.base_dir,
            "--max-results",
            "1",
            "--scan-limit",
            "1",
        )
        self.assertEqual(code, 0, stderr)
        result = json.loads(stdout)
        self.assertEqual(result["Summary"]["scanned_values"], 1)
        self.assertEqual(result["Summary"]["unscanned_values"], 1)
        self.assertEqual(result["File metadata"][0]["size_bytes"], 6)

    def test_cli_supports_regex_target_matching(self):
        stdout, stderr, code = _run_cli(
            "run",
            "file-reference-validation",
            self.csv,
            r"file_[a-z]{1,4}",
            "--target-match",
            "regex",
            "--base-dir",
            self.base_dir,
        )
        self.assertEqual(code, 0, stderr)
        result = json.loads(stdout)
        self.assertEqual(list(result["Target summaries"]), ["file_path"])

    def test_string_api_preserves_regex_target_commas(self):
        from aidrin.headless.api import run_metric

        result = run_metric(
            "file-reference-validation",
            self.csv,
            path_targets=r"file_[a-z]{1,4}",
            target_match="regex",
            base_dir=self.base_dir,
            save_images=False,
        )

        self.assertEqual(list(result["Target summaries"]), ["file_path"])

    def test_run_metric_requires_path_targets(self):
        from aidrin.headless.api import run_metric

        with self.assertRaisesRegex(ValueError, "path_targets is required"):
            run_metric("file-reference-validation", self.csv, save_images=False)

    def test_batch_normalizes_and_forwards_file_reference_options(self):
        from aidrin.headless.api import run_batch_metrics
        from aidrin.headless.config import HeadlessConfig

        config = HeadlessConfig.from_dict({
            "file-path": self.csv,
            "metrics": ["file-reference-validation"],
            "path-targets": r"file_[a-z]{1,4}",
            "base-dir": self.base_dir,
            "max-results": 1,
            "scan-limit": 1,
            "target-match": "regex",
            "save-images": False,
        })
        self.assertEqual(config.path_targets, [r"file_[a-z]{1,4}"])
        self.assertEqual(config.target_match, "regex")
        result = run_batch_metrics(config)
        metric_result = result["file_reference_validation"]
        self.assertEqual(metric_result["Summary"]["scanned_values"], 1)
        self.assertEqual(metric_result["Summary"]["unscanned_values"], 1)
        self.assertEqual(len(metric_result["File metadata"]), 1)


class TestCustomOutlierRulesFile(unittest.TestCase):

    def setUp(self):
        self.csv = _write_csv(_sample_df())
        self.rules = [{
            "id": "age-range",
            "target": "age",
            "target_type": "column",
            "criteria": {"type": "range", "min": 20, "max": 60},
        }]

    def tearDown(self):
        _clean(self.csv)

    def test_run_metric_accepts_rules_file(self):
        from aidrin.headless.api import run_metric

        rules_path = _write_json(self.rules)
        try:
            result = run_metric("outliers-custom", self.csv, rules_file=rules_path, save_images=False)
        finally:
            _clean(rules_path)
        self.assertIn("age-range", result["Rule summaries"])

    def test_rules_file_errors_are_specific(self):
        from aidrin.headless.api import run_metric

        with self.assertRaisesRegex(ValueError, "Unable to read custom-outlier rules file"):
            run_metric("outliers-custom", self.csv, rules_file="/not/a/rules-file.json", save_images=False)

        malformed_path = tempfile.NamedTemporaryFile(suffix=".json", delete=False, mode="w")
        malformed_path.write("{")
        malformed_path.close()
        try:
            with self.assertRaisesRegex(ValueError, "Invalid JSON in custom-outlier rules file"):
                run_metric("outliers-custom", self.csv, rules_file=malformed_path.name, save_images=False)
        finally:
            _clean(malformed_path.name)

        object_path = _write_json({"rules": self.rules})
        try:
            with self.assertRaisesRegex(ValueError, "must contain a JSON array"):
                run_metric("outliers-custom", self.csv, rules_file=object_path, save_images=False)
        finally:
            _clean(object_path)

    def test_empty_rules_file_reaches_existing_validator(self):
        from aidrin.headless.api import run_metric

        rules_path = _write_json([])
        try:
            with self.assertRaisesRegex(ValueError, "non-empty list"):
                run_metric("outliers-custom", self.csv, rules_file=rules_path, save_images=False)
        finally:
            _clean(rules_path)

    def test_rule_sources_must_not_be_mixed(self):
        from aidrin.headless.api import run_metric

        rules_path = _write_json(self.rules)
        inline_rules = json.dumps(self.rules)
        try:
            with self.assertRaisesRegex(ValueError, "Provide exactly one custom-outlier rule source"):
                run_metric(
                    "outliers-custom",
                    self.csv,
                    rules_json=inline_rules,
                    rules_file=rules_path,
                    save_images=False,
                )
        finally:
            _clean(rules_path)


# ===========================================================================
# add-custom-module command
# ===========================================================================


class TestAddCustomModuleCommand(unittest.TestCase):

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_creates_template_file(self):
        _, _, code = _run_cli("add-custom-module", "mymetric", "--dir", self.tmpdir)
        self.assertEqual(code, 0)
        files = os.listdir(self.tmpdir)
        self.assertTrue(any("mymetric" in f for f in files), f"No template file found in {files}")

    def test_duplicate_name_does_not_crash(self):
        _run_cli("add-custom-module", "mymetric", "--dir", self.tmpdir)
        _, _, code = _run_cli("add-custom-module", "mymetric", "--dir", self.tmpdir)
        # Should print a message but not raise — exit 0
        self.assertEqual(code, 0)

    def test_scaffolded_template_matches_web_ui_template(self):
        """The CLI/MCP scaffold and the web Custom Metrics panel used to keep
        two independently-hand-written copies of the starter template, which
        had drifted (the CLI copy's remedy() docstring didn't mention the
        metric_results kwarg at all). Both now import the same
        aidrin.custom_metrics.template.CUSTOM_DR_TEMPLATE constant, so this
        just has to prove the CLI's generated file matches it exactly."""
        from aidrin.custom_metrics.template import CUSTOM_DR_TEMPLATE
        from web.routes.custom import _STARTER_TEMPLATE

        self.assertEqual(_STARTER_TEMPLATE, CUSTOM_DR_TEMPLATE)

        _run_cli("add-custom-module", "mymetric", "--dir", self.tmpdir)
        generated_path = os.path.join(self.tmpdir, "mymetric.py")
        with open(generated_path) as f:
            content = f.read()
        self.assertEqual(content, CUSTOM_DR_TEMPLATE)
        self.assertIn('kwargs.get("metric_results", {})', content)


# ===========================================================================
# `aidrin run custom` — non-CSV formats
# ===========================================================================

_CUSTOM_SCRIPT = """
from aidrin.custom_metrics.base_dr import BaseDRAgent

class CustomDR(BaseDRAgent):
    def metric(self, **kwargs):
        return {"row_count": len(self.dataset)}

    def remedy(self, **kwargs):
        return self.dataset.copy()
"""


class TestCustomMetricMultiFormat(unittest.TestCase):
    """`run custom` used to call pd.read_csv() unconditionally, so passing a
    non-CSV dataset would silently misparse it. These tests confirm the CLI's
    --file-type override is actually threaded through to the reader."""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.script = os.path.join(self.tmpdir, "my_audit.py")
        with open(self.script, "w") as f:
            f.write(_CUSTOM_SCRIPT)
        self.parquet = os.path.join(self.tmpdir, "data.parquet")
        _sample_df(5).to_parquet(self.parquet)

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_run_custom_metric_on_parquet_infers_type_from_extension(self):
        stdout, stderr, code = _run_cli("run", "custom", self.script, self.parquet, "metric")
        self.assertEqual(code, 0, stderr)
        result = json.loads(stdout)
        self.assertEqual(result["row_count"], 5)

    def test_run_custom_metric_on_parquet_with_explicit_file_type(self):
        stdout, stderr, code = _run_cli(
            "run", "custom", self.script, self.parquet, "metric", "--file-type", "parquet"
        )
        self.assertEqual(code, 0, stderr)
        result = json.loads(stdout)
        self.assertEqual(result["row_count"], 5)

    def test_run_custom_remedy_on_parquet_saves_csv(self):
        stdout, stderr, code = _run_cli(
            "run", "custom", self.script, self.parquet, "remedy", "--file-type", "parquet"
        )
        self.assertEqual(code, 0, stderr)
        self.assertIn("Remedied data saved to:", stdout)
        saved_path = stdout.split("Remedied data saved to:", 1)[1].strip()
        self.assertTrue(saved_path.endswith(".csv"))
        self.assertTrue(os.path.exists(saved_path))

    def test_run_custom_remedy_with_diff_flag_prints_before_after_json(self):
        stdout, stderr, code = _run_cli(
            "run", "custom", self.script, self.parquet, "remedy", "--file-type", "parquet", "--diff"
        )
        self.assertEqual(code, 0, stderr)
        # stdout must be pure JSON so downstream tools can parse it; the
        # human-readable note goes to stderr.
        data = json.loads(stdout)
        self.assertEqual(data["before"], {"row_count": 5})
        self.assertEqual(data["after"], {"row_count": 5})
        self.assertTrue(os.path.exists(data["remedied_file"]))
        self.assertIn("Remedied data saved to:", stderr)

    def test_run_custom_remedy_with_diff_flag_honors_output(self):
        out_path = os.path.join(self.tmpdir, "diff.json")
        stdout, stderr, code = _run_cli(
            "run", "custom", self.script, self.parquet, "remedy", "--file-type", "parquet", "--diff", "-o", out_path
        )
        self.assertEqual(code, 0, stderr)
        with open(out_path, encoding="utf-8") as f:
            self.assertEqual(json.load(f), json.loads(stdout))

    def test_run_custom_metric_with_diff_flag_errors(self):
        """--diff only makes sense alongside the remedy action."""
        stdout, stderr, code = _run_cli(
            "run", "custom", self.script, self.parquet, "metric", "--file-type", "parquet", "--diff"
        )
        self.assertNotEqual(code, 0)

    def test_run_custom_metric_on_hyphenated_path(self):
        """`metric` used to route through run_metric(), which lowercased and
        underscored the script path before resolving it — corrupting any
        path with a hyphen or mixed case and surfacing as a misleading
        "Unknown metric" error, even though `remedy` (which bypasses that
        mangling) worked fine for the same path."""
        project_dir = os.path.join(self.tmpdir, "My-Project")
        os.makedirs(project_dir)
        hyphenated_script = os.path.join(project_dir, "My-Audit.py")
        with open(hyphenated_script, "w") as f:
            f.write(_CUSTOM_SCRIPT)

        stdout, stderr, code = _run_cli(
            "run", "custom", hyphenated_script, self.parquet, "metric", "--file-type", "parquet"
        )
        self.assertEqual(code, 0, stderr)
        result = json.loads(stdout)
        self.assertEqual(result["row_count"], 5)


# ===========================================================================
# Custom loader (--loader / add-custom-loader)
# ===========================================================================


class TestCustomLoaderCLI(unittest.TestCase):

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.csv_path = _write_csv(_sample_df(20))
        self.loader_path = os.path.join(self.tmpdir, "fake_loader.py")
        with open(self.loader_path, "w", encoding="utf-8") as handle:
            handle.write(
                "import pandas as pd\n"
                "def load(path, **kwargs):\n"
                "    return pd.DataFrame({'loader_col': [1, 2, 3], 'y': [0.1, 0.2, 0.3]})\n"
            )

    def tearDown(self):
        import shutil
        _clean(self.csv_path)
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_add_custom_loader_creates_template(self):
        out, err, code = _run_cli(
            "add-custom-loader", "my_ingest", "--dir", self.tmpdir
        )
        self.assertEqual(code, 0, msg=err or out)
        path = os.path.join(self.tmpdir, "my_ingest.py")
        self.assertTrue(os.path.exists(path))
        with open(path, encoding="utf-8") as handle:
            body = handle.read()
        self.assertIn("def load", body)

    def test_run_completeness_with_loader(self):
        out, err, code = _run_cli(
            "run",
            "completeness",
            self.csv_path,
            "--loader",
            f"{self.loader_path}:load",
        )
        self.assertEqual(code, 0, msg=err or out)
        payload = json.loads(out)
        blob = json.dumps(payload)
        self.assertIn("loader_col", blob)

    def test_loader_format_mismatch_reports_input_and_original_error(self):
        loader = os.path.join(self.tmpdir, "json_loader.py")
        with open(loader, "w", encoding="utf-8") as handle:
            handle.write(
                "import pandas as pd\n"
                "def load(path, **kwargs):\n"
                "    return pd.read_json(path)\n"
            )
        matching = os.path.join(self.tmpdir, "data.json")
        with open(matching, "w", encoding="utf-8") as handle:
            json.dump([{"value": 1}, {"value": 2}], handle)
        out, err, code = _run_cli(
            "run", "completeness", matching, "--loader", f"{loader}:load"
        )
        self.assertEqual(code, 0, msg=err or out)
        out, err, code = _run_cli(
            "run", "completeness", self.csv_path, "--loader", f"{loader}:load"
        )
        self.assertNotEqual(code, 0)
        # Loader errors name files, not absolute paths (they also reach web users).
        self.assertIn(os.path.basename(self.csv_path), err)
        self.assertIn("json_loader.py:load", err)
        self.assertNotIn(self.tmpdir, err)
        self.assertIn("Check that the file format matches what this loader expects", err)
        self.assertIn("Original error: ValueError:", err)

    def test_failed_loader_exits_nonzero(self):
        bad = os.path.join(self.tmpdir, "bad_loader.py")
        with open(bad, "w", encoding="utf-8") as handle:
            handle.write("def load(path, **kwargs):\n    return None\n")
        # Use an unsupported extension so success cannot come from a built-in reader.
        weird = os.path.join(self.tmpdir, "data.weird")
        with open(weird, "w", encoding="utf-8") as handle:
            handle.write("x")
        out, err, code = _run_cli(
            "run",
            "completeness",
            weird,
            "--loader",
            f"{bad}:load",
        )
        self.assertNotEqual(code, 0)
        combined = (err or "") + (out or "")
        self.assertIn("Custom loader", combined)
        self.assertIn("None", combined)


# ===========================================================================
# Frame cache cleanup
# ===========================================================================


def _frame_cache_siblings(path: str) -> list[str]:
    directory = os.path.dirname(path) or "."
    prefix = os.path.basename(path)
    return [f for f in os.listdir(directory) if f.startswith(prefix) and f.endswith(".aidrin.feather")]


class TestFrameCacheCleanup(unittest.TestCase):
    """The CLI reads files from arbitrary disk locations with no periodic
    reaper (unlike the web app's managed upload folder), so it must remove
    its own ``.aidrin.feather`` cache sidecar after each invocation."""

    def setUp(self):
        self.csv = _write_csv(_sample_df())

    def tearDown(self):
        for name in _frame_cache_siblings(self.csv):
            _clean(os.path.join(os.path.dirname(self.csv) or ".", name))
        _clean(self.csv)

    def test_no_cache_sidecar_left_after_run_command(self):
        _run_cli("run", "completeness", self.csv)
        self.assertEqual(_frame_cache_siblings(self.csv), [])

    def test_no_cache_sidecar_left_after_data_quality_command(self):
        _run_cli("data-quality", self.csv)
        self.assertEqual(_frame_cache_siblings(self.csv), [])

    def test_no_cache_sidecar_left_after_failed_run(self):
        # Nonexistent target column still exercises read_file() before failing.
        _run_cli("run", "class-imbalance", self.csv, "not_a_real_column")
        self.assertEqual(_frame_cache_siblings(self.csv), [])


# ===========================================================================
# Error handling
# ===========================================================================


class TestCLIErrorHandling(unittest.TestCase):

    def test_missing_file_exits_nonzero(self):
        _, _, code = _run_cli("run", "completeness", "/nonexistent/path/data.csv")
        self.assertNotEqual(code, 0)

    def test_missing_file_writes_to_stderr(self):
        _, stderr, _ = _run_cli("run", "completeness", "/nonexistent/path/data.csv")
        self.assertIn("Error", stderr)

    def test_no_command_exits_nonzero(self):
        _, _, code = _run_cli()
        self.assertNotEqual(code, 0)


class TestLocalFailuresExitNonZero(unittest.TestCase):
    """A result carrying ``ErrorType`` is a failed run and exits 1 (issue #296).

    The JSON still goes to stdout so scripts that parse it keep working. A plain
    ``{"Error": ...}`` is a metric declining to score the input and exits 0.
    """

    ERROR_RESULT = {"Error": "Target feature 'nosuchcol' not found in the dataset", "ErrorType": "Validation Error"}
    METRIC_ERROR_RESULT = {"Error": "No numerical features found in the dataset."}

    def setUp(self):
        self.csv = _write_csv(_sample_df())

    def tearDown(self):
        _clean(self.csv)

    def _assert_failed_with_json(self, out, err, code):
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out)["ErrorType"], "Validation Error")
        self.assertIn("Validation Error: Target feature 'nosuchcol' not found", err)

    def test_real_validation_error_exits_1(self):
        out, err, code = _run_cli("run", "class-imbalance", self.csv, "nosuchcol")
        self._assert_failed_with_json(out, err, code)

    def test_metric_input_errors_exit_1(self):
        cases = [
            ("representation-rate", ("missing",), "missing"),
            ("statistical-rates", ("label", "missing"), "missing"),
            ("feature-relevance", ("sex", "missing", "label"), "missing"),
            ("feature-coverage-ratio", ("--threshold", "1.5"), "threshold"),
            ("null-count-trend", ("--batch-column", "missing"), "missing"),
            ("temporal-completeness", ("--timestamp-column", "age"), "numeric"),
            ("row-level-completeness", ("--required-columns", "missing"), "missing"),
            ("duplicity-by-features", ("--duplicate-columns", "missing"), "missing"),
        ]
        for metric, args, message in cases:
            with self.subTest(metric=metric):
                out, err, code = _run_cli("run", metric, self.csv, *args)
                self.assertEqual(code, 1, err)
                self.assertEqual(json.loads(out)["ErrorType"], "Validation Error")
                self.assertIn("Error: Validation Error:", err)
                self.assertIn(message, err)

    def test_outliers_processing_failure_exits_1(self):
        with patch("aidrin.structured_data_metrics.outliers.read_file", return_value=None):
            out, err, code = _run_cli("run", "outliers", self.csv)
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out)["ErrorType"], "Processing Error")
        self.assertIn("Error: Processing Error:", err)

    def test_metrics_that_cannot_score_exit_0(self):
        csv = _write_csv(pd.DataFrame({"group": ["a", "b"], "empty": [None, None]}))
        try:
            for metric, args in [("outliers", ()), ("representation-rate", ("empty",))]:
                with self.subTest(metric=metric):
                    out, err, code = _run_cli("run", metric, csv, *args)
                    self.assertEqual(code, 0, err)
                    result = json.loads(out)
                    self.assertIn("Error", result)
                    self.assertNotIn("ErrorType", result)
        finally:
            _clean(csv)

    def test_run_error_result_exits_1(self):
        with patch("aidrin.headless.api.run_metric", return_value=self.ERROR_RESULT):
            out, err, code = _run_cli("run", "completeness", self.csv)
        self._assert_failed_with_json(out, err, code)

    def test_shortcut_error_result_exits_1(self):
        # `aidrin completeness ...` is rewritten to `["run", "completeness"]`
        # before parse_args, so this covers the `run` branch, not the
        # (currently unreachable) top-level-shortcut branch in main().
        with patch("aidrin.headless.api.run_metric", return_value=self.ERROR_RESULT):
            out, err, code = _run_cli("completeness", self.csv)
        self._assert_failed_with_json(out, err, code)

    # The next three commands cannot produce a top-level ``ErrorType`` locally:
    # data-quality and batch go through run_batch_metrics, which keys its result
    # by metric name, and summarize_dataset raises instead of returning an error
    # dict. A real failure in them already exits 1 via main()'s except handler
    # (see TestCLIErrorHandling). These patch the API to check that _exit_if_failed
    # keeps the remote path, which *can* return that shape, behaving the same.

    def test_data_quality_error_result_exits_1_instead_of_summarizing(self):
        with patch("aidrin.headless.api.run_data_quality", return_value=self.ERROR_RESULT):
            out, err, code = _run_cli("data-quality", self.csv)
        self._assert_failed_with_json(out, err, code)
        self.assertNotIn("Data Quality Summary", out)

    def test_summarize_error_result_exits_1(self):
        with patch("aidrin.headless.api.summarize_dataset", return_value=self.ERROR_RESULT):
            out, err, code = _run_cli("summarize", self.csv, "--summary")
        self._assert_failed_with_json(out, err, code)

    def test_batch_error_result_exits_1(self):
        config = _write_json({"file-path": self.csv, "metrics": ["completeness"]})
        try:
            with patch("aidrin.headless.api.run_batch_metrics", return_value=self.ERROR_RESULT):
                out, err, code = _run_cli("batch", config)
        finally:
            _clean(config)
        self._assert_failed_with_json(out, err, code)

    def test_batch_per_metric_error_still_exits_0(self):
        config = _write_json({"file-path": self.csv, "metrics": ["completeness"]})
        result = {"completeness": dict(self.ERROR_RESULT)}
        try:
            with patch("aidrin.headless.api.run_batch_metrics", return_value=result):
                out, _err, code = _run_cli("batch", config)
        finally:
            _clean(config)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["completeness"]["ErrorType"], "Validation Error")

    def test_error_result_still_written_to_output_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "out.json"
            with patch("aidrin.headless.api.run_metric", return_value=self.ERROR_RESULT):
                _out, _err, code = _run_cli("run", "completeness", self.csv, "-o", str(target))
            self.assertEqual(code, 1)
            self.assertEqual(json.loads(target.read_text())["ErrorType"], "Validation Error")

    def test_plain_error_result_exits_0(self):
        with patch("aidrin.headless.api.run_metric", return_value=self.METRIC_ERROR_RESULT):
            out, _err, code = _run_cli("run", "outliers", self.csv)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out), self.METRIC_ERROR_RESULT)


# ===========================================================================
# selected-keys (HDF5 / Zarr)
# ===========================================================================


class TestSelectedKeysCLI(unittest.TestCase):
    """CLI --selected-keys for multi-array Zarr stores."""

    @classmethod
    def setUpClass(cls):
        pytest = __import__("pytest")
        zarr = pytest.importorskip("zarr")
        cls._tmpdir = tempfile.TemporaryDirectory()
        store = os.path.join(cls._tmpdir.name, "pick.zarr")
        root = zarr.open_group(store, mode="w")
        for name, length in (("age", 20), ("income", 20), ("meta", 1)):
            arr = root.create_array(name, shape=(length,), dtype="f8")
            arr[:] = np.arange(length, dtype=np.float64)
        cls.store = store

    @classmethod
    def tearDownClass(cls):
        cls._tmpdir.cleanup()

    def test_run_completeness_with_selected_keys(self):
        stdout, stderr, code = _run_cli(
            "run",
            "completeness",
            self.store,
            "--selected-keys",
            "age,income",
        )
        self.assertEqual(code, 0, msg=stderr)
        payload = json.loads(stdout)
        scores = payload.get("Completeness scores", {})
        self.assertIn("age", scores)
        self.assertIn("income", scores)
        self.assertNotIn("meta", scores)

    def test_summarize_with_selected_keys(self):
        stdout, stderr, code = _run_cli(
            "summarize",
            self.store,
            "--selected-keys",
            "age",
        )
        self.assertEqual(code, 0, msg=stderr)
        payload = json.loads(stdout)
        self.assertEqual(payload["shape"]["columns"], 1)
        self.assertIn("age", payload.get("numerical", {}))

    def test_build_file_info_includes_selected_keys(self):
        from aidrin.headless.runners import _build_file_info, using_selected_keys

        with using_selected_keys(["S1/X", "S1/Y"]):
            info = _build_file_info(self.store, None, None)
        self.assertEqual(info[2], ".zarr")
        self.assertEqual(info[3], ["S1/X", "S1/Y"])


if __name__ == "__main__":
    unittest.main()


# ---------------------------------------------------------------------------
# Tracking discovery and report attachment on the CLI path
# ---------------------------------------------------------------------------


class TestTrackingDiscovery(unittest.TestCase):
    """The skill needs to know whether this assessment is being recorded.

    On the MCP path that rides on list_metrics; the CLI had no equivalent, so
    the skill's tracking workflow was unreachable there.
    """

    def tearDown(self):
        from aidrin.telemetry import mlflow_sink

        mlflow_sink.reset()
        for var in ("AIDRIN_MLFLOW_ENABLED", "MLFLOW_TRACKING_URI", "MLFLOW_ALLOW_FILE_STORE"):
            os.environ.pop(var, None)

    def test_list_output_stays_a_plain_catalogue(self):
        """Scripts parse this; the capability must not appear among categories."""
        stdout, _, code = _run_cli("list")
        self.assertEqual(code, 0)
        payload = json.loads(stdout)
        self.assertNotIn("mlflow_enabled", payload)
        for entries in payload.values():
            self.assertIsInstance(entries, list)

    def test_capabilities_flag_reports_tracking_off(self):
        stdout, _, code = _run_cli("list", "--capabilities")
        self.assertEqual(code, 0)
        payload = json.loads(stdout)
        self.assertIn("metrics", payload)
        self.assertFalse(payload["mlflow_enabled"])

    @unittest.skipUnless(
        importlib.util.find_spec("mlflow"), "requires the [mlflow] extra"
    )
    def test_capabilities_flag_reports_tracking_on(self):
        import tempfile

        from aidrin.telemetry import mlflow_sink

        os.environ["MLFLOW_ALLOW_FILE_STORE"] = "true"
        os.environ["MLFLOW_TRACKING_URI"] = f"file://{tempfile.mkdtemp()}"
        os.environ["AIDRIN_MLFLOW_ENABLED"] = "1"
        mlflow_sink.reset()

        stdout, _, code = _run_cli("list", "--capabilities")
        self.assertEqual(code, 0)
        payload = json.loads(stdout)
        self.assertTrue(payload["mlflow_enabled"])
        self.assertEqual(payload["experiment"], "aidrin")


class TestBatchReportAttachment(unittest.TestCase):
    """`aidrin batch --report` attaches the finished report to the assessment.

    Without it a CLI assessment records its scores but loses the interpretation
    written alongside them.
    """

    def setUp(self):
        import tempfile

        self.csv = _write_csv(_sample_df())
        self.report = tempfile.NamedTemporaryFile(suffix=".md", delete=False, mode="w")
        self.report.write("# Readiness report\n")
        self.report.close()
        self.cfg = tempfile.NamedTemporaryFile(suffix=".json", delete=False, mode="w")
        json.dump({"file_path": self.csv, "metrics": ["completeness"],
                   "save_images": False}, self.cfg)
        self.cfg.close()

    def tearDown(self):
        from aidrin.telemetry import mlflow_sink

        mlflow_sink.reset()
        for var in ("AIDRIN_MLFLOW_ENABLED", "MLFLOW_TRACKING_URI",
                    "AIDRIN_MLFLOW_EXPERIMENT", "MLFLOW_ALLOW_FILE_STORE"):
            os.environ.pop(var, None)
        for path in (self.csv, self.report.name, self.cfg.name):
            _clean(path)

    def test_report_flag_is_accepted_when_tracking_is_off(self):
        """It must not fail just because nothing is recording."""
        _, _, code = _run_cli("batch", self.cfg.name, "--report", self.report.name)
        self.assertEqual(code, 0)

    def test_a_missing_report_file_does_not_fail_the_batch(self):
        _, _, code = _run_cli("batch", self.cfg.name, "--report", "/nonexistent/x.md")
        self.assertEqual(code, 0)

    @unittest.skipUnless(
        __import__("importlib").util.find_spec("mlflow"), "requires the [mlflow] extra"
    )
    def test_report_is_attached_to_the_assessment_run(self):
        import tempfile

        from mlflow.tracking import MlflowClient

        from aidrin.telemetry import mlflow_sink

        store = tempfile.mkdtemp()
        os.environ["MLFLOW_ALLOW_FILE_STORE"] = "true"
        os.environ["MLFLOW_TRACKING_URI"] = f"file://{store}"
        os.environ["AIDRIN_MLFLOW_ENABLED"] = "1"
        os.environ["AIDRIN_MLFLOW_EXPERIMENT"] = "cli-report"
        mlflow_sink.reset()

        _, _, code = _run_cli("batch", self.cfg.name, "--report", self.report.name)
        self.assertEqual(code, 0)

        client = MlflowClient(tracking_uri=f"file://{store}")
        exp = client.get_experiment_by_name("cli-report")
        self.assertIsNotNone(exp, "no experiment created")
        parent = [
            r for r in client.search_runs([exp.experiment_id])
            if r.data.tags.get("aidrin.run_type") == "assessment"
        ][0]
        names = [a.path for a in client.list_artifacts(parent.info.run_id)]
        self.assertIn(os.path.basename(self.report.name), names)


# ===========================================================================
# -o/--output: write the report to a file, same semantics as `agentic run -o`
# ===========================================================================


class TestOutputFlag(unittest.TestCase):
    """`-o/--output` makes the report path an argument of the command, not a
    shell redirect invisible to any tool that records the command."""

    def setUp(self):
        self.csv = _write_csv(_sample_df())
        self.tmpdir = tempfile.mkdtemp()
        self.out_path = os.path.join(self.tmpdir, "reports", "out.json")

    def tearDown(self):
        import shutil
        _clean(self.csv)
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_run_writes_report_and_still_prints_to_stdout(self):
        stdout, stderr, code = _run_cli(
            "run", "completeness", self.csv, "-o", self.out_path
        )
        self.assertEqual(code, 0, msg=stderr)
        self.assertTrue(os.path.isfile(self.out_path))
        on_disk = json.loads(open(self.out_path).read())
        self.assertIn("Overall Completeness", on_disk)
        printed = json.loads(stdout)
        self.assertEqual(printed, on_disk)

    def test_data_quality_writes_full_report_regardless_of_summary_mode(self):
        stdout, stderr, code = _run_cli(
            "data-quality", self.csv, "-o", self.out_path
        )
        self.assertEqual(code, 0, msg=stderr)
        on_disk = json.loads(open(self.out_path).read())
        for key in ("completeness", "duplicity", "outliers"):
            self.assertIn(key, on_disk)
        # Default stdout mode is the human summary, not JSON.
        self.assertIn("Completeness", stdout)

    def test_summarize_writes_json_even_in_human_readable_mode(self):
        stdout, stderr, code = _run_cli(
            "summarize", self.csv, "--summary", "-o", self.out_path
        )
        self.assertEqual(code, 0, msg=stderr)
        on_disk = json.loads(open(self.out_path).read())
        self.assertIn("shape", on_disk)
        # stdout kept the human table, not JSON.
        with self.assertRaises(json.JSONDecodeError):
            json.loads(stdout)

    def test_batch_writes_report(self):
        cfg = tempfile.NamedTemporaryFile(suffix=".json", delete=False, mode="w")
        json.dump(
            {"file_path": self.csv, "metrics": ["completeness"], "save_images": False},
            cfg,
        )
        cfg.close()
        try:
            stdout, stderr, code = _run_cli(
                "batch", cfg.name, "-o", self.out_path
            )
            self.assertEqual(code, 0, msg=stderr)
            on_disk = json.loads(open(self.out_path).read())
            self.assertIn("completeness", on_disk)
        finally:
            _clean(cfg.name)

    def test_output_path_reported_on_stderr(self):
        _, stderr, code = _run_cli(
            "run", "completeness", self.csv, "-o", self.out_path
        )
        self.assertEqual(code, 0, msg=stderr)
        # Compare resolved paths, not raw strings: on Windows CI runners
        # Path.resolve() can expand an 8.3 short name (e.g. RUNNER~1) in
        # self.out_path to its real long form, so a literal substring match
        # against the unresolved path is not reliable there.
        self.assertIn(os.path.realpath(self.out_path), stderr)


# ===========================================================================
# inventory command
# ===========================================================================


class TestInventoryCommand(unittest.TestCase):
    """`aidrin inventory <file>` classifies HDF5/Zarr layout without reading it."""

    def setUp(self):
        import h5py
        import numpy as np

        self.tmpdir = tempfile.mkdtemp()
        self.h5_path = os.path.join(self.tmpdir, "ragged.h5")
        with h5py.File(self.h5_path, "w") as f:
            f.create_dataset("a", data=np.arange(10, dtype=np.int32))
            f.create_dataset("b", data=np.arange(7, dtype=np.int32))
        self.csv = _write_csv(_sample_df())

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmpdir, ignore_errors=True)
        _clean(self.csv)

    def test_reports_multi_dataset_layout(self):
        stdout, stderr, code = _run_cli("inventory", self.h5_path)
        self.assertEqual(code, 0, msg=stderr)
        payload = json.loads(stdout)
        self.assertEqual(payload["type"], "multi_dataset")
        paths = {ds["path"] for ds in payload["datasets"]}
        self.assertEqual(paths, {"a", "b"})

    def test_non_structured_format_is_rejected(self):
        _, stderr, code = _run_cli("inventory", self.csv)
        self.assertNotEqual(code, 0)
        self.assertIn("csv", stderr.lower())

    def test_data_quality_refuses_multi_dataset_without_selection(self):
        _, stderr, code = _run_cli("data-quality", self.h5_path)
        self.assertNotEqual(code, 0)
        self.assertIn("multi_dataset", stderr)
        self.assertIn("aidrin inventory", stderr)

    def test_data_quality_succeeds_with_selected_keys(self):
        _, stderr, code = _run_cli(
            "data-quality", self.h5_path, "--selected-keys", "a", "--detail"
        )
        self.assertEqual(code, 0, msg=stderr)


# ===========================================================================
# fair command
# ===========================================================================

_REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_DCAT_SAMPLE = os.path.join(_REPO, "examples", "sample_data", "dcat", "BUTTER-E.json")
_DATACITE_SAMPLE = os.path.join(_REPO, "tests", "fixtures", "fair_metadata", "datacite_rest_default.json")


class TestQuietReadinessPdfLoggers(unittest.TestCase):
    def test_raises_noisy_loggers_to_error_then_restores(self):
        import logging

        from aidrin.headless.cli import (
            _READINESS_PDF_QUIET_LOGGERS,
            _quiet_readiness_pdf_loggers,
        )

        logger = logging.getLogger(_READINESS_PDF_QUIET_LOGGERS[0])
        previous = logger.level
        logger.setLevel(logging.INFO)
        with _quiet_readiness_pdf_loggers(verbose=False):
            self.assertEqual(logger.level, logging.ERROR)
        self.assertEqual(logger.level, logging.INFO)
        logger.setLevel(previous)

    def test_verbose_leaves_levels_unchanged(self):
        import logging

        from aidrin.headless.cli import (
            _READINESS_PDF_QUIET_LOGGERS,
            _quiet_readiness_pdf_loggers,
        )

        logger = logging.getLogger(_READINESS_PDF_QUIET_LOGGERS[0])
        previous = logger.level
        logger.setLevel(logging.DEBUG)
        with _quiet_readiness_pdf_loggers(verbose=True):
            self.assertEqual(logger.level, logging.DEBUG)
        logger.setLevel(previous)


class TestReadinessReportCommand(unittest.TestCase):
    """`aidrin readiness-report` JSON (+ optional mocked PDF) for a dataset."""

    def setUp(self):
        self.csv = _write_csv(_sample_df(40))
        self.tmpdir = tempfile.mkdtemp()

    def tearDown(self):
        _clean(self.csv)
        import shutil

        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_json_stdout_without_output_file(self):
        stdout, stderr, code = _run_cli("readiness-report", self.csv)
        self.assertEqual(code, 0, msg=stderr)
        payload = json.loads(stdout)
        self.assertTrue(payload["success"])
        for key in (
            "dataset_overview",
            "data_quality",
            "impact_on_ai",
            "fairness_bias",
            "data_governance",
        ):
            self.assertIn(key, payload)
        self.assertNotIn("fair_compliance", payload)

    def test_output_file_skips_stdout(self):
        out = os.path.join(self.tmpdir, "report.json")
        stdout, stderr, code = _run_cli("readiness-report", self.csv, "-o", out)
        self.assertEqual(code, 0, msg=stderr)
        self.assertEqual(stdout, "")
        with open(out, encoding="utf-8") as f:
            payload = json.load(f)
        self.assertTrue(payload["success"])
        self.assertIn("data_quality", payload)
        self.assertIn("Results written to:", stderr)

    def test_pdf_out_alone_skips_stdout(self):
        out_pdf = os.path.join(self.tmpdir, "report.pdf")
        with patch(
            "aidrin.headless.cli._local_api.run_readiness_report_pdf",
            return_value=b"%PDF-1.4 cli-mock",
        ):
            stdout, stderr, code = _run_cli(
                "readiness-report", self.csv, "--pdf-out", out_pdf
            )
        self.assertEqual(code, 0, msg=stderr)
        self.assertEqual(stdout, "")
        with open(out_pdf, "rb") as f:
            self.assertEqual(f.read(), b"%PDF-1.4 cli-mock")
        self.assertIn("PDF written to:", stderr)

    def test_fair_metadata_attached(self):
        stdout, stderr, code = _run_cli(
            "readiness-report",
            self.csv,
            "--fair-metadata",
            _DCAT_SAMPLE,
            "--fair-standard",
            "dcat-us-1.1",
        )
        self.assertEqual(code, 0, msg=stderr)
        payload = json.loads(stdout)
        self.assertEqual(
            payload["fair_compliance"]["FAIR Compliance Checks"]["Total Checks"],
            "20/26",
        )
        self.assertNotIn("Pie chart", payload["fair_compliance"])

    def test_pdf_mode_requires_pdf_out(self):
        _stdout, stderr, code = _run_cli(
            "readiness-report", self.csv, "--pdf-mode", "full"
        )
        self.assertEqual(code, 2)
        self.assertIn("--pdf-mode requires --pdf-out", stderr)

    def test_pdf_out_writes_bytes_without_recomputing_when_mocked(self):
        out_json = os.path.join(self.tmpdir, "report.json")
        out_pdf = os.path.join(self.tmpdir, "report.pdf")
        with patch(
            "aidrin.headless.cli._local_api.run_readiness_report_pdf",
            return_value=b"%PDF-1.4 cli-mock",
        ) as mock_pdf:
            stdout, stderr, code = _run_cli(
                "readiness-report",
                self.csv,
                "-o",
                out_json,
                "--pdf-out",
                out_pdf,
                "--pdf-mode",
                "scorecard",
            )
        self.assertEqual(code, 0, msg=stderr)
        self.assertEqual(stdout, "")
        with open(out_json, encoding="utf-8") as f:
            self.assertTrue(json.load(f)["success"])
        with open(out_pdf, "rb") as f:
            self.assertEqual(f.read(), b"%PDF-1.4 cli-mock")
        self.assertIn("PDF written to:", stderr)
        mock_pdf.assert_called_once()
        self.assertEqual(mock_pdf.call_args.kwargs["mode"], "scorecard")
        self.assertIn("sections", mock_pdf.call_args.kwargs)

    def test_selected_keys_on_hdf5(self):
        h5 = os.path.join(_REPO, "examples", "sample_data", "h5", "unit_audit_demo.h5")
        stdout, stderr, code = _run_cli(
            "readiness-report",
            h5,
            "--selected-keys",
            "environment/temperature,environment/pressure",
        )
        self.assertEqual(code, 0, msg=stderr)
        payload = json.loads(stdout)
        overview = payload["dataset_overview"]
        self.assertNotIn("error", overview)
        self.assertEqual(overview["file_metadata"]["columns"], 2)


class TestFairCommand(unittest.TestCase):
    """`aidrin fair <metadata.json> --standard ...` scores metadata, no dataset needed."""

    def test_prints_json_without_the_chart(self):
        stdout, stderr, code = _run_cli("fair", _DCAT_SAMPLE, "--standard", "dcat-us-1.1")
        self.assertEqual(code, 0, msg=stderr)
        payload = json.loads(stdout)
        self.assertEqual(payload["FAIR Compliance Checks"]["Total Checks"], "20/26")
        self.assertNotIn("Pie chart", payload)

    def test_summary_lists_scores_and_missing_checks(self):
        stdout, stderr, code = _run_cli("fair", _DATACITE_SAMPLE, "--standard", "datacite", "--summary")
        self.assertEqual(code, 0, msg=stderr)
        self.assertIn("14/22 FAIR checks passed", stdout)
        self.assertIn("missing: access rights (rightsList)", stdout)
        self.assertIn("Conformance:", stdout)

    def test_writes_output_file(self):
        out = os.path.join(tempfile.mkdtemp(), "fair.json")
        _, stderr, code = _run_cli("fair", _DCAT_SAMPLE, "--standard", "dcat-us-1.1", "-o", out)
        self.assertEqual(code, 0, msg=stderr)
        with open(out, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["FAIR Compliance Checks"]["Total Checks"], "20/26")

    def test_standard_is_detected_by_default_and_checked(self):
        stdout, stderr, code = _run_cli("fair", _DCAT_SAMPLE)
        self.assertEqual(code, 0, msg=stderr)
        self.assertEqual(json.loads(stdout)["Standard"]["Detected automatically"], "yes")
        _, stderr, code = _run_cli("fair", _DCAT_SAMPLE, "--standard", "iso19115")
        self.assertEqual(code, 2)
        self.assertIn("invalid choice", stderr)

    def test_dcat_us_3_is_detected(self):
        path = os.path.join(_REPO, "tests", "fixtures", "fair_metadata", "dcat_us_3.0_gsa_schema_example.json")
        stdout, stderr, code = _run_cli("fair", path, "--summary")
        self.assertEqual(code, 0, msg=stderr)
        self.assertIn("(DCAT-US 3.0): 16/24 FAIR checks passed", stdout)

    def test_rocrate_is_detected(self):
        path = os.path.join(_REPO, "tests", "fixtures", "fair_metadata", "rocrate_1.2_rainfall_example.json")
        stdout, stderr, code = _run_cli("fair", path, "--summary")
        self.assertEqual(code, 0, msg=stderr)
        self.assertIn("(RO-Crate 1.2): 7/14 FAIR checks passed", stdout)
        self.assertIn("Required (MUST) present: 4/4", stdout)

    def test_croissant_summary_lists_declared_rai_without_a_ratio(self):
        path = os.path.join(_REPO, "tests", "fixtures", "fair_metadata", "croissant_1.0_mlcommons_dices_rai.json")
        stdout, stderr, code = _run_cli("fair", path, "--summary")
        self.assertEqual(code, 0, msg=stderr)
        self.assertIn("(Croissant 1.0): 12/20 FAIR checks passed", stdout)
        self.assertIn("RAI documentation (reported, not scored):", stdout)
        self.assertIn("declared: dataCollection,", stdout)
        self.assertNotIn(" of 20", stdout)

    def test_missing_file_is_an_error(self):
        _, stderr, code = _run_cli("fair", "/no/such/metadata.json", "--standard", "datacite")
        self.assertEqual(code, 1)
        self.assertIn("File not found", stderr)


# ===========================================================================
# skill install command
# ===========================================================================


class TestSkillInstallCommand(unittest.TestCase):

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_copies_bundled_skill(self):
        out, _, code = _run_cli("skill", "install", "--dir", self.tmpdir)
        self.assertEqual(code, 0)
        target = os.path.join(self.tmpdir, "aidrin")
        self.assertIn(target, out)
        self.assertTrue(os.path.isfile(os.path.join(target, "SKILL.md")))
        self.assertTrue(os.path.isfile(os.path.join(target, "reference", "metrics.md")))

    def test_rerun_overwrites_in_place(self):
        _run_cli("skill", "install", "--dir", self.tmpdir)
        skill_md = os.path.join(self.tmpdir, "aidrin", "SKILL.md")
        with open(skill_md, "w") as fh:
            fh.write("stale")
        _, _, code = _run_cli("skill", "install", "--dir", self.tmpdir)
        self.assertEqual(code, 0)
        with open(skill_md) as fh:
            self.assertTrue(fh.read().startswith("---"))

    def test_default_installs_into_existing_skill_dirs(self):
        os.makedirs(os.path.join(self.tmpdir, ".claude", "skills"))
        os.makedirs(os.path.join(self.tmpdir, ".agents", "skills"))
        cwd = os.getcwd()
        os.chdir(self.tmpdir)
        try:
            _, _, code = _run_cli("skill", "install")
        finally:
            os.chdir(cwd)
        self.assertEqual(code, 0)
        for d in (".claude", ".agents"):
            self.assertTrue(os.path.isfile(os.path.join(self.tmpdir, d, "skills", "aidrin", "SKILL.md")))

    def test_default_errors_when_no_skill_dir(self):
        cwd = os.getcwd()
        os.chdir(self.tmpdir)
        try:
            _, err, code = _run_cli("skill", "install")
        finally:
            os.chdir(cwd)
        self.assertEqual(code, 2)
        self.assertIn("--dir", err)
        self.assertFalse(os.path.exists(os.path.join(self.tmpdir, ".claude")))

    def test_refuses_symlink_target(self):
        real = os.path.join(self.tmpdir, "real")
        os.makedirs(real)
        os.symlink(real, os.path.join(self.tmpdir, "aidrin"))
        _, err, code = _run_cli("skill", "install", "--dir", self.tmpdir)
        self.assertEqual(code, 2)
        self.assertIn("symlink", err)
