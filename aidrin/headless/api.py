import base64
import contextlib
import json
import math
import os
import re
import sys
import time
import importlib.util
from pathlib import Path
import numpy as np
import pandas as pd
from typing import Any, Dict, List, Optional

from aidrin.custom_metrics.template import CUSTOM_DR_TEMPLATE
from aidrin.file_handling.file_parser import read_file
from aidrin.telemetry import metric_span
from aidrin.telemetry import mlflow_sink

from .config import HeadlessConfig
from .runners import (
    _build_file_info,
    _normalize_file_type,
    run_class_imbalance,
    run_completeness,
    run_constant_feature_count,
    run_correlations,
    run_differential_privacy,
    run_duplicity,
    run_duplicity_by_features,
    run_kurtosis,
    run_max_pairwise_correlation,
    run_skewness,
    run_entropy_risk,
    run_feature_coverage_ratio,
    run_file_reference_validation,
    run_feature_relevance,
    run_hipaa_compliance,
    run_k_anonymity,
    using_selected_keys,
    run_l_diversity,
    run_multiple_attribute_risk,
    run_null_count_trend,
    run_outliers,
    run_outliers_custom,
    run_representation_rate,
    run_row_level_completeness,
    run_single_attribute_risk,
    run_statistical_rates,
    run_t_closeness,
    run_temporal_completeness,
    run_variable_unit_validation,
)


METRIC_REGISTRY: Dict[str, Dict[str, Any]] = {
    "completeness": {
        "category": "data-quality",
        "description": "Column completeness scores and overall completeness.",
        "runner": run_completeness,
        "required_args": [],
    },
    "duplicity": {
        "category": "data-quality",
        "description": "Dataset duplicates ratio.",
        "runner": run_duplicity,
        "required_args": [],
    },
    "outliers": {
        "category": "data-quality",
        "description": "Outlier proportions for numerical columns.",
        "runner": run_outliers,
        "required_args": [],
    },
    "constant_feature_count": {
        "category": "data-structure",
        "description": "Count and list of columns with a single distinct non-null value.",
        "runner": run_constant_feature_count,
        "required_args": [],
    },
    "max_pairwise_correlation": {
        "category": "data-structure",
        "description": "Strongest absolute pairwise correlation between features.",
        "runner": run_max_pairwise_correlation,
        "required_args": [],
    },
    "skewness": {
        "category": "data-structure",
        "description": "Per-feature skewness (distribution asymmetry).",
        "runner": run_skewness,
        "required_args": [],
    },
    "kurtosis": {
        "category": "data-structure",
        "description": "Per-feature excess kurtosis (tail heaviness).",
        "runner": run_kurtosis,
        "required_args": [],
    },
    "variable_unit_validation": {
        "category": "data-structure",
        "description": "Audit unit metadata for every logical variable and apply an optional canonical sidecar.",
        "runner": run_variable_unit_validation,
        "required_args": [],
    },
    "row_level_completeness": {
        "category": "data-quality",
        "description": "Percentage of rows where every required column is non-null.",
        "runner": run_row_level_completeness,
        "required_args": ["required-columns"],
    },
    "duplicity_by_features": {
        "category": "data-quality",
        "description": "Duplicate rows computed using only the selected feature columns.",
        "runner": run_duplicity_by_features,
        "required_args": ["duplicate-columns"],
    },
    "feature_coverage_ratio": {
        "category": "data-quality",
        "description": "Percentage of features whose non-null rate meets a threshold.",
        "runner": run_feature_coverage_ratio,
        "required_args": ["threshold"],
    },
    "temporal_completeness": {
        "category": "data-quality",
        "description": "Percentage of expected time intervals present in the data.",
        "runner": run_temporal_completeness,
        "required_args": ["timestamp-column", "frequency"],
    },
    "null_count_trend": {
        "category": "data-quality",
        "description": "Null counts grouped by a batch column, to spot quality regressions.",
        "runner": run_null_count_trend,
        "required_args": ["batch-column", "target-columns"],
    },
    "outliers_custom": {
        "category": "data-quality",
        "description": "Flags values that fail user-provided valid-value range, regex, and compound rules.",
        "runner": run_outliers_custom,
        "required_args": ["rules-json"],
    },
    "file_reference_validation": {
        "category": "data-quality",
        "description": "Validates selected dataset values as references to files on this host.",
        "runner": run_file_reference_validation,
        "required_args": ["path-targets"],
    },
    "correlations": {
        "category": "impact-of-data-on-AI",
        "description": "Categorical and numerical correlation matrices.",
        "runner": run_correlations,
        "required_args": ["columns"],
    },
    "feature_relevance": {
        "category": "impact-of-data-on-AI",
        "description": "Feature relevance to target.",
        "runner": run_feature_relevance,
        "required_args": ["cat-columns", "num-columns", "target-column"],
    },
    "class_imbalance": {
        "category": "fairness-and-bias",
        "description": "Class imbalance degree.",
        "runner": run_class_imbalance,
        "required_args": ["target-column"],
    },
    "statistical_rates": {
        "category": "fairness-and-bias",
        "description": "Statistical rates across sensitive groups.",
        "runner": run_statistical_rates,
        "required_args": ["y-true-column", "sensitive-attribute-column"],
    },
    "representation_rate": {
        "category": "fairness-and-bias",
        "description": "Representation rate ratios for categorical values.",
        "runner": run_representation_rate,
        "required_args": ["columns"],
    },
    "k_anonymity": {
        "category": "data-governance",
        "description": "k-anonymity score.",
        "runner": run_k_anonymity,
        "required_args": ["quasi-identifiers"],
    },
    "l_diversity": {
        "category": "data-governance",
        "description": "l-diversity score.",
        "runner": run_l_diversity,
        "required_args": ["quasi-identifiers", "sensitive-column"],
    },
    "t_closeness": {
        "category": "data-governance",
        "description": "t-closeness score.",
        "runner": run_t_closeness,
        "required_args": ["quasi-identifiers", "sensitive-column"],
    },
    "entropy_risk": {
        "category": "data-governance",
        "description": "Entropy risk score.",
        "runner": run_entropy_risk,
        "required_args": ["quasi-identifiers"],
    },
    "single_attribute_risk": {
        "category": "data-governance",
        "description": "Single attribute Markov-model risk scores.",
        "runner": run_single_attribute_risk,
        "required_args": ["id-column", "eval-columns"],
    },
    "multiple_attribute_risk": {
        "category": "data-governance",
        "description": "Multiple attribute Markov-model risk scores.",
        "runner": run_multiple_attribute_risk,
        "required_args": ["id-column", "eval-columns"],
    },
    "differential_privacy": {
        "category": "data-governance",
        "description": "Differentially private noise statistics for selected columns.",
        "runner": run_differential_privacy,
        "required_args": ["columns", "epsilon"],
    },
    "hipaa_compliance": {
        "category": "data-governance",
        "description": "Scan columns for HIPAA-regulated PHI (SSN, email, phone, IP, URLs, medical IDs, postal codes).",
        "runner": run_hipaa_compliance,
        "required_args": ["columns"],
    },
}


def _has_custom_outlier_rule_source(value: Any) -> bool:
    """Return whether a custom-outlier rule source was meaningfully supplied."""
    return value is not None and value != "" and value != []


def _load_custom_outlier_rules_file(rules_file: str) -> List[Any]:
    """Read a UTF-8 JSON custom-outlier rules array from a local file."""
    path = Path(rules_file).expanduser()
    try:
        raw_rules = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ValueError(f"Unable to read custom-outlier rules file: {path}") from exc

    try:
        rules = json.loads(raw_rules)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON in custom-outlier rules file: {path}") from exc

    if not isinstance(rules, list):
        raise ValueError(f"Custom-outlier rules file must contain a JSON array: {path}")
    return rules


def _resolve_custom_outlier_rules(kwargs: Dict[str, Any]) -> Any:
    """Resolve exactly one supplied custom-outlier rules source."""
    sources = {
        "rules": kwargs.get("rules"),
        "rules_json": kwargs.get("rules_json"),
        "rules_file": kwargs.get("rules_file"),
    }
    supplied = [
        (name, value) for name, value in sources.items() if _has_custom_outlier_rule_source(value)
    ]
    if len(supplied) != 1:
        raise ValueError("Provide exactly one custom-outlier rule source: rules, rules_json, or rules_file")

    source_name, source_value = supplied[0]
    if source_name == "rules_file":
        return _load_custom_outlier_rules_file(source_value)
    return source_value


def _resolve_unit_metadata(kwargs: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Resolve at most one inline, JSON-string, or host-local sidecar source."""
    sources = {
        "unit_metadata": kwargs.get("unit_metadata"),
        "unit_metadata_json": kwargs.get("unit_metadata_json"),
        "unit_metadata_file": kwargs.get("unit_metadata_file"),
    }
    supplied = [(name, value) for name, value in sources.items() if value is not None and value != ""]
    if len(supplied) > 1:
        raise ValueError(
            "Provide at most one variable-unit metadata source: unit_metadata, "
            "unit_metadata_json, or unit_metadata_file"
        )
    if not supplied:
        return None

    source_name, source_value = supplied[0]
    if source_name == "unit_metadata":
        return source_value
    if source_name == "unit_metadata_file":
        path = Path(source_value).expanduser()
        try:
            raw_sidecar = path.read_text(encoding="utf-8")
        except OSError as exc:
            raise ValueError(f"Unable to read variable-unit metadata file: {path}") from exc
    else:
        raw_sidecar = source_value

    try:
        sidecar = json.loads(raw_sidecar)
    except (TypeError, json.JSONDecodeError) as exc:
        label = "metadata file" if source_name == "unit_metadata_file" else "unit_metadata_json"
        raise ValueError(f"Invalid JSON in variable-unit {label}") from exc
    if not isinstance(sidecar, dict):
        raise ValueError("Variable-unit metadata JSON must contain an object")
    return sidecar


def _sanitize(obj: Any) -> Any:
    """Recursively convert numpy scalars/arrays to native Python types."""
    if isinstance(obj, dict):
        return {k: _sanitize(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_sanitize(v) for v in obj]
    if isinstance(obj, np.integer):
        return int(obj)
    if isinstance(obj, np.floating):
        return float(obj)
    if isinstance(obj, np.ndarray):
        return obj.tolist()
    return obj


def _normalize_list(value: Optional[Any]) -> Optional[List[str]]:
    if value is None:
        return None
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    if isinstance(value, str):
        return [item.strip() for item in value.split(",") if item.strip()]
    return [str(value).strip()]


def list_custom_metrics(custom_dir: Optional[str] = None) -> Dict[str, List[Dict[str, Any]]]:
    """Return metadata for custom modules, split into metrics and remedies."""
    target_dir = custom_dir or os.path.join(os.getcwd(), "aidrin/custom_metrics")
    if not os.path.isdir(target_dir):
        return {"custom_metrics": [], "custom_remedies": []}

    metrics: List[Dict[str, Any]] = []
    remedies: List[Dict[str, Any]] = []
    for filename in os.listdir(target_dir):
        if (
            not filename.endswith(".py")
            or filename in {"__init__.py", "base_dr.py"}
            or filename.startswith("_")
        ):
            continue
        name = filename[:-3]
        display_name = name.replace("_", "-")
        metrics.append({
            "name": display_name,
            "description": "Custom metric defined in aidrin/custom_metrics. Run with: aidrin run custom <name> <file> metric",
            "required_args": [],
        })
        remedies.append({
            "name": display_name,
            "description": "Custom remedy defined in aidrin/custom_metrics. Run with: aidrin run custom <name> <file> remedy",
            "required_args": [],
        })
    return {"custom_metrics": metrics, "custom_remedies": remedies}


def list_available_metrics(category: Optional[str] = None) -> List[Dict[str, Any]]:
    results = {}

    for name, meta in METRIC_REGISTRY.items():
        metric_category = meta["category"]

        # Filter by category if requested
        if category and metric_category != category:
            continue

        # Initialize the category list if it doesn't exist
        if metric_category not in results:
            results[metric_category] = []

        arg_map = {
            "cat-columns": "categorical-columns",
            "num-columns": "numerical-columns",
            "y-true-column": "target-column",
        }
        raw_args = list(meta.get("required_args", []))
        display_args = [arg_map.get(arg, arg) for arg in raw_args]

        results[metric_category].append({
            "name": name.replace("_", "-"),
            "description": meta["description"],
            "required_args": display_args
        })

    # Append custom metrics under their own category unless filtered out
    custom = list_custom_metrics()
    if (category is None or category == "custom_metrics") and custom["custom_metrics"]:
        results["custom_metrics"] = custom["custom_metrics"]
    if (category is None or category == "custom_remedies") and custom["custom_remedies"]:
        results["custom_remedies"] = custom["custom_remedies"]

    return results


def get_metric_info(name: str) -> Dict[str, Any]:
    metric_key = name.strip().lower().replace("-", "_")
    metric = METRIC_REGISTRY.get(metric_key)
    if not metric:
        raise ValueError(f"Unknown metric: {name}")
    return {
        "name": metric_key.replace("_", "-"),
        "category": metric["category"],
        "description": metric["description"],
        "required_args": list(metric.get("required_args", [])),
    }


def inventory(file_path: str, file_type: Optional[str] = None) -> Dict[str, Any]:
    """Classify an HDF5/ROOT/Zarr file's or PDC descriptor's layout without reading it as a table.

    Returns the reader's ``inventory()`` dict: ``{"type", "datasets", "groups"}``.
    ``type`` is one of ``empty``, ``single_dataset``, ``multi_dataset``, or
    ``legacy`` (see ``aidrin.file_handling.readers.structured`` for what each
    means) -- ``multi_dataset`` is the layout that ``run``/``data-quality``/
    ``summarize`` refuse to auto-flatten, and needs an explicit
    ``selected_keys`` choice. For a ``.pdc`` descriptor this connects to the
    PDC server and reports the shapes and types of the objects it names,
    without reading their data.

    Every other supported format (CSV, Parquet, Excel, JSON, NumPy) is always
    read as a single table and has no ambiguous layout to vet, so this raises
    ``ValueError`` for them.
    """
    from aidrin.file_handling.file_parser import (
        READER_MAP,
        _SELECTION_FILE_TYPES,
        file_upload_time_log,
    )

    normalized = _normalize_file_type(file_type, file_path)
    if normalized not in _SELECTION_FILE_TYPES:
        # Name the set rather than a hand-written list, so adding a selectable
        # format cannot leave this message behind again.
        supported = ", ".join(sorted(_SELECTION_FILE_TYPES))
        raise ValueError(
            f"'aidrin inventory' only applies to {supported} files; got "
            f"{normalized or '(unrecognized)'}. Every other supported format "
            "is always read as a single table."
        )
    if not os.path.exists(file_path):
        raise ValueError(f"File not found: {file_path}")
    reader_cls = READER_MAP[normalized]
    return reader_cls(file_path, file_upload_time_log).inventory()


def calculate_fair_compliance(
    metadata_path: str, standard: str = "auto", strip_visualizations: bool = True
) -> Dict[str, Any]:
    """Score a JSON metadata file against the FAIR principles.

    ``standard`` is ``"auto"`` (detect it), ``"croissant"``, ``"rocrate"``,
    ``"dcat-us-3.0"``, ``"dcat-us-1.1"`` or ``"datacite"``. Reads only the
    metadata file, so it runs locally and needs no dataset. With
    ``strip_visualizations`` the base64 ``"Pie chart"`` is left out.
    """
    import aidrin

    if not os.path.exists(metadata_path):
        raise ValueError(f"File not found: {metadata_path}")
    result = aidrin.calculate_fair_compliance(metadata_path, standard)
    if strip_visualizations:
        result.pop("Pie chart", None)
    return _sanitize(result)


def summarize_dataset(
    file_path: str,
    file_type: Optional[str] = None,
    max_features: Optional[int] = None,
    loader: Optional[str] = None,
    selected_keys: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Return shape, per-column descriptive stats, and missing counts for a dataset."""
    from aidrin.file_handling.custom_loader import using_custom_loader
    from aidrin.file_handling.file_parser import read_file
    from .runners import _build_file_info

    file_info = _build_file_info(
        file_path,
        file_type,
        None,
        selected_keys=_normalize_list(selected_keys),
    )
    with using_custom_loader(loader):
        df = read_file(file_info, loader=loader)

    if df is None or isinstance(df, str):
        detail = df if isinstance(df, str) else (
            "Unable to build a table from this file. For unsupported formats or "
            "multi-array Zarr/HDF5 stores, pass a loader or selected_keys."
        )
        raise ValueError(detail)

    num_cols = df.select_dtypes(include="number").columns.tolist()
    cat_cols = df.select_dtypes(include="object").columns.tolist()
    missing = df.isnull().sum()

    if max_features and max_features >= 2:
        alloc_num = math.ceil(max_features / 2)
        alloc_cat = math.floor(max_features / 2)
        if len(num_cols) < alloc_num:
            alloc_cat = min(len(cat_cols), alloc_cat + alloc_num - len(num_cols))
        elif len(cat_cols) < alloc_cat:
            alloc_num = min(len(num_cols), alloc_num + alloc_cat - len(cat_cols))
        num_display = num_cols[:alloc_num]
        cat_display = cat_cols[:alloc_cat]
        truncated = len(num_cols) > alloc_num or len(cat_cols) > alloc_cat
    else:
        num_display, cat_display, truncated = num_cols, cat_cols, False

    numerical: Dict[str, Any] = {}
    if num_display:
        desc = df[num_display].describe()
        for col in num_display:
            numerical[col] = {
                "count": int(desc.loc["count", col]),
                "mean": float(desc.loc["mean", col]),
                "std": float(desc.loc["std", col]),
                "min": float(desc.loc["min", col]),
                "25%": float(desc.loc["25%", col]),
                "50%": float(desc.loc["50%", col]),
                "75%": float(desc.loc["75%", col]),
                "max": float(desc.loc["max", col]),
                "missing": int(missing[col]),
            }

    categorical: Dict[str, Any] = {}
    if cat_display:
        desc = df[cat_display].describe()
        for col in cat_display:
            categorical[col] = {
                "count": int(desc.loc["count", col]),
                "unique": int(desc.loc["unique", col]),
                "top": str(desc.loc["top", col]),
                "freq": int(desc.loc["freq", col]),
                "missing": int(missing[col]),
            }

    result = {
        "shape": {"rows": len(df), "columns": len(df.columns)},
        "columns": df.columns.tolist(),
        "numerical": numerical,
        "categorical": categorical,
        "truncated": truncated,
        "max_features": max_features,
    }
    from aidrin.file_handling.readers.structured import dropped_columns

    dropped = dropped_columns(df)
    if dropped:
        # Reader-level exclusions (e.g. array-valued ROOT branches): disclose
        # so the shape/columns above are not read as the whole dataset.
        result["dropped_columns"] = {
            "reason": "array-valued cells, not representable as tabular columns",
            "columns": dropped,
        }
    return result


def _safe_slug(value: str) -> str:
    value = value.strip().lower().replace(" ", "_")
    value = re.sub(r"[^a-z0-9_.-]+", "_", value)
    return value.strip("_") or "image"


def _strip_visualizations(result: Any) -> Any:
    """Recursively strip visualization (and descriptive-only) data from results."""
    EXCLUDED_KEYS = {
        "visualization",
        "graph interpretation",
        "plot_data",
        "histogram_data",
        "descriptive_statistics",
        "plot",
    }

    if isinstance(result, dict):
        return {
            k: _strip_visualizations(v)
            for k, v in result.items()
            if not (isinstance(k, str) and any(key in k.lower() for key in EXCLUDED_KEYS))
        }

    # Handle lists (e.g., if a metric returns a list of dictionaries)
    if isinstance(result, list):
        return [_strip_visualizations(item) for item in result]

    return result


def _log_progress(message: str, verbose: bool) -> None:
    """Print progress message if verbose mode is enabled."""
    if verbose:
        sys.stderr.write(f"[aidrin] {message}\n")
        sys.stderr.flush()


def _maybe_save_images(
    metric_name: str,
    result: Any,
    save_images: bool,
    image_dir: Optional[str],
) -> Any:
    if not save_images or not isinstance(result, dict):
        return result

    target_dir = image_dir or os.path.join("/tmp", "aidrin_images")
    os.makedirs(target_dir, exist_ok=True)

    updated: Dict[str, Any] = {}
    for key, value in result.items():
        if (
            isinstance(key, str)
            and isinstance(value, str)
            and "visualization" in key.lower()
            and value.strip()
        ):
            filename = f"{_safe_slug(metric_name)}_{_safe_slug(key)}.png"
            path = os.path.join(target_dir, filename)
            try:
                with open(path, "wb") as handle:
                    handle.write(base64.b64decode(value))
                updated[key] = path
            except Exception:
                updated[key] = value
        else:
            updated[key] = value
    return updated


# Arguments that change what a metric measures, beyond its declared required
# args. Everything else reaching run_metric is an output-shaping default (page
# sizes and caps) that the MCP tools pass on every call, and logging those as
# params buries the ones that matter.
_RESULT_AFFECTING_ARGS = frozenset({
    "epsilon", "threshold", "frequency", "distance_metric", "scan_limit",
    "rules_file", "rules_json", "unit_metadata_file", "unit_metadata_json",
    "unit_metadata",
})


def _tracking_params(metric_key, file_type, kwargs):
    """The arguments that define this measurement, for MLflow params.

    A readiness score is not interpretable without them: k-anonymity over two
    quasi-identifiers and over five both land in the same metric key.
    """
    metric = METRIC_REGISTRY.get(metric_key) or {}
    required = {a.replace("-", "_") for a in metric.get("required_args", [])}
    relevant = required | _RESULT_AFFECTING_ARGS
    if "path_targets" in required:
        relevant = relevant | {"target_match", "base_dir", "max_results"}

    params = {"file_type": file_type}
    params.update({k: v for k, v in kwargs.items() if k in relevant})
    return params


# Metrics that read nothing beyond the columns their arguments name, so a PDC
# run can fetch only those objects. Each tuple is a group of arguments whose
# columns are pooled; an empty group turns projection off for that call (e.g.
# null_count_trend with no target_columns covers every column). Metrics left
# out read the whole table: the no-argument ones by design, and
# differential_privacy because it drops rows with a null in *any* column and
# saves the full noisy table, so a narrower read would change its result.
_PDC_PROJECTED_ARGS: Dict[str, tuple] = {
    "row_level_completeness": (("required_columns",),),
    "duplicity_by_features": (("duplicate_columns",),),
    "temporal_completeness": (("timestamp_column",),),
    "null_count_trend": (("batch_column",), ("target_columns",)),
    "correlations": (("columns",),),
    "feature_relevance": (("target_column",), ("cat_columns", "num_columns")),
    "class_imbalance": (("target_column",),),
    "statistical_rates": (("y_true_column", "target_column"), ("sensitive_attribute_column", "sensitive_column")),
    "representation_rate": (("columns",),),
    "k_anonymity": (("quasi_identifiers",),),
    "entropy_risk": (("quasi_identifiers",),),
    "l_diversity": (("quasi_identifiers",), ("sensitive_column",)),
    "t_closeness": (("quasi_identifiers",), ("sensitive_column",)),
    "single_attribute_risk": (("id_column",), ("eval_columns",)),
    "multiple_attribute_risk": (("id_column",), ("eval_columns",)),
    "hipaa_compliance": (("columns",),),
}


# Metrics that can be estimated from a sample of rows: each reports
# proportions or distribution statistics. Everything else is refused on a
# sampled PDC descriptor, notably k-anonymity and the other privacy metrics
# (a sample makes rare combinations look common), duplicity (duplicates in
# unread rows are missed), HIPAA (a rare identifier can be missed),
# constant_feature_count, and metrics that report absolute counts per group.
_PDC_SAMPLE_SAFE = frozenset({
    "completeness", "outliers", "skewness", "kurtosis", "max_pairwise_correlation",
    "feature_coverage_ratio", "row_level_completeness", "correlations", "feature_relevance",
    "class_imbalance", "statistical_rates", "representation_rate",
})


def _reads_pdc_descriptor(file_path: str, file_type: Optional[str], kwargs: Dict[str, Any]) -> bool:
    """True when the built-in PDC reader decides what is read (no custom loader)."""
    from aidrin.file_handling.custom_loader import get_active_loader_spec

    if _normalize_file_type(file_type, file_path) != ".pdc":
        return False
    return not get_active_loader_spec(kwargs.get("loader") or kwargs.get("data_loader"))


def _pdc_sample_spec(file_path: str, file_type: Optional[str], kwargs: Dict[str, Any]) -> Optional[Dict[str, int]]:
    """The descriptor's ``"sample"`` entry, or None. A bad descriptor is left for the reader to report."""
    from aidrin.file_handling.readers.pdc_reader import PDCError, load_descriptor

    if not _reads_pdc_descriptor(file_path, file_type, kwargs):
        return None
    try:
        return load_descriptor(file_path)["sample"]
    except (OSError, PDCError):
        return None


def _pdc_projection(metric_name: str, file_path: str, file_type: Optional[str], kwargs: Dict[str, Any]) -> Optional[List[str]]:
    """PDC objects a metric needs, or None to read every object in the descriptor.

    Only for a ``.pdc`` input with no explicit ``selected_keys`` and no custom
    loader (both already decide what is read).
    """
    from aidrin.file_handling.readers.pdc_reader import project_objects

    groups = _PDC_PROJECTED_ARGS.get(metric_name.strip().lower().replace("-", "_"))
    if not groups or not _reads_pdc_descriptor(file_path, file_type, kwargs):
        return None
    if _normalize_list(kwargs.get("selected_keys")):
        return None
    columns: List[str] = []
    for group in groups:
        found = [c for arg in group for c in (_normalize_list(kwargs.get(arg)) or [])]
        if not found:
            return None
        columns.extend(found)
    return project_objects(file_path, columns)


def run_metric(
    metric_name: str,
    file_path: str,
    file_type: Optional[str] = None,
    file_name: Optional[str] = None,
    save_images: bool = True,
    image_dir: Optional[str] = None,
    verbose: bool = False,
    strip_visualizations: bool = False,
    session_id: Optional[str] = None,
    **kwargs: Any,
) -> Dict[str, Any]:
    from aidrin.file_handling.custom_loader import using_custom_loader
    from aidrin.file_handling.readers.pdc_reader import allow_sampling, pdc_read_session

    metric_key = metric_name.strip().lower().replace("-", "_")
    sample = _pdc_sample_spec(file_path, file_type, kwargs)
    if sample and metric_key not in _PDC_SAMPLE_SAFE:
        return {
            "Error": (
                f"{metric_name} needs every row, and the PDC descriptor samples rows (\"sample\"). Run it "
                "with a descriptor that has no \"sample\" entry."
            ),
            "ErrorType": "Sampling",
        }

    selected_keys = _normalize_list(kwargs.get("selected_keys"))
    projected = _pdc_projection(metric_name, file_path, file_type, kwargs)
    if projected:
        _log_progress(f"PDC: reading only objects {', '.join(projected)} for {metric_name}", verbose)
        selected_keys = projected

    sampling = allow_sampling() if sample else contextlib.nullcontext([])
    with pdc_read_session(), sampling as samples, using_custom_loader(kwargs.get("loader") or kwargs.get("data_loader")):
        with using_selected_keys(selected_keys):
            result = _run_metric_impl(
                metric_name,
                file_path,
                file_type=file_type,
                file_name=file_name,
                save_images=save_images,
                image_dir=image_dir,
                verbose=verbose,
                strip_visualizations=strip_visualizations,
                session_id=session_id,
                **kwargs,
            )
    if samples and isinstance(result, dict):
        # Every read in one metric uses the same plan; report what was read.
        info = samples[-1]
        result["PDC sample"] = {
            "rows_read": info["rows_read"],
            "total_rows": info["total_rows"],
            "blocks": info["blocks"],
            "seed": info["seed"],
            "Description": "Estimated from a sample of rows; row counts in this result count sampled rows only.",
        }
    return result


def _run_metric_impl(
    metric_name: str,
    file_path: str,
    file_type: Optional[str] = None,
    file_name: Optional[str] = None,
    save_images: bool = True,
    image_dir: Optional[str] = None,
    verbose: bool = False,
    strip_visualizations: bool = False,
    session_id: Optional[str] = None,
    **kwargs: Any,
) -> Dict[str, Any]:
    metric_key = metric_name.strip().lower().replace("-", "_")

    # Defined before the METRIC_REGISTRY lookup because the custom-metric branch
    # below runs first and calls it. ``span`` and ``start_time`` are bound later
    # in either branch; closures bind late, so both resolve at call time.
    def _finalize(result: Dict[str, Any]) -> Dict[str, Any]:
        """Apply post-processing: save images, strip visualizations, sanitize types."""
        result = _maybe_save_images(metric_key, result, save_images, image_dir)
        if strip_visualizations:
            result = _strip_visualizations(result)
        elapsed = time.time() - start_time
        span.set_attribute("metric.duration_ms", elapsed * 1000)
        _log_progress(f"  {metric_key} completed in {elapsed:.2f}s", verbose)
        sanitized = _sanitize(result)
        if session_id is not None:
            try:
                mlflow_sink.log_metric_result(
                    session_id,
                    metric_key,
                    sanitized,
                    elapsed,
                    file_path,
                    params=_tracking_params(metric_key, file_type, kwargs),
                )
            except Exception:
                # Telemetry never changes a result and never raises: this
                # function is the chokepoint for every AIDRIN interface.
                pass
        return sanitized

    metric = METRIC_REGISTRY.get(metric_key)

    with metric_span(
        metric_key,
        category=(metric or {}).get("category"),
        file_path=file_path,
        file_type=file_type,
    ) as span:
        if not metric:
            # Try resolving as a custom metric
            try:
                _log_progress(f"Running custom metric: {metric_name}...", verbose)
                start_time = time.time()
                # Pass the original metric_name, not the lowercased/underscored
                # metric_key: metric_key is only for METRIC_REGISTRY lookups.
                # Custom metrics are usually a file path or a case-sensitive
                # name, and mangling it here corrupts paths containing hyphens
                # or mixed case (e.g. "/tmp/My-Audit.py" -> "/tmp/my_audit.py",
                # which then fails to resolve on disk).
                result = run_custom_metric_logic(
                    metric_name, file_path, file_type=file_type,
                    file_name=file_name, **kwargs
                )
                return _finalize(result)
            except _CustomScriptNotFound:
                raise ValueError(f"Unknown metric: {metric_name}") from None

        _log_progress(f"Running {metric_key}...", verbose)
        start_time = time.time()

        if metric_key in {
            "completeness", "duplicity", "outliers", "constant_feature_count",
            "max_pairwise_correlation", "skewness", "kurtosis",
        }:
            result = metric["runner"](file_path, file_type, file_name)
            return _finalize(result)

        return _run_registry_metric(
            metric_key, metric, file_path, file_type, file_name, _finalize, kwargs
        )


def _run_registry_metric(
    metric_key: str,
    metric: Dict[str, Any],
    file_path: str,
    file_type: Optional[str],
    file_name: Optional[str],
    _finalize: Any,
    kwargs: Dict[str, Any],
) -> Dict[str, Any]:
    """Argument validation and dispatch for the registry metrics.

    Split out of ``run_metric`` so the instrumented body stays readable; the
    branches below are unchanged.
    """
    if metric_key == "row_level_completeness":
        required_columns = _normalize_list(kwargs.get("required_columns"))
        if not required_columns:
            raise ValueError("required_columns is required for row_level_completeness")
        result = metric["runner"](file_path, file_type, file_name, required_columns)
        return _finalize(result)

    if metric_key == "duplicity_by_features":
        duplicate_columns = _normalize_list(kwargs.get("duplicate_columns"))
        if not duplicate_columns:
            raise ValueError("duplicate_columns is required for duplicity_by_features")
        result = metric["runner"](file_path, file_type, file_name, duplicate_columns)
        return _finalize(result)

    if metric_key == "feature_coverage_ratio":
        threshold = kwargs.get("threshold")
        if threshold is None:
            threshold = 0.9
        result = metric["runner"](file_path, file_type, file_name, float(threshold))
        return _finalize(result)

    if metric_key == "temporal_completeness":
        timestamp_column = kwargs.get("timestamp_column")
        if not timestamp_column:
            raise ValueError("timestamp_column is required for temporal_completeness")
        frequency = kwargs.get("frequency") or "D"
        result = metric["runner"](
            file_path, file_type, file_name, timestamp_column, frequency
        )
        return _finalize(result)

    if metric_key == "null_count_trend":
        batch_column = kwargs.get("batch_column")
        if not batch_column:
            raise ValueError("batch_column is required for null_count_trend")
        target_columns = _normalize_list(kwargs.get("target_columns")) or []
        result = metric["runner"](
            file_path, file_type, file_name, batch_column, target_columns
        )
        return _finalize(result)

    if metric_key == "correlations":
        columns = _normalize_list(kwargs.get("columns"))
        if not columns:
            raise ValueError("columns is required for correlations")
        result = metric["runner"](file_path, file_type, file_name, columns)
        return _finalize(result)

    if metric_key == "outliers_custom":
        rules = _resolve_custom_outlier_rules(kwargs)
        result = metric["runner"](
            file_path,
            file_type,
            file_name,
            rules,
            kwargs.get("max_outliers", 100),
            kwargs.get("scan_limit"),
            bool(kwargs.get("stop_after_outliers", False)),
            kwargs.get("max_export_rows", 10000),
        )
        return _finalize(result)

    if metric_key == "file_reference_validation":
        path_targets = kwargs.get("path_targets")
        if path_targets is None or path_targets == "" or path_targets == []:
            raise ValueError("path_targets is required for file_reference_validation")
        result = metric["runner"](
            file_path,
            file_type,
            file_name,
            path_targets,
            kwargs.get("base_dir"),
            kwargs.get("max_results", 100),
            kwargs.get("scan_limit"),
            kwargs.get("target_match", "exact"),
        )
        return _finalize(result)

    if metric_key == "variable_unit_validation":
        result = metric["runner"](
            file_path,
            file_type,
            file_name,
            _resolve_unit_metadata(kwargs),
        )
        return _finalize(result)

    if metric_key == "feature_relevance":
        cat_columns = _normalize_list(kwargs.get("cat_columns")) or []
        num_columns = _normalize_list(kwargs.get("num_columns")) or []
        target_column = kwargs.get("target_column")
        if not target_column:
            raise ValueError("target_column is required for feature_relevance")
        if not cat_columns and not num_columns:
            raise ValueError("cat_columns or num_columns must be provided")
        result = metric["runner"](
            file_path, file_type, file_name, cat_columns, num_columns, target_column
        )
        return _finalize(result)

    if metric_key == "class_imbalance":
        target_column = kwargs.get("target_column")
        if not target_column:
            raise ValueError("target_column is required for class_imbalance")
        distance_metric = kwargs.get("distance_metric")
        result = metric["runner"](
            file_path, file_type, file_name, target_column, distance_metric
        )
        return _finalize(result)

    if metric_key == "statistical_rates":
        y_true_column = kwargs.get("y_true_column") or kwargs.get("target_column")
        sensitive_attribute_column = (
            kwargs.get("sensitive_attribute_column") or kwargs.get("sensitive_column")
        )
        if not y_true_column or not sensitive_attribute_column:
            raise ValueError(
                "y_true_column and sensitive_attribute_column are required for statistical_rates"
            )
        result = metric["runner"](
            file_path,
            file_type,
            file_name,
            y_true_column,
            sensitive_attribute_column,
        )
        return _finalize(result)

    if metric_key == "representation_rate":
        columns = _normalize_list(kwargs.get("columns"))
        if not columns:
            raise ValueError("columns is required for representation_rate")
        result = metric["runner"](file_path, file_type, file_name, columns)
        return _finalize(result)

    if metric_key in {"k_anonymity", "entropy_risk"}:
        quasi_identifiers = _normalize_list(kwargs.get("quasi_identifiers"))
        if not quasi_identifiers:
            raise ValueError("quasi_identifiers is required")
        result = metric["runner"](file_path, file_type, file_name, quasi_identifiers)
        return _finalize(result)

    if metric_key in {"l_diversity", "t_closeness"}:
        quasi_identifiers = _normalize_list(kwargs.get("quasi_identifiers"))
        sensitive_column = kwargs.get("sensitive_column")
        if not quasi_identifiers or not sensitive_column:
            raise ValueError("quasi_identifiers and sensitive_column are required")
        result = metric["runner"](
            file_path, file_type, file_name, quasi_identifiers, sensitive_column
        )
        return _finalize(result)

    if metric_key in {"single_attribute_risk", "multiple_attribute_risk"}:
        id_column = kwargs.get("id_column")
        eval_columns = _normalize_list(kwargs.get("eval_columns"))
        if not id_column or not eval_columns:
            raise ValueError("id_column and eval_columns are required")
        result = metric["runner"](
            file_path, file_type, file_name, id_column, eval_columns
        )
        return _finalize(result)

    if metric_key == "differential_privacy":
        columns = _normalize_list(kwargs.get("columns"))
        epsilon = kwargs.get("epsilon")
        if not columns or epsilon is None:
            raise ValueError("columns and epsilon are required for differential_privacy")
        result = metric["runner"](
            file_path, file_type, file_name, columns, epsilon,
            noisy_output=kwargs.get("noisy_output"),
            save_noisy_output=not kwargs.get("skip_noisy_output", False),
        )
        return _finalize(result)

    if metric_key == "hipaa_compliance":
        columns = _normalize_list(kwargs.get("columns"))
        if not columns:
            raise ValueError("columns is required for hipaa_compliance")
        result = metric["runner"](file_path, file_type, file_name, columns)
        return _finalize(result)

    raise ValueError(f"Unsupported metric: {metric_key}")


def run_batch_metrics(
    config: Any,
    verbose: bool = False,
    strip_visualizations: bool = False,
    report_path: Optional[str] = None,
) -> Dict[str, Any]:
    if isinstance(config, dict):
        config_obj = HeadlessConfig.from_dict(config)
    elif isinstance(config, HeadlessConfig):
        config_obj = config
    else:
        raise ValueError("config must be a HeadlessConfig or dict")

    metrics = config_obj.metrics or []
    if not metrics:
        raise ValueError("metrics must be provided for batch runs")

    _log_progress(f"Running {len(metrics)} metrics on {config_obj.file_path}", verbose)

    payload = {
        "columns": config_obj.columns,
        "target_column": config_obj.target_column,
        "quasi_identifiers": config_obj.quasi_identifiers,
        "sensitive_column": config_obj.sensitive_column,
        "epsilon": config_obj.epsilon,
        "id_column": config_obj.id_column,
        "eval_columns": config_obj.eval_columns,
        "distance_metric": config_obj.distance_metric,
        "cat_columns": config_obj.cat_columns,
        "num_columns": config_obj.num_columns,
        "y_true_column": config_obj.y_true_column,
        "sensitive_attribute_column": config_obj.sensitive_attribute_column,
        "required_columns": config_obj.required_columns,
        "duplicate_columns": config_obj.duplicate_columns,
        "threshold": config_obj.threshold,
        "frequency": config_obj.frequency,
        "timestamp_column": config_obj.timestamp_column,
        "batch_column": config_obj.batch_column,
        "target_columns": config_obj.target_columns,
        "loader": config_obj.loader,
        "selected_keys": config_obj.selected_keys,
        "path_targets": config_obj.path_targets,
        "base_dir": config_obj.base_dir,
        "max_results": config_obj.max_results,
        "scan_limit": config_obj.scan_limit,
        "target_match": config_obj.target_match,
        "unit_metadata": config_obj.unit_metadata,
        "unit_metadata_file": config_obj.unit_metadata_file,
        "save_images": bool(config_obj.save_images) if config_obj.save_images is not None else True,
        "image_dir": config_obj.image_dir,
        "verbose": verbose,
        "strip_visualizations": strip_visualizations,
    }

    session = mlflow_sink.start_session(file_path=config_obj.file_path)
    session_id = session.session_id if session else None

    from aidrin.file_handling.readers.pdc_reader import pdc_read_session

    results: Dict[str, Any] = {}
    try:
        # One PDC read session for the batch: each object is fetched once.
        with pdc_read_session():
            for metric_name in metrics:
                results[metric_name] = run_metric(
                    metric_name,
                    config_obj.file_path,
                    file_type=config_obj.file_type,
                    file_name=config_obj.file_name,
                    session_id=session_id,
                    **payload,
                )
    finally:
        # report_path is optional and ignored when tracking is off; a missing
        # file is a warning inside the sink, never a failed batch.
        mlflow_sink.end_session(session, report_path=report_path)
    return results


def run_data_quality(
    file_path: str,
    file_type: Optional[str] = None,
    file_name: Optional[str] = None,
    verbose: bool = False,
    strip_visualizations: bool = True,
    loader: Optional[str] = None,
    selected_keys: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Run fast data quality metrics (completeness, duplicity, outliers).

    This is the recommended function for quick data quality assessment.
    Visualizations are stripped by default for faster output.
    """
    return run_batch_metrics(
        HeadlessConfig(
            file_path=file_path,
            file_type=file_type,
            file_name=file_name,
            metrics=["completeness", "duplicity", "outliers"],
            loader=loader,
            selected_keys=selected_keys or [],
            save_images=False,
        ),
        verbose=verbose,
        strip_visualizations=strip_visualizations,
    )


# Alias for backwards compatibility
run_all_data_quality = run_data_quality


def run_readiness_report(
    file_path: str,
    file_type: Optional[str] = None,
    file_name: Optional[str] = None,
    *,
    fair_metadata: Optional[str] = None,
    fair_standard: str = "auto",
    include_visualizations: bool = False,
    strip_visualizations: Optional[bool] = None,
    sections: Optional[List[str]] = None,
    loader: Optional[str] = None,
    selected_keys: Optional[List[str]] = None,
    verbose: bool = False,
) -> Dict[str, Any]:
    """Build the AI Data Readiness Report JSON for a dataset (no Flask/Redis).

    Section keys match ``GET /readiness-report`` (``dataset_overview``,
    ``data_quality``, …). When *fair_metadata* is set, FAIR results from
    ``calculate_fair_compliance`` are attached as ``fair_compliance``.

    Visualizations are omitted by default via ``include_visualizations`` (builders
    do not emit chart payloads). Pass ``include_visualizations=True`` to embed
    them (including dataset-overview charts via the same renderer as full PDF).
    ``strip_visualizations`` only controls whether the optional FAIR appendix
    drops its ``"Pie chart"`` image (defaults to the opposite of
    ``include_visualizations``); it is not applied to the readiness sections,
    whose payloads are keyed by column name and must not be substring-stripped.
    """
    from aidrin.file_handling.custom_loader import using_custom_loader
    from aidrin.file_handling.readers.pdc_reader import pdc_read_session
    from aidrin.report.builder import build_readiness_report

    if not os.path.exists(file_path):
        raise ValueError(f"File not found: {file_path}")

    if strip_visualizations is None:
        strip_visualizations = not include_visualizations

    file_info = _build_file_info(
        file_path,
        file_type,
        file_name,
        selected_keys=_normalize_list(selected_keys),
    )

    fair_data = None
    if fair_metadata:
        _log_progress(f"Scoring FAIR metadata: {fair_metadata}", verbose)
        # Keep FAIR chart when the caller asked for visualizations.
        fair_data = calculate_fair_compliance(
            fair_metadata,
            fair_standard,
            strip_visualizations=strip_visualizations,
        )

    # Overview charts live in web.routes.utils; reuse the PDF helper so --viz
    # embeds the same keys as the web report / full PDF (lazy import keeps the
    # default no-viz path free of that dependency).
    render_overview_charts = None
    if include_visualizations:
        from aidrin.headless.readiness_pdf import _overview_chart_renderer

        render_overview_charts = _overview_chart_renderer

    _log_progress(f"Building readiness report for {file_path}", verbose)
    start = time.time()
    with pdc_read_session(), using_custom_loader(loader):
        with using_selected_keys(_normalize_list(selected_keys)):
            report = build_readiness_report(
                file_info,
                include_visualizations=include_visualizations,
                fair_data=fair_data,
                sections=sections,
                render_overview_charts=render_overview_charts,
            )
    _log_progress(
        f"Readiness report built in {time.time() - start:.2f}s",
        verbose,
    )

    return _sanitize(report)


def run_readiness_report_pdf(
    file_path: str,
    file_type: Optional[str] = None,
    file_name: Optional[str] = None,
    *,
    mode: str = "scorecard",
    fair_metadata: Optional[str] = None,
    fair_standard: str = "auto",
    fair_data: Optional[Dict[str, Any]] = None,
    sections: Optional[Dict[str, Any]] = None,
    visualizations: Optional[Dict[str, Any]] = None,
    section_errors: Optional[Dict[str, str]] = None,
    loader: Optional[str] = None,
    selected_keys: Optional[List[str]] = None,
    verbose: bool = False,
) -> bytes:
    """Render a readiness report PDF (scorecard or full) and return the bytes.

    Thin wrapper around ``aidrin.headless.readiness_pdf.run_readiness_report_pdf``.
    Uses packaged ``aidrin.report.pdf`` templates/static (no ``web`` import).
    Raises ``RuntimeError`` when WeasyPrint or its native libraries are missing.
    """
    from aidrin.headless.readiness_pdf import (
        run_readiness_report_pdf as _run_readiness_report_pdf,
    )

    return _run_readiness_report_pdf(
        file_path,
        file_type=file_type,
        file_name=file_name,
        mode=mode,
        fair_metadata=fair_metadata,
        fair_standard=fair_standard,
        fair_data=fair_data,
        sections=sections,
        visualizations=visualizations,
        section_errors=section_errors,
        loader=loader,
        selected_keys=selected_keys,
        verbose=verbose,
    )


def run_privacy_assessment(
    file_path: str,
    file_type: Optional[str] = None,
    file_name: Optional[str] = None,
    **kwargs: Any,
) -> Dict[str, Any]:
    config = HeadlessConfig(
        file_path=file_path,
        file_type=file_type,
        file_name=file_name,
        metrics=[
            "k_anonymity",
            "l_diversity",
            "t_closeness",
            "entropy_risk",
            "single_attribute_risk",
            "multiple_attribute_risk",
            "differential_privacy",
        ],
    )
    for key, value in kwargs.items():
        if hasattr(config, key):
            setattr(config, key, value)
    return run_batch_metrics(config)


def run_agentic_index(config_path: str) -> Dict[str, Any]:
    """Build the FAISS vector index from domain-literature PDFs declared in an
    agentic YAML config. Requires `pip install 'aidrin[agentic]'`."""
    from aidrin.agentic.vector_db_builder import VectorDBBuilder

    return VectorDBBuilder(Path(config_path).resolve()).build()


def run_agentic_pipeline(
    config_path: str,
    output_path: Optional[str] = None,
    skip_vector: bool = False,
    verbose: bool = False,
    **profiler_opts: Any,
) -> Dict[str, Any]:
    """Run the agentic evaluation pipeline: profile the dataset, build/reuse the
    FAISS vector index, then for every question in the config retrieve context,
    generate + self-heal analysis code, score complexity, and recommend
    remediation. Requires `pip install 'aidrin[agentic]'`.

    Writes the combined result to `output_path` when given; the saved path is
    then returned under the `_saved_to` key. Nothing is written to disk
    otherwise -- pass `output_path` (the CLI's `-o`) to save a copy.
    """
    import yaml
    from concurrent.futures import ThreadPoolExecutor, as_completed

    from aidrin.agentic.data_profiler import DataProfiler
    from aidrin.agentic.run import _json_safe, _run_query
    from aidrin.agentic.token_tracker import get_tracker
    from aidrin.agentic.vector_db_builder import VectorDBBuilder

    resolved = Path(config_path).resolve()
    get_tracker().reset()

    profiler = DataProfiler(config_path=resolved, **profiler_opts)
    profile_result = profiler.profile()

    cfg = yaml.safe_load(resolved.read_text()) if resolved.exists() else {}
    cfg = cfg or {}

    # Always rebuilds unless skip_vector -- matching --skip-vector's documented
    # meaning ("use the existing index") rather than silently reusing a stale
    # one just because a directory of that name happens to exist (e.g. new
    # PDFs added to sources/ since the last build would otherwise go
    # unindexed with no warning). A build failure is recorded, not fatal: the
    # rest of the pipeline (profile, retrieval with whatever index already
    # exists or none, execution, scoring, remediation) still runs rather than
    # aborting the whole call over a step that's allowed to be skipped.
    vector_result = None
    if not skip_vector and cfg.get("vector_store"):
        try:
            builder = VectorDBBuilder(resolved)
            vector_result = builder.build()
        except Exception as exc:
            vector_result = {"error": str(exc)}
        _log_progress(json.dumps(vector_result), verbose)

    retrieval_cfg = cfg.get("retrieval", {}) or {}
    questions_raw = retrieval_cfg.get("questions") or []
    if not questions_raw:
        single = retrieval_cfg.get("question", "")
        questions_raw = single if isinstance(single, list) else ([single] if single else [])

    def _parse_q(q: Any) -> Any:
        return (q["text"], q.get("loader")) if isinstance(q, dict) else (q, None)

    parsed_questions = [_parse_q(q) for q in questions_raw]

    # Precompute one profile per unique data_loader in use (dedup across questions
    # that share a loader), sequentially, before any threads start. Reuses the
    # profile already computed above for the default loader. Without this, every
    # question would be scored against the default dataset's profile even when its
    # own loader points at a different dataset.
    default_loader = (cfg.get("paths", {}) or {}).get("data_loader")
    profiles_by_loader: Dict[Any, Dict[str, Any]] = {default_loader: profile_result}
    for _, loader in parsed_questions:
        if loader in profiles_by_loader:
            continue
        try:
            profiles_by_loader[loader] = profiler.profile(data_loader_override=loader)
        except Exception as exc:
            profiles_by_loader[loader] = {"error": str(exc)}

    max_workers = int(retrieval_cfg.get("max_workers", 4))
    query_results: List[Dict[str, Any]] = []
    if parsed_questions:
        with ThreadPoolExecutor(max_workers=min(max_workers, len(parsed_questions))) as pool:
            futures = {
                pool.submit(_run_query, resolved, text, profiles_by_loader[loader], loader): text
                for text, loader in parsed_questions
            }
            for future in as_completed(futures):
                try:
                    query_results.append(future.result())
                except Exception as exc:
                    query_results.append({"question": futures[future], "error": str(exc)})

    combined = _json_safe({
        "profile": profile_result,
        "vector_store": vector_result,
        "queries": query_results,
        "token_usage": get_tracker().to_dict(),
    })

    # Nothing is written to disk unless output_path is explicitly given. A
    # disk-write failure (e.g. an unwritable -o path) must never discard a
    # result that already reflects completed, paid-for LLM calls -- record
    # the error and still return combined rather than letting the exception
    # propagate and lose everything.
    if output_path:
        try:
            out = Path(output_path).resolve()
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(combined, indent=2, ensure_ascii=False), encoding="utf-8")
            combined["_saved_to"] = str(out)
        except OSError as exc:
            combined["_save_error"] = str(exc)

    return combined


def generate_metric_template(metric_name: str, target_dir: str) -> str:
    """Creates the directory and the .py file with the CustomDR template."""
    # 1. Prepare directory
    if not os.path.exists(target_dir):
        os.makedirs(target_dir)
        # Create __init__.py so the folder is a searchable python package
        with open(os.path.join(target_dir, "__init__.py"), "w") as f:
            f.write("# Aidrin Custom Metrics Package\n")

    # 2. Sanitize filename (e.g., "My Metric!!" -> "my_metric.py")
    clean_name = metric_name.strip().lower().replace(" ", "_")
    clean_name = re.sub(r"[^a-z0-9_]+", "", clean_name)
    file_path = os.path.join(target_dir, f"{clean_name}.py")

    if os.path.exists(file_path):
        raise FileExistsError(f"A metric file named '{clean_name}.py' already exists in {target_dir}. Edit that file or choose a different name.")

    # 3. The Class Template — shared with the web Custom Metrics panel
    # (aidrin/custom_metrics/template.py) so the two never drift apart.
    with open(file_path, "w") as f:
        f.write(CUSTOM_DR_TEMPLATE)

    return file_path


_LOADER_TEMPLATE = '''"""Custom AIDRIN data loader.

Return a pandas DataFrame from any format your environment can read.
AIDRIN does not install domain libraries for you (e.g. uproot, xarray).

Trusted scripts only: this code runs in-process with full Python access.
"""

from __future__ import annotations

import pandas as pd


def load(path: str, **kwargs) -> pd.DataFrame:
    """Load ``path`` into a tabular DataFrame for AIDRIN metrics.

    ``kwargs`` may include ``selected_keys`` when the caller passes them.
    Multi-dimensional arrays must be reshaped here; AIDRIN will not average
    or flatten them for you.
    """
    # Example (CSV):
    # return pd.read_csv(path)

    # Example (ROOT via uproot — install uproot yourself):
    # import uproot
    # with uproot.open(path) as f:
    #     tree = f[kwargs.get("tree", "tree")]
    #     return tree.arrays(library="pd")

    raise NotImplementedError("Implement load() to return a pandas DataFrame")
'''


def generate_loader_template(loader_name: str, target_dir: str) -> str:
    """Create a custom data-loader template ``load(path, **kwargs) -> DataFrame``."""
    if not os.path.exists(target_dir):
        os.makedirs(target_dir)

    clean_name = loader_name.strip().lower().replace(" ", "_")
    clean_name = re.sub(r"[^a-z0-9_]+", "", clean_name)
    if not clean_name:
        raise ValueError("loader name must contain at least one alphanumeric character")
    file_path = os.path.join(target_dir, f"{clean_name}.py")

    if os.path.exists(file_path):
        raise FileExistsError(
            f"A loader file named '{clean_name}.py' already exists in {target_dir}. "
            "Edit that file or choose a different name."
        )

    with open(file_path, "w", encoding="utf-8") as handle:
        handle.write(_LOADER_TEMPLATE)
    return file_path


class _CustomScriptNotFound(FileNotFoundError):
    """Raised only when the custom-metric .py script itself can't be resolved.

    Kept distinct from a plain FileNotFoundError (e.g. a missing dataset file)
    so that run_metric()'s "fall back to Unknown metric" handling below can't
    accidentally swallow a dataset-not-found error and misreport it.
    """


def _find_script_in_dir(directory: str, stem: str) -> Optional[str]:
    """Return the path to <stem>.py in directory, case-insensitively."""
    target = f"{stem}.py".lower()
    try:
        for entry in os.listdir(directory):
            if entry.lower() == target:
                return os.path.join(directory, entry)
    except FileNotFoundError:
        pass
    return None


def _resolve_custom_script(metric_name: str) -> str:
    """Resolve a custom metric name or path to an absolute .py file path.

    Resolution order:
    1. If metric_name ends with .py or contains a path separator — treat as a direct path.
    2. Check the current working directory for <name>.py (case-insensitive).
    3. Fall back to aidrin/custom_metrics/<name>.py inside the current working directory.
    """
    if metric_name.endswith(".py") or os.sep in metric_name or "/" in metric_name:
        path = os.path.abspath(metric_name)
        if not os.path.exists(path):
            raise _CustomScriptNotFound(f"Custom metric file not found: {metric_name}")
        return path

    clean_name = _safe_slug(metric_name)
    cwd = os.getcwd()

    path = _find_script_in_dir(cwd, clean_name)
    if path:
        return path

    path = _find_script_in_dir(os.path.join(cwd, "aidrin", "custom_metrics"), clean_name)
    if path:
        return path

    raise _CustomScriptNotFound(
        f"Custom metric '{clean_name}' not found in the current directory or aidrin/custom_metrics/. "
        f"Pass a full path (e.g. aidrin run custom /path/to/{clean_name}.py ...) "
        f"or run from the directory containing {clean_name}.py."
    )


def run_custom_metric_logic(
    metric_name: str,
    file_path: str,
    *,
    file_type: Optional[str] = None,
    file_name: Optional[str] = None,
    **kwargs,
) -> Dict[str, Any]:
    """
    Dynamically loads and executes a CustomDR class from any directory.
    """
    script_path = _resolve_custom_script(metric_name)
    clean_name = os.path.splitext(os.path.basename(script_path))[0]

    if not os.path.exists(script_path):
        raise _CustomScriptNotFound(f"Custom metric file not found at: {script_path}")

    # 1. Dynamic Import
    spec = importlib.util.spec_from_file_location(clean_name, script_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    if not hasattr(module, "CustomDR"):
        raise AttributeError(f"Class 'CustomDR' not found in {script_path}")

    # 2. Load Dataset (supports every format in file_handling/readers/)
    _log_progress(f"Loading dataset: {file_path}", kwargs.get("verbose", False))
    df = read_file(
        _build_file_info(
            file_path,
            file_type,
            file_name,
            # Explicit keys, since these run outside run_metric's
            # using_selected_keys context when called from the CLI.
            _normalize_list(kwargs.get("selected_keys")) or None,
        )
    )
    if not isinstance(df, pd.DataFrame):
        raise FileNotFoundError(df if isinstance(df, str) else f"Could not read dataset: {file_path}")

    # 3. Instantiate and Run
    agent = module.CustomDR(dataset=df, **kwargs)

    _log_progress(f"Executing custom metric: {metric_name}", kwargs.get("verbose", False))
    results = agent.metric(**kwargs)

    if not isinstance(results, dict):
        raise TypeError(
            f"metric() in '{script_path}' must return a dict, got {type(results).__name__}"
        )

    return results


def run_custom_metric_remedy(
    metric_name: str,
    file_path: str,
    *,
    output_dir: Optional[str] = None,
    file_type: Optional[str] = None,
    file_name: Optional[str] = None,
    diff: bool = False,
    **kwargs,
) -> Any:
    """Execute `remedy` on a custom metric and save the returned DataFrame as CSV.

    The input dataset may be any format supported by file_handling/readers/
    (CSV, Excel, JSON, NPZ, HDF5, Parquet); the remedied output is always
    written as CSV, since remediated data doesn't round-trip losslessly back
    into every original format (e.g. JSON/NPZ/HDF5 are flattened on read).

    Returns the saved CSV path (str) by default. When `diff` is true, instead
    re-runs `metric()` on the remedied data and returns
    `{"before": ..., "after": ..., "_saved_to": <path>}`.
    """
    script_path = _resolve_custom_script(metric_name)
    clean_name = os.path.splitext(os.path.basename(script_path))[0]

    if not os.path.exists(script_path):
        raise _CustomScriptNotFound(f"Custom metric file not found at: {script_path}")

    spec = importlib.util.spec_from_file_location(clean_name, script_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    if not hasattr(module, "CustomDR"):
        raise AttributeError(f"Class 'CustomDR' not found in {script_path}")

    _log_progress(f"Loading dataset for remedy: {file_path}", kwargs.get("verbose", False))
    df = read_file(
        _build_file_info(
            file_path,
            file_type,
            file_name,
            # Explicit keys, since these run outside run_metric's
            # using_selected_keys context when called from the CLI.
            _normalize_list(kwargs.get("selected_keys")) or None,
        )
    )
    if not isinstance(df, pd.DataFrame):
        raise FileNotFoundError(df if isinstance(df, str) else f"Could not read dataset: {file_path}")

    agent = module.CustomDR(dataset=df, **kwargs)
    if not hasattr(agent, "remedy"):
        raise AttributeError("CustomDR must implement a remedy method returning a pandas DataFrame")

    # Run metric() first so remedy() can access findings via
    # kwargs.get("metric_results", {}) — the contract documented in the
    # generated template and honored by the web UI (web/routes/custom.py).
    # Without this, remedy() invoked via the CLI/MCP always saw an empty
    # metric_results, unlike the web route.
    _log_progress(f"Executing metric for custom metric: {metric_name}", kwargs.get("verbose", False))
    metric_results = agent.metric(**kwargs)
    if not isinstance(metric_results, dict):
        raise TypeError(
            f"metric() in '{script_path}' must return a dict, got {type(metric_results).__name__}"
        )

    _log_progress(f"Executing remedy for custom metric: {metric_name}", kwargs.get("verbose", False))
    remedied = agent.remedy(metric_results=metric_results, **kwargs)

    if not isinstance(remedied, pd.DataFrame):
        raise TypeError(
            f"remedy() in '{script_path}' must return a pandas DataFrame, "
            f"got {type(remedied).__name__}"
        )

    target_dir = output_dir or os.path.join(os.path.dirname(script_path), "remedy_data")
    os.makedirs(target_dir, exist_ok=True)
    filename = f"{clean_name}_remedy.csv"
    output_path = os.path.join(target_dir, filename)
    remedied.to_csv(output_path, index=False)

    if not diff:
        return output_path

    after_agent = module.CustomDR(dataset=remedied, **kwargs)
    _log_progress(f"Re-running metric on remedied data for: {metric_name}", kwargs.get("verbose", False))
    after_results = after_agent.metric(**kwargs)
    if not isinstance(after_results, dict):
        raise TypeError(
            f"metric() in '{script_path}' must return a dict, got {type(after_results).__name__}"
        )

    return {"before": metric_results, "after": after_results, "_saved_to": output_path}
