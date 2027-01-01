"""Guards public metric functions against missing NumPy-style docstrings."""

import ast
import os
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
METRICS_DIR = os.path.join(REPO_ROOT, "aidrin", "structured_data_metrics")

# Public functions across the modules covered by #74 (both newly documented
# and previously documented) that expose user/task-facing metric APIs.
DOCUMENTED_METRIC_FUNCTIONS = {
    "add_noise.py": ("add_laplace_noise", "return_noisy_stats"),
    "class_imbalance.py": ("class_distribution_plot", "calc_imbalance_degree"),
    "compare_representation_rate.py": ("compare_rep_rates",),
    "completeness.py": ("completeness",),
    "correlation_score.py": ("calc_correlations",),
    "custom_outliers.py": ("calculate_custom_outliers", "custom_outliers"),
    "duplicity.py": ("duplicity",),
    "file_reference_validation.py": (
        "calculate_file_reference_validation",
        "file_reference_validation",
    ),
    "outliers.py": ("outliers",),
    "real_repreentation_rate.py": ("calculate_real_representation_rates",),
    "representation_rate.py": ("calculate_representation_rate",),
    "statistical_rate.py": ("calculate_statistical_rates",),
    "summary_statistics.py": ("summary_histograms",),
}


class TestMetricDocstrings(unittest.TestCase):
    """Verify public metric entry points keep NumPy-style Parameters/Returns sections."""

    def test_metric_functions_have_numpy_docstrings(self):
        for filename, func_names in DOCUMENTED_METRIC_FUNCTIONS.items():
            path = os.path.join(METRICS_DIR, filename)
            with open(path, encoding="utf-8") as handle:
                tree = ast.parse(handle.read(), filename=path)

            defs = {
                node.name: node
                for node in tree.body
                if isinstance(node, ast.FunctionDef)
            }
            for func_name in func_names:
                with self.subTest(module=filename, function=func_name):
                    self.assertIn(func_name, defs)
                    doc = ast.get_docstring(defs[func_name]) or ""
                    self.assertTrue(doc.strip(), f"{filename}::{func_name} is missing a docstring")
                    self.assertIn(
                        "Parameters\n",
                        doc,
                        f"{filename}::{func_name} docstring is missing a Parameters section",
                    )
                    self.assertIn(
                        "Returns\n",
                        doc,
                        f"{filename}::{func_name} docstring is missing a Returns section",
                    )
