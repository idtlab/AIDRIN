import logging
import math
import operator
import re

import numpy as np
import pandas as pd
from celery import Task, shared_task

from aidrin.file_handling.value_iterators import (
    iter_indexed_values,
    iter_targets,
    iter_value_blocks,
    mask_lookup,
)

logger = logging.getLogger(__name__)

COMPARISON_OPERATORS = {
    "<": operator.lt,
    "<=": operator.le,
    ">": operator.gt,
    ">=": operator.ge,
    "==": operator.eq,
    "!=": operator.ne,
}


def calculate_custom_outliers(
    file_info,
    rules,
    max_outliers=100,
    scan_limit=None,
    stop_after_outliers=False,
    max_export_rows=10000,
):
    """Flag values that fail custom valid-value rules over iterator targets.

    Parameters
    ----------
    file_info : tuple
        ``(file_path, file_name, file_type)`` describing the dataset to read.
    rules : list of dict
        Non-empty list of custom rule definitions using criteria tree syntax.
    max_outliers : int, default 100
        Maximum outlier preview items recorded per target.
    scan_limit : int, optional
        Optional maximum number of values scanned per target.
    stop_after_outliers : bool, default False
        Whether to stop scanning a target as soon as ``max_outliers`` hits are
        collected.
    max_export_rows : int, default 10000
        Maximum outlier rows retained per target for export.

    Returns
    -------
    dict
        ``{"Rule summaries": dict, "Outlier preview": dict,
        "Outlier export": dict}``, plus ``"HDF5 aggregates"`` and ``"Errors"``
        when applicable.

    Raises
    ------
    ValueError
        If ``rules`` or integer limit arguments fail validation.
    """
    validated = _validate_rules(rules)
    max_outliers = _validate_cap(max_outliers, 100, "max_outliers")
    scan_limit = _validate_optional_non_negative_int(scan_limit, "scan_limit")
    max_export_rows = _validate_cap(max_export_rows, 10000, "max_export_rows")
    stop_after_outliers = _coerce_bool(stop_after_outliers)
    targets = iter_targets(file_info)

    summaries = {}
    previews = {}
    exports = {}
    hdf5_aggregates = {}
    errors = []

    for rule in validated:
        matched_targets = _matching_targets(rule, targets)
        if not matched_targets:
            key = _unique_execution_key(rule, rule["target"], summaries)
            summaries[key] = _base_summary(rule, max_outliers, scan_limit, stop_after_outliers, max_export_rows)
            previews[key] = []
            exports[key] = []
            hdf5_aggregates[key] = _new_hdf5_aggregate_state()
            message = _target_not_found_message(rule)
            summaries[key]["errors"] = [message]
            errors.append({"rule_id": rule["id"], "target": rule["target"], "error": message})
            continue

        for target in matched_targets:
            execution_rule = dict(rule)
            execution_rule["target"] = target["name"]
            key = _unique_execution_key(rule, target["name"], summaries)
            summaries[key] = _base_summary(execution_rule, max_outliers, scan_limit, stop_after_outliers, max_export_rows)
            if rule["target_match"] == "regex":
                summaries[key]["target_match"] = "regex"
                summaries[key]["target_pattern"] = rule["target"]
            previews[key] = []
            exports[key] = []
            hdf5_aggregates[key] = _new_hdf5_aggregate_state()

            try:
                block_options = {"reference_targets": rule["reference_targets"]} if rule["reference_targets"] else {}
                for block in iter_value_blocks(file_info, target, **block_options):
                    should_stop = _apply_rule_to_block(
                        execution_rule,
                        block,
                        summaries[key],
                        previews[key],
                        exports[key],
                        hdf5_aggregates[key],
                        max_outliers,
                        max_export_rows,
                        scan_limit,
                        stop_after_outliers,
                    )
                    if should_stop:
                        break
            except Exception as exc:
                message = str(exc)
                summaries[key]["errors"] = [message]
                errors.append({"rule_id": rule["id"], "target": target["name"], "error": message})

            total = summaries[key]["total"]
            outlier_count = summaries[key]["outlier"]
            summaries[key]["outlier_rate"] = (outlier_count / total) if total else 0.0
            summaries[key]["truncated"] = outlier_count > len(previews[key])
            summaries[key]["export_truncated"] = outlier_count > len(exports[key])

    result = {
        "Rule summaries": summaries,
        "Outlier preview": previews,
        "Outlier export": exports,
    }
    hdf5_summary = _finalize_hdf5_aggregates(hdf5_aggregates)
    if hdf5_summary:
        result["HDF5 aggregates"] = hdf5_summary
    if errors:
        result["Errors"] = errors
    return result


@shared_task(bind=True, ignore_result=False)
def custom_outliers(
    self: Task,
    file_info,
    rules,
    max_outliers=100,
    scan_limit=None,
    stop_after_outliers=False,
    max_export_rows=10000,
):
    """Celery task wrapper around :func:`calculate_custom_outliers`.

    Parameters
    ----------
    file_info : tuple
        ``(file_path, file_name, file_type)`` describing the dataset to read.
    rules : list of dict
        Non-empty list of custom rule definitions using criteria tree syntax.
    max_outliers : int, default 100
        Maximum outlier preview items recorded per target.
    scan_limit : int, optional
        Optional maximum number of values scanned per target.
    stop_after_outliers : bool, default False
        Whether to stop scanning once ``max_outliers`` hits are collected.
    max_export_rows : int, default 10000
        Maximum outlier rows retained per target for export.

    Returns
    -------
    dict
        Custom outlier evaluation payload returned by
        :func:`calculate_custom_outliers`.

    Raises
    ------
    ValueError
        If ``rules`` or integer limit arguments fail validation.
    """
    return calculate_custom_outliers(
        file_info,
        rules,
        max_outliers=max_outliers,
        scan_limit=scan_limit,
        stop_after_outliers=stop_after_outliers,
        max_export_rows=max_export_rows,
    )


def _validate_cap(value, default, field):
    if value in (None, ""):
        return default
    try:
        normalized = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{field} must be an integer")
    if normalized < 0:
        raise ValueError(f"{field} must be non-negative")
    return normalized


def _validate_optional_non_negative_int(value, field):
    if value in (None, ""):
        return None
    try:
        normalized = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{field} must be an integer")
    if normalized < 0:
        raise ValueError(f"{field} must be non-negative")
    return normalized


def _coerce_bool(value):
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return bool(value)


def _validate_rules(rules):
    if not isinstance(rules, list) or not rules:
        raise ValueError("custom outlier rules must be a non-empty list")

    seen_ids = set()
    seen_keys = {}
    validated = []
    for index, raw_rule in enumerate(rules):
        if not isinstance(raw_rule, dict):
            raise ValueError(f"Rule {index} must be an object")

        rule_id = str(raw_rule.get("id", "")).strip()
        if not rule_id:
            raise ValueError("Each custom outlier rule requires a non-empty id")
        if rule_id in seen_ids:
            raise ValueError(f"Duplicate custom outlier rule id: {rule_id}")
        seen_ids.add(rule_id)
        rule_key = _internal_rule_key(rule_id)
        if rule_key in seen_keys:
            raise ValueError(
                "Custom outlier rule ids resolve to the same output key: "
                f"{seen_keys[rule_key]} and {rule_id}"
            )
        seen_keys[rule_key] = rule_id

        target = str(raw_rule.get("target", "")).strip()
        if not target:
            raise ValueError(f"Rule {rule_id} requires a target")
        target_type = str(raw_rule.get("target_type", "")).strip()
        if target_type not in {"column", "hdf5_dataset"}:
            raise ValueError(f"Rule {rule_id} has unsupported target_type: {target_type}")

        if "criteria_type" in raw_rule or any(
            field in raw_rule for field in ("min", "max", "pattern", "min_inclusive", "max_inclusive")
        ):
            raise ValueError(f"Rule {rule_id} must use criteria tree syntax")
        criteria = _validate_rule_criteria(raw_rule.get("criteria"), rule_id)
        reference_targets = sorted({node["other_target"] for node in _comparison_nodes(criteria)})
        if reference_targets and target_type != "column":
            raise ValueError(f"Rule {rule_id}: compare criteria support tabular columns only")

        target_match = str(raw_rule.get("target_match") or "exact").strip().lower()
        if target_match not in {"exact", "regex"}:
            raise ValueError(f"Rule {rule_id} has unsupported target_match: {target_match}")
        compiled_target_pattern = None
        if target_match == "regex":
            try:
                compiled_target_pattern = re.compile(target)
            except re.error as exc:
                raise ValueError(f"Rule {rule_id} has invalid target regex: {exc}")

        rule = {
            "id": rule_id,
            "name": str(raw_rule.get("name") or rule_id),
            "target": target,
            "target_type": target_type,
            "target_match": target_match,
            "criteria": criteria,
            "reference_targets": reference_targets,
            "allow_missing": bool(raw_rule.get("allow_missing", False)),
        }
        if compiled_target_pattern is not None:
            rule["_compiled_target_pattern"] = compiled_target_pattern

        validated.append(rule)
    return validated


def _validate_range_criteria(raw_rule, rule_id):
    has_min = raw_rule.get("min") is not None and raw_rule.get("min") != ""
    has_max = raw_rule.get("max") is not None and raw_rule.get("max") != ""
    if not has_min and not has_max:
        raise ValueError(f"Range rule {rule_id} requires min or max")

    criteria = {
        "type": "range",
        "min_inclusive": bool(raw_rule.get("min_inclusive", True)),
        "max_inclusive": bool(raw_rule.get("max_inclusive", True)),
    }
    if has_min:
        criteria["min"] = _coerce_bound(raw_rule.get("min"), rule_id, "min")
    if has_max:
        criteria["max"] = _coerce_bound(raw_rule.get("max"), rule_id, "max")
    return criteria


def _validate_regex_criteria(raw_rule, rule_id):
    pattern = raw_rule.get("pattern")
    if pattern is None:
        raise ValueError(f"Regex rule {rule_id} requires pattern")
    try:
        return {
            "type": "regex",
            "pattern": str(pattern),
            "_compiled_pattern": re.compile(str(pattern)),
        }
    except re.error as exc:
        raise ValueError(f"Regex rule {rule_id} has invalid pattern: {exc}")


def _validate_rule_criteria(raw_criteria, rule_id):
    if not isinstance(raw_criteria, dict):
        raise ValueError(f"Rule {rule_id} requires criteria")
    return _validate_criteria_node(raw_criteria, rule_id, "criteria")


def _validate_criteria_node(node, rule_id, path):
    if not isinstance(node, dict):
        raise ValueError(f"Compound rule {rule_id} has invalid {path}")

    op = str(node.get("op", "")).strip().lower()
    if op:
        if op in {"and", "or"}:
            children = node.get("conditions")
            if not isinstance(children, list) or not children:
                raise ValueError(f"Compound rule {rule_id} {path}.{op} requires conditions")
            return {
                "op": op,
                "conditions": [
                    _validate_criteria_node(child, rule_id, f"{path}.conditions[{i}]")
                    for i, child in enumerate(children)
                ],
            }
        if op == "not":
            child = node.get("condition")
            if child is None:
                children = node.get("conditions")
                if isinstance(children, list) and len(children) == 1:
                    child = children[0]
            if child is None:
                raise ValueError(f"Compound rule {rule_id} {path}.not requires condition")
            return {
                "op": "not",
                "condition": _validate_criteria_node(child, rule_id, f"{path}.condition"),
            }
        raise ValueError(f"Compound rule {rule_id} has unsupported operator: {op}")

    condition_type = str(node.get("type") or "").strip()
    if condition_type == "range":
        return _validate_range_criteria(node, rule_id)
    if condition_type == "regex":
        return _validate_regex_criteria(node, rule_id)
    if condition_type == "compare":
        comparison_operator = node.get("operator")
        if not isinstance(comparison_operator, str) or comparison_operator not in COMPARISON_OPERATORS:
            raise ValueError(f"Rule {rule_id} {path}.compare requires operator <, <=, >, >=, ==, or !=")
        other_target = node.get("other_target")
        if not isinstance(other_target, str) or not other_target.strip():
            raise ValueError(f"Rule {rule_id} {path}.compare requires a non-empty other_target column name")
        return {"type": "compare", "operator": comparison_operator, "other_target": other_target}
    raise ValueError(f"Compound rule {rule_id} has unsupported condition type: {condition_type}")


def _comparison_nodes(criteria):
    """Find comparison leaves, including those nested under boolean conditions."""
    if criteria.get("op") in {"and", "or"}:
        for child in criteria["conditions"]:
            yield from _comparison_nodes(child)
    elif criteria.get("op") == "not":
        yield from _comparison_nodes(criteria["condition"])
    elif criteria.get("type") == "compare":
        yield criteria


def _coerce_bound(value, rule_id, field):
    try:
        bound = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"Range rule {rule_id} has non-numeric {field}: {value}")
    if not math.isfinite(bound):
        raise ValueError(f"Range rule {rule_id} has non-finite {field}: {value}")
    return bound


def _matching_targets(rule, targets):
    candidates = [target for target in targets if target["target_type"] == rule["target_type"]]
    if rule["target_match"] == "exact":
        return [target for target in candidates if target["name"] == rule["target"]]
    return [target for target in candidates if rule["_compiled_target_pattern"].fullmatch(target["name"])]


def _target_not_found_message(rule):
    if rule["target_match"] == "regex":
        return (
            f"No targets matched regex: {rule['target']}. "
            "Check the pattern and target type against the Target list."
        )
    return (
        f"Target not found: {rule['target']}. "
        "Select an exact column or HDF5 dataset path from the Target list."
    )


def _unique_execution_key(rule, target_name, summaries):
    if rule["target_match"] == "exact":
        return _internal_rule_key(rule["id"])
    base = _internal_rule_key(f"{rule['id']}__{target_name}")
    key = base
    suffix = 2
    while key in summaries:
        key = f"{base}_{suffix}"
        suffix += 1
    return key


def _internal_rule_key(rule_id):
    key = re.sub(r"[^A-Za-z0-9_.-]+", "_", rule_id).strip("_")
    return key or "rule"


def _base_summary(rule, max_outliers, scan_limit, stop_after_outliers, max_export_rows):
    summary = {
        "id": rule["id"],
        "name": rule["name"],
        "target": rule["target"],
        "target_type": rule["target_type"],
        "total": 0,
        "valid": 0,
        "outlier": 0,
        "missing": 0,
        "outlier_rate": 0.0,
        "preview_limit": max_outliers,
        "scan_limit": scan_limit,
        "scan_stopped_early": False,
        "stop_after_outliers": stop_after_outliers,
        "export_limit": max_export_rows,
        "export_truncated": False,
        "truncated": False,
    }
    if rule["reference_targets"]:
        summary["reference_targets"] = rule["reference_targets"]
    return summary


def _apply_rule_to_block(
    rule,
    block,
    summary,
    preview,
    export_rows,
    hdf5_aggregates,
    max_outliers,
    max_export_rows,
    scan_limit,
    stop_after_outliers,
):
    values = block["values"]
    locate = block["locate"]
    is_missing = _build_missing_checker(block)

    for index_tuple, value in iter_indexed_values(values):
        if _scan_limit_reached(summary, scan_limit):
            return True
        summary["total"] += 1
        location = locate(index_tuple)
        reference_values = {name: series.iloc[index_tuple[0]] for name, series in block.get("references", {}).items()}
        missing = is_missing(index_tuple, value) or any(_is_scalar_missing(item) for item in reference_values.values())
        if missing:
            summary["missing"] += 1
            if rule["allow_missing"]:
                _record_hdf5_aggregate(rule, block, location, hdf5_aggregates, missing=True, outlier=False)
                summary["valid"] += 1
                continue
            _record_outlier(
                rule,
                block,
                value,
                "missing",
                _format_missing_flag(rule["target"], value, reference_values),
                location,
                summary,
                preview,
                export_rows,
                max_outliers,
                max_export_rows,
                hdf5_aggregates,
            )
            if _should_stop_after_outlier(summary, stop_after_outliers, max_outliers):
                return True
            continue

        reason, flag = _invalid_result(rule, value, reference_values)
        if reason is None:
            summary["valid"] += 1
            _record_hdf5_aggregate(rule, block, location, hdf5_aggregates, missing=False, outlier=False)
        else:
            _record_outlier(
                rule,
                block,
                value,
                reason,
                flag,
                location,
                summary,
                preview,
                export_rows,
                max_outliers,
                max_export_rows,
                hdf5_aggregates,
            )
            if _should_stop_after_outlier(summary, stop_after_outliers, max_outliers):
                return True
    return False


def _scan_limit_reached(summary, scan_limit):
    if scan_limit is None:
        return False
    reached = summary["total"] >= scan_limit
    if reached:
        summary["scan_stopped_early"] = True
    return reached


def _should_stop_after_outlier(summary, stop_after_outliers, max_outliers):
    if not stop_after_outliers or _is_unlimited(max_outliers):
        return False
    reached = summary["outlier"] >= max_outliers
    if reached:
        summary["scan_stopped_early"] = True
    return reached


def _build_missing_checker(block):
    if "missing_mask" in block:
        mask_at = mask_lookup(block["missing_mask"])
        return lambda idx, _value: mask_at(idx)
    return lambda _idx, value: _is_scalar_missing(value)


def _is_scalar_missing(value):
    missing = pd.isna(value)
    return bool(missing) if np.isscalar(missing) else False


def _invalid_result(rule, value, reference_values=None):
    reference_values = reference_values or {}
    if rule["reference_targets"]:
        # Unusable comparison operands must not become valid via OR or NOT.
        for name, item in [(rule["target"], value), *reference_values.items()]:
            if _coerce_comparison_number(item) is None:
                return "invalid_comparison", f"{name} is {_canonical_string(item)}, must be a finite number"
    return _criteria_invalid_result(rule["criteria"], value, reference_values, rule["target"])


def _criteria_invalid_result(criteria, value, reference_values=None, target="Value"):
    if criteria.get("op") == "and":
        for child in criteria["conditions"]:
            reason, flag = _criteria_invalid_result(child, value, reference_values, target)
            if reason is not None:
                return reason, flag
        return None, None
    if criteria.get("op") == "or":
        failures = []
        for child in criteria["conditions"]:
            reason, flag = _criteria_invalid_result(child, value, reference_values, target)
            if reason is None:
                return None, None
            failures.append((reason, flag))
        if len(failures) == 1:
            return failures[0]
        return "or_mismatch", f"{target} is {_canonical_string(value)}, matches none of the alternatives"
    if criteria.get("op") == "not":
        reason, _flag = _criteria_invalid_result(criteria["condition"], value, reference_values, target)
        if reason is None:
            return "not_mismatch", f"{target} is {_canonical_string(value)}, matches an excluded condition"
        return None, None

    if criteria["type"] == "range":
        number = _coerce_numeric_scalar(value)
        if number is None:
            return "non_numeric", f"{target} is {_canonical_string(value)}, must be a number"
        if "min" in criteria:
            if criteria["min_inclusive"]:
                if number < criteria["min"]:
                    return "below_min", _format_bound_flag("<", value, criteria["min"], target)
            elif number <= criteria["min"]:
                return "below_min", _format_bound_flag("<=", value, criteria["min"], target)
        if "max" in criteria:
            if criteria["max_inclusive"]:
                if number > criteria["max"]:
                    return "above_max", _format_bound_flag(">", value, criteria["max"], target)
            elif number >= criteria["max"]:
                return "above_max", _format_bound_flag(">=", value, criteria["max"], target)
        return None, None

    if criteria["type"] == "compare":
        other_value = reference_values[criteria["other_target"]]
        if COMPARISON_OPERATORS[criteria["operator"]](_coerce_comparison_number(value), _coerce_comparison_number(other_value)):
            return None, None
        descriptions = {
            "<": "must be less than",
            "<=": "exceeds",
            ">": "must be greater than",
            ">=": "below",
            "==": "must equal",
            "!=": "must differ from",
        }
        return "comparison_mismatch", (
            f"{target} is {_canonical_string(value)}, {descriptions[criteria['operator']]} "
            f"{criteria['other_target']} {_canonical_string(other_value)}"
        )

    text = _canonical_string(value)
    if criteria["_compiled_pattern"].fullmatch(text):
        return None, None
    return "regex_mismatch", f"{target} is {text!r}, does not match /{criteria.get('pattern', '')}/"


def _coerce_comparison_number(value):
    """Keep integer precision when comparing finite numeric operands."""
    if isinstance(value, (bool, np.bool_)):
        return None
    try:
        number = pd.to_numeric(value, errors="coerce")
        if np.isscalar(number) and np.isrealobj(number) and math.isfinite(number):
            return number.item() if isinstance(number, np.generic) else number
    except (TypeError, ValueError, OverflowError):
        pass
    return None


def _coerce_numeric_scalar(value):
    try:
        numeric = pd.to_numeric(value, errors="coerce")
    except (TypeError, ValueError):
        return None
    if not np.isscalar(numeric) or pd.isna(numeric):
        return None
    return float(numeric)


def _canonical_string(value):
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    if isinstance(value, np.generic):
        value = value.item()
    return str(value)


def _record_outlier(
    rule,
    block,
    value,
    reason,
    flag,
    location,
    summary,
    preview,
    export_rows,
    max_outliers,
    max_export_rows,
    hdf5_aggregates,
):
    summary["outlier"] += 1
    _record_hdf5_aggregate(rule, block, location, hdf5_aggregates, missing=(reason == "missing"), outlier=True)
    row = {
        "rule_id": rule["id"],
        "rule_name": rule["name"],
        "target": rule["target"],
        "target_type": rule["target_type"],
        "value": _json_scalar(value),
        "reason": reason,
        "flag": flag or _format_outlier_flag(rule, value, reason),
        "location": location,
    }
    if "references" in block:
        row["reference_values"] = {
            name: _json_scalar(series.iloc[location["row_index"]]) for name, series in block["references"].items()
        }
    if _is_unlimited(max_outliers) or len(preview) < max_outliers:
        preview.append(row)
    if _is_unlimited(max_export_rows) or len(export_rows) < max_export_rows:
        export_rows.append(row)


def _is_unlimited(limit):
    return limit == 0


def _format_missing_flag(target, value, reference_values):
    missing_targets = [name for name, item in [(target, value), *reference_values.items()] if _is_scalar_missing(item)]
    # A native dataset's missing mask can identify fill values not recognized by pandas.
    if not missing_targets:
        missing_targets = [target]
    names = ", ".join(missing_targets)
    verb = "is" if len(missing_targets) == 1 else "are"
    return f"{names} {verb} missing; this rule requires values"


def _format_outlier_flag(rule, value, reason):
    labels = {
        "missing": "A required value is missing",
        "non_numeric": "A numeric value is required",
        "regex_mismatch": "The value does not match the required pattern",
    }
    return labels.get(reason, "The value does not satisfy this rule")


def _format_bound_flag(operator, value, bound, target="Value"):
    descriptions = {
        "<": "below minimum",
        "<=": "must exceed minimum",
        ">": "exceeds maximum",
        ">=": "must be below maximum",
    }
    return f"{target} is {_canonical_string(value)}, {descriptions[operator]} {_format_compact_number(bound)}"


def _format_compact_number(value):
    try:
        return f"{float(value):g}"
    except (TypeError, ValueError):
        return str(value)


def _new_hdf5_aggregate_state():
    return {
        "by_leading_index": {},
        "by_chunk": {},
    }


def _record_hdf5_aggregate(rule, block, location, aggregate_state, missing, outlier):
    if rule["target_type"] != "hdf5_dataset":
        return
    index = location.get("index")
    if not isinstance(index, list) or len(index) <= 1:
        return

    leading_key = str(index[0])
    _update_hdf5_aggregate_bucket(
        aggregate_state["by_leading_index"],
        leading_key,
        label=f"index {index[0]}",
        location=location,
        missing=missing,
        outlier=outlier,
    )

    offset = block.get("offset")
    if offset:
        chunk_key = ",".join(str(i) for i in offset)
        _update_hdf5_aggregate_bucket(
            aggregate_state["by_chunk"],
            chunk_key,
            label=f"offset [{chunk_key}]",
            location=location,
            missing=missing,
            outlier=outlier,
        )


def _update_hdf5_aggregate_bucket(buckets, key, label, location, missing, outlier):
    bucket = buckets.setdefault(
        key,
        {
            "key": key,
            "label": label,
            "total": 0,
            "missing": 0,
            "outlier": 0,
            "first_outlier": None,
        },
    )
    bucket["total"] += 1
    if missing:
        bucket["missing"] += 1
    if outlier:
        bucket["outlier"] += 1
        if bucket["first_outlier"] is None:
            bucket["first_outlier"] = location


def _finalize_hdf5_aggregates(aggregate_states, limit=50):
    result = {}
    for key, state in aggregate_states.items():
        by_leading = _top_hdf5_aggregate_rows(state["by_leading_index"], limit)
        by_chunk = _top_hdf5_aggregate_rows(state["by_chunk"], limit)
        if by_leading or by_chunk:
            result[key] = {}
            if by_leading:
                result[key]["by_leading_index"] = by_leading
            if by_chunk:
                result[key]["by_chunk"] = by_chunk
    return result


def _top_hdf5_aggregate_rows(buckets, limit):
    rows = [row for row in buckets.values() if row["outlier"] or row["missing"]]
    rows.sort(key=lambda row: (-row["outlier"], -row["missing"], row["key"]))
    return rows[:limit]


def _json_scalar(value):
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, np.ndarray):
        return [_json_scalar(item) for item in value.tolist()]
    if isinstance(value, (list, tuple)):
        return [_json_scalar(item) for item in value]
    if _is_scalar_missing(value):
        return None
    return value
