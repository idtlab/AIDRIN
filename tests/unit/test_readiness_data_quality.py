"""Unit tests for readiness-report data-quality note helpers."""

import os
import tempfile
import unittest

import numpy as np
import pandas as pd
from celery import Celery

_celery_app = Celery("tests")
_celery_app.conf.update(task_always_eager=True, task_eager_propagates=True)
_celery_app.set_default()

from aidrin.report.data_quality import (  # noqa: E402
    build_data_quality_section,
    outliers_skip_note,
)
from aidrin.report.pdf.pdf import _prepare_data_quality  # noqa: E402


def _write_csv(df: pd.DataFrame) -> tuple:
    tmp = tempfile.NamedTemporaryFile(suffix=".csv", delete=False, mode="w")
    df.to_csv(tmp.name, index=False)
    tmp.close()
    return (tmp.name, os.path.basename(tmp.name), ".csv")


class TestOutliersSkipNote(unittest.TestCase):
    def test_none_when_empty(self):
        self.assertIsNone(outliers_skip_note(None))
        self.assertIsNone(outliers_skip_note([]))

    def test_singular_and_plural(self):
        self.assertEqual(
            outliers_skip_note(["empty"]),
            "Skipped 1 empty numerical column with no values (empty); it has no outlier score.",
        )
        self.assertEqual(
            outliers_skip_note(["e1", "e2"]),
            "Skipped 2 empty numerical columns with no values (e1, e2); they have no outlier score.",
        )

    def test_truncates_long_name_lists(self):
        names = [f"c{i}" for i in range(7)]
        note = outliers_skip_note(names)
        self.assertIn("Skipped 7 empty numerical columns", note)
        self.assertIn("c0, c1, c2, c3, c4, +2 more", note)
        self.assertNotIn("c5", note)


class TestBuildDataQualitySectionNote(unittest.TestCase):
    def test_section_carries_skip_note_for_empty_numeric_column(self):
        values = list(range(1, 21)) + [1000]
        df = pd.DataFrame({"a": values, "empty": [np.nan] * len(values)})
        fi = _write_csv(df)
        try:
            section = build_data_quality_section(fi, include_visualizations=False)
        finally:
            os.unlink(fi[0])

        outliers = section["details"]["outliers"]
        self.assertEqual(outliers["columns_without_values"], ["empty"])
        self.assertIn("empty", outliers["note"])
        self.assertIn("no outlier score", outliers["note"])
        self.assertNotIn("empty", outliers["scores"])
        self.assertIsNotNone(outliers["overall"])
        self.assertFalse(np.isnan(outliers["overall"]))

        prepared = _prepare_data_quality(section)
        self.assertEqual(prepared["note"], outliers["note"])


if __name__ == "__main__":
    unittest.main()
