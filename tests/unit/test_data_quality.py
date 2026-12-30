"""Unit tests for data quality metrics: completeness, duplicity, outliers.

These tests run without Flask, Celery, or Redis.  Celery tasks are invoked via
.apply() after configuring a minimal always-eager Celery app so the task
decorator is satisfied without a running broker.
"""

import os
import sys
import tempfile
import types
import unittest

import numpy as np
import pandas as pd

# ---------------------------------------------------------------------------
# Stubs — must be installed before any aidrin import
# ---------------------------------------------------------------------------

if "pkg_resources" not in sys.modules:
    _pkg = types.ModuleType("pkg_resources")

    class _FakeDist:
        version = "0.0.0"

    _pkg.get_distribution = lambda _name: _FakeDist()
    sys.modules["pkg_resources"] = _pkg


# ---------------------------------------------------------------------------
# Minimal always-eager Celery app so shared_task decorators resolve cleanly
# ---------------------------------------------------------------------------

from celery import Celery  # noqa: E402

_celery_app = Celery("tests")
_celery_app.conf.update(task_always_eager=True, task_eager_propagates=True)
_celery_app.set_default()

# ---------------------------------------------------------------------------
# Imports under test
# ---------------------------------------------------------------------------

from aidrin.structured_data_metrics.completeness import completeness  # noqa: E402
from aidrin.structured_data_metrics.duplicity import duplicity  # noqa: E402
from aidrin.structured_data_metrics.outliers import outliers  # noqa: E402


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _write_csv(df: pd.DataFrame) -> tuple:
    """Write *df* to a temp CSV and return a file_info tuple."""
    tmp = tempfile.NamedTemporaryFile(suffix=".csv", delete=False, mode="w")
    df.to_csv(tmp.name, index=False)
    tmp.close()
    return (tmp.name, os.path.basename(tmp.name), ".csv")


def _clean(path):
    try:
        os.unlink(path)
    except OSError:
        pass


# ===========================================================================
# completeness
# ===========================================================================


class TestCompleteness(unittest.TestCase):

    def setUp(self):
        self.df_full = pd.DataFrame({
            "age": [25, 30, 35, 40],
            "income": [50000, 60000, 70000, 80000],
        })
        self.df_missing = pd.DataFrame({
            "age": [25, None, 35, None],
            "income": [50000, 60000, None, 80000],
        })

    def test_perfect_completeness(self):
        fi = _write_csv(self.df_full)
        try:
            result = completeness.apply(args=(fi,)).get()
        finally:
            _clean(fi[0])

        self.assertIn("Completeness scores", result)
        self.assertIn("Overall Completeness", result)
        scores = result["Completeness scores"]
        for col in ["age", "income"]:
            self.assertAlmostEqual(scores[col], 1.0)
        self.assertAlmostEqual(result["Overall Completeness"], 1.0)

    def test_partial_completeness(self):
        fi = _write_csv(self.df_missing)
        try:
            result = completeness.apply(args=(fi,)).get()
        finally:
            _clean(fi[0])

        scores = result["Completeness scores"]
        # 2 out of 4 missing in 'age' → 0.5
        self.assertAlmostEqual(scores["age"], 0.5)
        # 1 out of 4 missing in 'income' → 0.75
        self.assertAlmostEqual(scores["income"], 0.75)
        # overall = mean of per-column scores = mean(0.5, 0.75) = 0.625
        self.assertAlmostEqual(result["Overall Completeness"], 0.625)

    def test_visualization_is_base64(self):
        fi = _write_csv(self.df_full)
        try:
            result = completeness.apply(args=(fi,)).get()
        finally:
            _clean(fi[0])

        import base64
        vis = result.get("Completeness Visualization", "")
        self.assertTrue(len(vis) > 0)
        # Should be valid base64
        base64.b64decode(vis)

    def test_all_missing_column(self):
        df = pd.DataFrame({"a": [None, None, None], "b": [1, 2, 3]})
        fi = _write_csv(df)
        try:
            result = completeness.apply(args=(fi,)).get()
        finally:
            _clean(fi[0])

        scores = result["Completeness scores"]
        self.assertAlmostEqual(scores["a"], 0.0)
        self.assertAlmostEqual(scores["b"], 1.0)


# ===========================================================================
# duplicity
# ===========================================================================


class TestDuplicity(unittest.TestCase):

    def test_no_duplicates(self):
        df = pd.DataFrame({"x": [1, 2, 3, 4], "y": ["a", "b", "c", "d"]})
        fi = _write_csv(df)
        try:
            result = duplicity.apply(args=(fi,)).get()
        finally:
            _clean(fi[0])

        self.assertIn("Duplicity scores", result)
        score = result["Duplicity scores"]["Overall duplicity of the dataset"]
        self.assertAlmostEqual(score, 0.0)

    def test_all_duplicates(self):
        df = pd.DataFrame({"x": [1, 1, 1, 1], "y": ["a", "a", "a", "a"]})
        fi = _write_csv(df)
        try:
            result = duplicity.apply(args=(fi,)).get()
        finally:
            _clean(fi[0])

        score = result["Duplicity scores"]["Overall duplicity of the dataset"]
        # 3 out of 4 rows are duplicates
        self.assertAlmostEqual(score, 0.75)

    def test_partial_duplicates(self):
        df = pd.DataFrame({"x": [1, 2, 1, 3], "y": ["a", "b", "a", "c"]})
        fi = _write_csv(df)
        try:
            result = duplicity.apply(args=(fi,)).get()
        finally:
            _clean(fi[0])

        score = result["Duplicity scores"]["Overall duplicity of the dataset"]
        # 1 duplicate row out of 4
        self.assertAlmostEqual(score, 0.25)

    def test_single_row(self):
        df = pd.DataFrame({"x": [42]})
        fi = _write_csv(df)
        try:
            result = duplicity.apply(args=(fi,)).get()
        finally:
            _clean(fi[0])

        score = result["Duplicity scores"]["Overall duplicity of the dataset"]
        self.assertAlmostEqual(score, 0.0)


# ===========================================================================
# outliers
# ===========================================================================


class TestOutliers(unittest.TestCase):

    def test_no_outliers(self):
        # Tightly clustered data — no IQR outliers
        df = pd.DataFrame({"val": [10, 11, 10, 12, 11, 10, 11, 12] * 5})
        fi = _write_csv(df)
        try:
            result = outliers.apply(args=(fi,)).get()
        finally:
            _clean(fi[0])

        self.assertIn("Outlier scores", result)
        score = result["Outlier scores"]["val"]
        self.assertAlmostEqual(score, 0.0)

    def test_clear_outlier(self):
        # Spread data with one extreme value — IQR > 0 so outlier is detected
        values = list(range(1, 21)) + [1000]
        df = pd.DataFrame({"val": values})
        fi = _write_csv(df)
        try:
            result = outliers.apply(args=(fi,)).get()
        finally:
            _clean(fi[0])

        score = result["Outlier scores"]["val"]
        self.assertGreater(score, 0.0)

    def test_no_numerical_columns(self):
        df = pd.DataFrame({"name": ["Alice", "Bob", "Carol"]})
        fi = _write_csv(df)
        try:
            result = outliers.apply(args=(fi,)).get()
        finally:
            _clean(fi[0])

        self.assertIn("Error", result)

    def test_zero_iqr_column(self):
        # Constant column → IQR = 0 → no outliers
        df = pd.DataFrame({"const": [5, 5, 5, 5, 5, 5]})
        fi = _write_csv(df)
        try:
            result = outliers.apply(args=(fi,)).get()
        finally:
            _clean(fi[0])

        score = result["Outlier scores"]["const"]
        self.assertAlmostEqual(score, 0.0)

    def test_nonconstant_zero_iqr_column(self):
        """Keep the zero score but report that the column varies."""
        fi = _write_csv(pd.DataFrame({"value": [10] * 7 + [10000]}))
        self.addCleanup(_clean, fi[0])
        result = outliers.apply(args=(fi,), kwargs={"include_visualization": False}).get()

        self.assertNotIn("Error", result)
        self.assertEqual(result["Nonconstant columns with zero IQR"], ["value"])
        scores = result["Outlier scores"]
        self.assertAlmostEqual(scores["value"], 0.0)
        self.assertAlmostEqual(scores["Overall outlier score"], 0.0)

    def test_zero_iqr_diagnostic_absent_when_no_columns_qualify(self):
        """Omit the diagnostic for constant and positive-IQR columns."""
        df = pd.DataFrame({
            "constant": [5] * 8,
            "spread": [1, 2, 3, 4, 5, 6, 7, 100],
        })
        fi = _write_csv(df)
        self.addCleanup(_clean, fi[0])
        result = outliers.apply(args=(fi,), kwargs={"include_visualization": False}).get()

        self.assertNotIn("Error", result)
        self.assertNotIn("Nonconstant columns with zero IQR", result)
        scores = result["Outlier scores"]
        self.assertAlmostEqual(scores["constant"], 0.0)
        self.assertAlmostEqual(scores["spread"], 1 / 8)
        self.assertAlmostEqual(scores["Overall outlier score"], 1 / 16)

    def test_zero_iqr_diagnostic_with_mixed_columns(self):
        """Report affected columns and keep empty columns separate."""
        df = pd.DataFrame({
            "extreme": [10000] + [10] * 6 + [np.nan],
            "binary": [0] * 7 + [1],
            "constant": [5] * 8,
            "spread": [1, 2, 3, 4, 5, 6, 7, 100],
            "empty": [np.nan] * 8,
        })
        fi = _write_csv(df)
        self.addCleanup(_clean, fi[0])
        result = outliers.apply(args=(fi,), kwargs={"include_visualization": False}).get()

        self.assertNotIn("Error", result)
        self.assertCountEqual(result["Nonconstant columns with zero IQR"], ["extreme", "binary"])
        self.assertEqual(result["Columns without values"], ["empty"])
        scores = result["Outlier scores"]
        self.assertNotIn("empty", scores)
        for column in ("extreme", "binary", "constant"):
            self.assertAlmostEqual(scores[column], 0.0)
        self.assertAlmostEqual(scores["spread"], 1 / 8)
        self.assertAlmostEqual(scores["Overall outlier score"], 1 / 32)

    def test_multiple_numerical_columns(self):
        df = pd.DataFrame({
            "a": [1, 2, 3, 4, 5, 6, 7, 8, 9, 10],
            "b": [1, 1, 1, 1, 1, 1, 1, 1, 1, 100],
        })
        fi = _write_csv(df)
        try:
            result = outliers.apply(args=(fi,)).get()
        finally:
            _clean(fi[0])

        scores = result["Outlier scores"]
        self.assertIn("a", scores)
        self.assertIn("b", scores)
        self.assertIn("Overall outlier score", scores)

    def test_overall_score_is_mean_of_column_scores(self):
        df = pd.DataFrame({
            "a": list(range(1, 21)) + [1000],
            "b": [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21],
        })
        fi = _write_csv(df)
        try:
            result = outliers.apply(args=(fi,)).get()
        finally:
            _clean(fi[0])

        scores = result["Outlier scores"]
        per_column = [v for k, v in scores.items() if k != "Overall outlier score"]
        self.assertAlmostEqual(scores["Overall outlier score"], sum(per_column) / len(per_column))
        self.assertNotIn("Columns without values", result)

    def test_all_empty_column_does_not_poison_overall_score(self):
        """An all-NaN numeric column has no score; it must not turn the overall into NaN."""
        values = list(range(1, 21)) + [1000]
        df = pd.DataFrame({"a": values, "empty": [np.nan] * len(values)})
        fi = _write_csv(df)
        try:
            result = outliers.apply(args=(fi,)).get()
            with_visual = result.get("Outliers Visualization")
        finally:
            _clean(fi[0])

        scores = result["Outlier scores"]
        self.assertNotIn("empty", scores)
        self.assertEqual(result["Columns without values"], ["empty"])
        self.assertFalse(np.isnan(scores["Overall outlier score"]))
        self.assertAlmostEqual(scores["Overall outlier score"], scores["a"])
        self.assertTrue(with_visual)

    def test_every_numeric_column_empty_returns_clear_error(self):
        df = pd.DataFrame({"e1": [np.nan] * 5, "e2": [np.nan] * 5})
        fi = _write_csv(df)
        try:
            result = outliers.apply(args=(fi,)).get()
        finally:
            _clean(fi[0])

        self.assertIn("Error", result)
        self.assertNotIn("Axis limits", result["Error"])
        self.assertEqual(result["Columns without values"], ["e1", "e2"])
        self.assertNotIn("Outlier scores", result)


if __name__ == "__main__":
    unittest.main()


def test_duplicity_qualifies_a_grid_frame(tmp_path):
    """Zero duplicity reads as "no repeated records", which a grid has no notion of."""
    import numpy as np
    import pytest

    h5py = pytest.importorskip("h5py")
    from aidrin.structured_data_metrics.duplicity import duplicity

    fpath = tmp_path / "grid.h5"
    grid = (2, 3, 4, 5)
    cells = int(np.prod(grid))
    with h5py.File(str(fpath), "w") as f:
        f.create_dataset("t0/a", data=np.arange(cells, dtype="f4").reshape(grid))
        f.create_dataset("t0/b", data=np.arange(cells, dtype="f4").reshape(grid))
        f.create_dataset("dims/x", data=np.arange(5, dtype="f4"))

    result = duplicity.__wrapped__((str(fpath), "grid.h5", ".h5", ["t0/a", "t0/b"]))

    assert result["Duplicity scores"]["Row unit"] == "grid cell"
    assert "not a record" in result["Note"]
