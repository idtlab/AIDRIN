"""Unit tests for the representation rate high-cardinality guard (#360).

Columns above FAIRNESS_SENSITIVE_MAX_UNIQUE distinct values must be refused
with the standard {"Error": ...} shape instead of computing k(k-1)/2 pair
ratios, and normal categorical columns must keep their exact output.
"""

import os
import tempfile
import unittest

import pandas as pd

from aidrin.structured_data_metrics.representation_rate import (
    calculate_representation_rate,
    create_representation_rate_vis,
)


def _write_csv(df: pd.DataFrame) -> tuple:
    tmp = tempfile.NamedTemporaryFile(suffix=".csv", delete=False, mode="w")
    df.to_csv(tmp.name, index=False)
    tmp.close()
    return (tmp.name, os.path.basename(tmp.name), ".csv")


def _clean(path):
    try:
        os.unlink(path)
    except OSError:
        pass


class TestRepresentationRateHighCardinalityGuard(unittest.TestCase):

    def test_over_limit_column_returns_error(self):
        df = pd.DataFrame({
            "ID": range(3000),
            "sex": ["M"] * 1500 + ["F"] * 1500,
        })
        fi = _write_csv(df)
        try:
            result = calculate_representation_rate.apply(
                args=(["ID"], fi)
            ).get()
        finally:
            _clean(fi[0])

        self.assertIsInstance(result, dict)
        self.assertIn("Error", result)
        self.assertIn("3000", result["Error"])
        self.assertIn("30", result["Error"])
        self.assertEqual(len(result), 1)

    def test_vis_over_limit_column_returns_error(self):
        df = pd.DataFrame({
            "ID": range(3000),
            "sex": ["M"] * 1500 + ["F"] * 1500,
        })
        fi = _write_csv(df)
        try:
            result = create_representation_rate_vis.apply(
                args=(["ID"], fi)
            ).get()
        finally:
            _clean(fi[0])

        self.assertIsInstance(result, dict)
        self.assertIn("Error", result)

    def test_categorical_column_output_unchanged(self):
        df = pd.DataFrame({"sex": ["M"] * 75 + ["F"] * 25})
        fi = _write_csv(df)
        try:
            result = calculate_representation_rate.apply(
                args=(["sex"], fi)
            ).get()
        finally:
            _clean(fi[0])

        self.assertNotIn("Error", result)
        self.assertEqual(
            result,
            {"Column: 'sex', Probability ratio for 'M' to 'F'": 3.0},
        )

    def test_shared_categories_are_counted_per_column(self):
        """Reversing the column order must preserve both probability ratios."""
        df = pd.DataFrame({
            "gender": [0, 0, 0, 1],
            "employment": [0, 1, 1, 1],
        })
        expected = {
            "Column: 'gender', Probability ratio for '0' to '1'": 3.0,
            "Column: 'employment', Probability ratio for '1' to '0'": 3.0,
        }
        fi = _write_csv(df)
        self.addCleanup(_clean, fi[0])
        for columns in (["gender", "employment"], ["employment", "gender"]):
            with self.subTest(columns=columns):
                result = calculate_representation_rate.apply(args=(columns, fi)).get()
                self.assertEqual(result, expected)

    def test_boundary_at_max_unique(self):
        # Exactly at the cap: still computed (30 -> 435 unordered pairs)
        df = pd.DataFrame({"cat": [f"cat{i}" for i in range(30)] * 10})
        fi = _write_csv(df)
        try:
            result = calculate_representation_rate.apply(
                args=(["cat"], fi)
            ).get()
        finally:
            _clean(fi[0])

        self.assertNotIn("Error", result)
        self.assertEqual(len(result), 30 * 29 // 2)

    def test_one_over_the_cap_returns_error(self):
        df = pd.DataFrame({"cat": [f"cat{i}" for i in range(31)] * 10})
        fi = _write_csv(df)
        try:
            result = calculate_representation_rate.apply(
                args=(["cat"], fi)
            ).get()
        finally:
            _clean(fi[0])

        self.assertIn("Error", result)


if __name__ == "__main__":
    unittest.main()
