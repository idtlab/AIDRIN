import os
import json
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from aidrin.file_handling.file_parser import read_file
from aidrin.structured_data_metrics.add_noise import return_noisy_stats
from aidrin.structured_data_metrics.class_imbalance import calc_imbalance_degree
from aidrin.structured_data_metrics.completeness import completeness
from aidrin.structured_data_metrics.correlation_score import calc_correlations
from aidrin.structured_data_metrics.custom_outliers import custom_outliers
from aidrin.structured_data_metrics.duplicity import duplicity
from aidrin.structured_data_metrics.kurtosis import kurtosis
from aidrin.structured_data_metrics.max_pairwise_correlation import (
    max_pairwise_correlation,
)
from aidrin.structured_data_metrics.skewness import skewness
from aidrin.structured_data_metrics.feature_coverage_ratio import feature_coverage_ratio
from aidrin.structured_data_metrics.file_reference_validation import file_reference_validation
from aidrin.structured_data_metrics.feature_relevance import (
    data_cleaning,
    pearson_correlation,
    plot_features,
)
from aidrin.structured_data_metrics.null_count_trend import null_count_trend
from aidrin.structured_data_metrics.outliers import outliers
from aidrin.structured_data_metrics.row_level_completeness import row_level_completeness
from aidrin.structured_data_metrics.duplicity_by_features import duplicity_by_features
from aidrin.structured_data_metrics.constant_feature_count import constant_feature_count
from aidrin.structured_data_metrics.temporal_completeness import temporal_completeness
from aidrin.structured_data_metrics.grouped_time_series import grouped_time_series
from aidrin.structured_data_metrics.variable_unit_validation import variable_unit_validation
from aidrin.structured_data_metrics.privacy_measure import (
    compute_entropy_risk,
    compute_k_anonymity,
    compute_l_diversity,
    compute_t_closeness,
    generate_multiple_attribute_MM_risk_scores,
    generate_single_attribute_MM_risk_scores,
)
from aidrin.structured_data_metrics.representation_rate import (
    calculate_representation_rate,
    create_representation_rate_vis,
)
from aidrin.structured_data_metrics.hipaa_compliance import detect_hipaa_identifiers
from aidrin.structured_data_metrics.statistical_rate import calculate_statistical_rates

# Signal metrics to skip chart generation in headless mode
os.environ.setdefault("AIDRIN_HEADLESS", "1")

_EXCEL_TYPES = {".xls", ".xlsx", ".xlsm", ".xlsb"}
_EXCEL_KEY = ".xls, .xlsb, .xlsx, .xlsm"

# Optional HDF5/Zarr path selection for the current headless call (CLI/API/batch).
_selected_keys_ctx: ContextVar[Optional[List[str]]] = ContextVar(
    "aidrin_selected_keys", default=None
)


@contextmanager
def using_selected_keys(selected_keys: Optional[List[str]] = None) -> Iterator[None]:
    """Apply ``selected_keys`` to all ``_build_file_info`` calls in this context."""
    keys = [str(k).strip() for k in (selected_keys or []) if str(k).strip()] or None
    token = _selected_keys_ctx.set(keys)
    try:
        yield
    finally:
        _selected_keys_ctx.reset(token)


class NullTask:
    def update_state(self, *args: Any, **kwargs: Any) -> None:
        return None


def _normalize_file_type(file_type: Optional[str], file_path: str) -> Optional[str]:
    if file_type:
        candidate = file_type.strip().lower()
        if candidate and not candidate.startswith(".") and candidate != _EXCEL_KEY:
            candidate = f".{candidate}"
    else:
        candidate = Path(file_path).suffix.lower()

    if candidate in _EXCEL_TYPES:
        return _EXCEL_KEY
    if candidate == ".hdf5":
        return ".h5"
    return candidate


def _build_file_info(
    file_path: str,
    file_type: Optional[str],
    file_name: Optional[str],
    selected_keys: Optional[List[str]] = None,
) -> tuple:
    normalized_type = _normalize_file_type(file_type, file_path)
    final_name = file_name or os.path.basename(file_path)
    keys = selected_keys if selected_keys is not None else _selected_keys_ctx.get()
    if keys:
        return (file_path, final_name, normalized_type, list(keys))
    return (file_path, final_name, normalized_type)


def _call_task(task: Any, *args: Any) -> Any:
    unwrapped = getattr(task, "__wrapped__", None)
    if unwrapped is None:
        return task(*args)
    # __wrapped__ is a bound method (self is already bound by Celery's Task
    # descriptor), so the plain call is correct. Tasks with a trailing
    # default arg (e.g. ``top_n=20``) would otherwise silently accept the
    # extra NullTask() as a real positional argument instead of raising
    # TypeError, corrupting the argument binding without any error.
    try:
        return unwrapped(*args)
    except TypeError:
        return unwrapped(NullTask(), *args)


def run_completeness(
    file_path: str, file_type: Optional[str], file_name: Optional[str], *, include_visualization: bool = True,
) -> Dict[str, Any]:
    file_info = _build_file_info(file_path, file_type, file_name)
    return _call_task(completeness, file_info, include_visualization)


def run_duplicity(file_path: str, file_type: Optional[str], file_name: Optional[str]) -> Dict[str, Any]:
    file_info = _build_file_info(file_path, file_type, file_name)
    return _call_task(duplicity, file_info)


def run_constant_feature_count(file_path: str, file_type: Optional[str], file_name: Optional[str]) -> Dict[str, Any]:
    file_info = _build_file_info(file_path, file_type, file_name)
    return _call_task(constant_feature_count, file_info)


def run_variable_unit_validation(
    file_path: str,
    file_type: Optional[str],
    file_name: Optional[str],
    unit_metadata: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    file_info = _build_file_info(file_path, file_type, file_name)
    return _call_task(variable_unit_validation, file_info, unit_metadata)


def run_max_pairwise_correlation(file_path: str, file_type: Optional[str], file_name: Optional[str]) -> Dict[str, Any]:
    file_info = _build_file_info(file_path, file_type, file_name)
    return _call_task(max_pairwise_correlation, file_info)


def run_skewness(file_path: str, file_type: Optional[str], file_name: Optional[str]) -> Dict[str, Any]:
    file_info = _build_file_info(file_path, file_type, file_name)
    return _call_task(skewness, file_info)


def run_kurtosis(file_path: str, file_type: Optional[str], file_name: Optional[str]) -> Dict[str, Any]:
    file_info = _build_file_info(file_path, file_type, file_name)
    return _call_task(kurtosis, file_info)


def run_outliers(
    file_path: str, file_type: Optional[str], file_name: Optional[str], *, include_visualization: bool = True,
) -> Dict[str, Any]:
    file_info = _build_file_info(file_path, file_type, file_name)
    return _call_task(outliers, file_info, include_visualization)


def run_row_level_completeness(
    file_path: str,
    file_type: Optional[str],
    file_name: Optional[str],
    required_columns: List[str],
) -> Dict[str, Any]:
    file_info = _build_file_info(file_path, file_type, file_name)
    return _call_task(row_level_completeness, required_columns, file_info)


def run_duplicity_by_features(
    file_path: str,
    file_type: Optional[str],
    file_name: Optional[str],
    features: List[str],
) -> Dict[str, Any]:
    file_info = _build_file_info(file_path, file_type, file_name)
    return _call_task(duplicity_by_features, features, file_info)


def run_feature_coverage_ratio(
    file_path: str,
    file_type: Optional[str],
    file_name: Optional[str],
    threshold: float,
) -> Dict[str, Any]:
    file_info = _build_file_info(file_path, file_type, file_name)
    return _call_task(feature_coverage_ratio, threshold, file_info)


def run_temporal_completeness(
    file_path: str,
    file_type: Optional[str],
    file_name: Optional[str],
    timestamp_column: str,
    frequency: str,
) -> Dict[str, Any]:
    file_info = _build_file_info(file_path, file_type, file_name)
    return _call_task(temporal_completeness, timestamp_column, frequency, file_info)


def run_null_count_trend(
    file_path: str,
    file_type: Optional[str],
    file_name: Optional[str],
    batch_column: str,
    target_columns: List[str],
) -> Dict[str, Any]:
    file_info = _build_file_info(file_path, file_type, file_name)
    return _call_task(null_count_trend, batch_column, target_columns, file_info)


def run_file_reference_validation(
    file_path: str,
    file_type: Optional[str],
    file_name: Optional[str],
    path_targets: List[str],
    base_dir: Optional[str] = None,
    max_results: int = 100,
    scan_limit: Optional[int] = None,
    target_match: str = "exact",
) -> Dict[str, Any]:
    file_info = _build_file_info(file_path, file_type, file_name)
    return _call_task(
        file_reference_validation,
        path_targets,
        file_info,
        base_dir,
        max_results,
        scan_limit,
        None,
        target_match,
    )


def run_outliers_custom(
    file_path: str,
    file_type: Optional[str],
    file_name: Optional[str],
    rules: Any,
    max_outliers: int = 100,
    scan_limit: Optional[int] = None,
    stop_after_outliers: bool = False,
    max_export_rows: int = 10000,
) -> Dict[str, Any]:
    file_info = _build_file_info(file_path, file_type, file_name)
    if isinstance(rules, str):
        rules = json.loads(rules)
    return _call_task(
        custom_outliers,
        file_info,
        rules,
        max_outliers,
        scan_limit,
        stop_after_outliers,
        max_export_rows,
    )


def run_correlations(
    file_path: str,
    file_type: Optional[str],
    file_name: Optional[str],
    columns: List[str],
) -> Dict[str, Any]:
    file_info = _build_file_info(file_path, file_type, file_name)
    return _call_task(calc_correlations, columns, file_info)


def run_feature_relevance(
    file_path: str,
    file_type: Optional[str],
    file_name: Optional[str],
    cat_columns: List[str],
    num_columns: List[str],
    target_column: str,
) -> Dict[str, Any]:
    file_info = _build_file_info(file_path, file_type, file_name)
    df_json = _call_task(data_cleaning, cat_columns, num_columns, target_column, file_info)
    if isinstance(df_json, dict) and "Error" in df_json:
        return df_json

    correlations = _call_task(pearson_correlation, df_json, target_column)
    if isinstance(correlations, dict) and "Error" in correlations:
        return correlations

    feature_plot = _call_task(plot_features, correlations, target_column)
    if feature_plot is None:
        return {"Error": "Visualization generation failed", "ErrorType": "Processing Error"}

    return {
        "Pearson Correlation to Target": correlations,
        "Feature Relevance Visualization": feature_plot,
        "Description": (
            "With minimum data cleaning (drop missing values, onehot encode "
            "categorical features, labelencode target feature), the Pearson "
            "correlation coefficient is calculated for each feature against the "
            "target variable. A value of 1 indicates a perfect positive "
            "correlation, while a value of -1 indicates a perfect negative "
            "correlation."
        ),
    }


def run_class_imbalance(
    file_path: str,
    file_type: Optional[str],
    file_name: Optional[str],
    target_column: str,
    distance_metric: Optional[str],
) -> Dict[str, Any]:
    file_info = _build_file_info(file_path, file_type, file_name)
    data = read_file(file_info)
    distance_metric = distance_metric or "EU"
    ci_dict: Dict[str, Any] = {}

    try:
        imbalance_result = calc_imbalance_degree(
            data, target_column, dist_metric=distance_metric
        )
        if isinstance(imbalance_result, dict) and "Error" in imbalance_result:
            ci_dict["Error"] = imbalance_result["Error"]
            ci_dict["ErrorType"] = imbalance_result.get(
                "ErrorType", "Processing Error"
            )
            ci_dict["Class Imbalance Visualization"] = ""
            ci_dict["Description"] = f"Error: {imbalance_result['Error']}"
        else:
            ci_dict["Imbalance degree"] = imbalance_result
    except Exception as exc:
        error_msg = str(exc)
        ci_dict["Error"] = error_msg
        ci_dict["ErrorType"] = "Processing Error"
        ci_dict["Class Imbalance Visualization"] = ""
        ci_dict["Description"] = f"Error: {error_msg}"

    return ci_dict


def run_statistical_rates(
    file_path: str,
    file_type: Optional[str],
    file_name: Optional[str],
    y_true_column: str,
    sensitive_attribute_column: str,
) -> Dict[str, Any]:
    file_info = _build_file_info(file_path, file_type, file_name)
    result = _call_task(
        calculate_statistical_rates, y_true_column, sensitive_attribute_column, file_info
    )
    if isinstance(result, dict) and "Error" in result:
        return result
    result["Description"] = (
        "The result illustrates the statistical rates of various classes across different sensitive attributes. "
        "Each group in the result represents a specific sensitive attribute, and within each group, each key corresponds "
        "to a class, with the value indicating the proportion of that sensitive attribute within that particular class"
    )
    return result


def run_representation_rate(
    file_path: str,
    file_type: Optional[str],
    file_name: Optional[str],
    columns: List[str],
) -> Dict[str, Any]:
    file_info = _build_file_info(file_path, file_type, file_name)
    ratios = _call_task(calculate_representation_rate, columns, file_info)
    if isinstance(ratios, dict) and "Error" in ratios:
        return ratios
    visualization = _call_task(create_representation_rate_vis, columns, file_info)
    if isinstance(visualization, dict) and "Error" in visualization:
        return visualization

    return {
        "Probability ratios": ratios,
        "Representation Rate Visualization": visualization,
        "Description": (
            "Represent probability ratios that quantify the relative representation "
            "of different categories within the sensitive features, highlighting "
            "differences in representation rates between various groups. Higher "
            "values imply overrepresentation relative to another"
        ),
    }


def run_k_anonymity(
    file_path: str,
    file_type: Optional[str],
    file_name: Optional[str],
    quasi_identifiers: List[str],
) -> Dict[str, Any]:
    file_info = _build_file_info(file_path, file_type, file_name)
    return compute_k_anonymity(quasi_identifiers, file_info)


def run_l_diversity(
    file_path: str,
    file_type: Optional[str],
    file_name: Optional[str],
    quasi_identifiers: List[str],
    sensitive_column: str,
) -> Dict[str, Any]:
    file_info = _build_file_info(file_path, file_type, file_name)
    return compute_l_diversity(quasi_identifiers, sensitive_column, file_info)


def run_t_closeness(
    file_path: str,
    file_type: Optional[str],
    file_name: Optional[str],
    quasi_identifiers: List[str],
    sensitive_column: str,
) -> Dict[str, Any]:
    file_info = _build_file_info(file_path, file_type, file_name)
    return compute_t_closeness(quasi_identifiers, sensitive_column, file_info)


def run_entropy_risk(
    file_path: str,
    file_type: Optional[str],
    file_name: Optional[str],
    quasi_identifiers: List[str],
) -> Dict[str, Any]:
    file_info = _build_file_info(file_path, file_type, file_name)
    return compute_entropy_risk(quasi_identifiers, file_info)


def run_single_attribute_risk(
    file_path: str,
    file_type: Optional[str],
    file_name: Optional[str],
    id_column: str,
    eval_columns: List[str],
) -> Dict[str, Any]:
    file_info = _build_file_info(file_path, file_type, file_name)
    data = read_file(file_info)
    return generate_single_attribute_MM_risk_scores(data, id_column, eval_columns, NullTask())


def run_multiple_attribute_risk(
    file_path: str,
    file_type: Optional[str],
    file_name: Optional[str],
    id_column: str,
    eval_columns: List[str],
) -> Dict[str, Any]:
    file_info = _build_file_info(file_path, file_type, file_name)
    data = read_file(file_info)
    return generate_multiple_attribute_MM_risk_scores(data, id_column, eval_columns, NullTask())


def run_hipaa_compliance(
    file_path: str,
    file_type: Optional[str],
    file_name: Optional[str],
    columns: List[str],
) -> Dict[str, Any]:
    file_info = _build_file_info(file_path, file_type, file_name)
    df = read_file(file_info)
    return detect_hipaa_identifiers(df, columns)


def _dp_error_payload(error_message: str) -> Dict[str, Any]:
    if "Epsilon must be greater than 0" in error_message:
        return {
            "Error": "Invalid epsilon value. Epsilon must be greater than 0.",
            "DP Statistics Visualization": "",
            "Graph interpretation": "No visualization available due to invalid parameters.",
            "Mean of feature (before noise)": "N/A",
            "Variance of feature (before noise)": "N/A",
            "Mean of feature (after noise)": "N/A",
            "Variance of feature (after noise)": "N/A",
            "Noisy file saved": "Failed - Invalid parameters",
        }
    if "Dataset is empty" in error_message:
        return {
            "Error": "Dataset is empty after removing null values or contains no valid data.",
            "DP Statistics Visualization": "",
            "Graph interpretation": "No visualization available - insufficient data.",
            "Mean of feature (before noise)": "N/A",
            "Variance of feature (before noise)": "N/A",
            "Mean of feature (after noise)": "N/A",
            "Variance of feature (after noise)": "N/A",
            "Noisy file saved": "Failed - No data to process",
        }
    if "No columns selected" in error_message:
        return {
            "Error": "No numerical features selected for differential privacy.",
            "DP Statistics Visualization": "",
            "Graph interpretation": "No visualization available due to invalid parameters.",
            "Mean of feature (before noise)": "N/A",
            "Variance of feature (before noise)": "N/A",
            "Mean of feature (after noise)": "N/A",
            "Variance of feature (after noise)": "N/A",
            "Noisy file saved": "Failed - Invalid parameters",
        }
    return {
        "Error": f"Processing error: {error_message}",
        "DP Statistics Visualization": "",
        "Graph interpretation": "No visualization available due to processing error.",
        "Mean of feature (before noise)": "N/A",
        "Variance of feature (before noise)": "N/A",
        "Mean of feature (after noise)": "N/A",
        "Variance of feature (after noise)": "N/A",
        "Noisy file saved": "Failed - Processing error",
    }


def run_differential_privacy(
    file_path: str,
    file_type: Optional[str],
    file_name: Optional[str],
    columns: List[str],
    epsilon: float,
    noisy_output: Optional[str] = None,
    save_noisy_output: bool = True,
) -> Dict[str, Any]:
    file_info = _build_file_info(file_path, file_type, file_name)
    data = read_file(file_info)
    try:
        return return_noisy_stats(
            columns, float(epsilon), data,
            save_output=save_noisy_output,
            output_path=noisy_output,
        )
    except Exception as exc:
        return _dp_error_payload(str(exc))


def run_grouped_time_series(file_path, file_type, file_name, group_columns, timestamp_column, expected_cadence,
                            time_kind="numeric", tolerance=0.0, max_findings=100, expected_count=None, expected_duration=None):
    file_info = _build_file_info(file_path, file_type, file_name)
    return _call_task(grouped_time_series, file_info, group_columns, timestamp_column, expected_cadence,
                      time_kind, tolerance, max_findings, expected_count, expected_duration)
