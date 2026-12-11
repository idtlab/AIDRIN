"""Unit tests for readiness-report paged feature-bar charts."""

import base64
import unittest

from aidrin.report.charts import (
    FEATURE_BAR_INCHES_PER_FEATURE,
    FEATURE_BAR_MIN_HEIGHT_IN,
    FEATURE_BAR_PAGE_SIZE,
    feature_bar_figure_height,
    render_paged_feature_bars,
)

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def _scores(n: int, *, include_nonfinite: int = 0) -> dict[str, float]:
    scores = {f"f{i}": (i % 10) / 10.0 for i in range(n)}
    for i in range(include_nonfinite):
        scores[f"bad{i}"] = float("nan")
    return scores


class TestFeatureBarFigureHeight(unittest.TestCase):
    def test_matches_metric_chart_rule(self):
        self.assertEqual(feature_bar_figure_height(0), 0.0)
        self.assertEqual(feature_bar_figure_height(1), FEATURE_BAR_MIN_HEIGHT_IN)
        self.assertEqual(feature_bar_figure_height(10), FEATURE_BAR_MIN_HEIGHT_IN)
        self.assertAlmostEqual(
            feature_bar_figure_height(30),
            30 * FEATURE_BAR_INCHES_PER_FEATURE,
        )


class TestRenderPagedFeatureBars(unittest.TestCase):
    def test_page_counts_for_0_1_30_31_61_features(self):
        cases = {
            0: 0,
            1: 1,
            FEATURE_BAR_PAGE_SIZE: 1,
            FEATURE_BAR_PAGE_SIZE + 1: 2,
            2 * FEATURE_BAR_PAGE_SIZE + 1: 3,
        }
        for n_features, expected_pages in cases.items():
            with self.subTest(n_features=n_features):
                images, skipped = render_paged_feature_bars(
                    _scores(n_features),
                    color="#4485F4",
                    xlabel="Completeness Score",
                    unit_interval=True,
                )
                self.assertEqual(len(images), expected_pages)
                self.assertEqual(skipped, 0)
                for image in images:
                    self.assertTrue(base64.b64decode(image).startswith(PNG_MAGIC))

    def test_skips_nonfinite_scores_and_returns_count(self):
        scores = dict(_scores(5, include_nonfinite=2))
        scores["inf"] = float("inf")
        scores["text"] = "nope"
        images, skipped = render_paged_feature_bars(
            scores,
            color="#D86470",
            xlabel="Proportion of Outliers",
            unit_interval=False,
        )
        self.assertEqual(len(images), 1)
        self.assertEqual(skipped, 4)

    def test_all_nonfinite_yields_no_pages(self):
        images, skipped = render_paged_feature_bars(
            {"a": float("nan"), "b": float("inf")},
            color="#4485F4",
            xlabel="Completeness Score",
            unit_interval=True,
        )
        self.assertEqual(images, [])
        self.assertEqual(skipped, 2)

    def test_short_last_page_does_not_thin_bars(self):
        """Last page of a 31-feature run keeps at least full-page inches/feature."""
        full_page_n = FEATURE_BAR_PAGE_SIZE
        last_page_n = 1
        full_inches_per_feature = feature_bar_figure_height(full_page_n) / full_page_n
        last_inches_per_feature = feature_bar_figure_height(last_page_n) / last_page_n
        self.assertAlmostEqual(full_inches_per_feature, FEATURE_BAR_INCHES_PER_FEATURE)
        self.assertGreaterEqual(last_inches_per_feature, full_inches_per_feature)

        images, skipped = render_paged_feature_bars(
            _scores(full_page_n + last_page_n),
            color="#4485F4",
            xlabel="Completeness Score",
            unit_interval=True,
        )
        self.assertEqual(len(images), 2)
        self.assertEqual(skipped, 0)


if __name__ == "__main__":
    unittest.main()
