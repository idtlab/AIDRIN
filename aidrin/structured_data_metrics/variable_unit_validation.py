"""Audit and resolve per-variable measurement-unit metadata without changing data."""

import hashlib
import json
import logging
import math
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional

import h5py
import pyarrow.parquet as pq
from celery import shared_task
from pint import UnitRegistry, pint_eval
from pint.errors import PintError
from pint.facets.nonmultiplicative.definitions import OffsetConverter
from pint.facets.plain import ScaleConverter
from pint.util import string_preprocessor

from aidrin.file_handling.file_parser import _unpack_file_info_extras
from aidrin.file_handling.hdf5_pickle_guard import open_hdf_store
from aidrin.file_handling.value_iterators import iter_targets
from aidrin.file_handling.readers.hdf5_reader import hdf5Reader


logger = logging.getLogger(__name__)

SIDECAR_FORMAT = "aidrin.variable-unit-metadata"
SIDECAR_VERSION = 1
SIDECAR_SCHEMA = "https://aidrin.readthedocs.io/en/latest/_static/variable-unit-metadata.schema.json"
UNIT_VOCABULARY = "pint"

_UNIT_REGISTRY = UnitRegistry()
_NAME_ANNOTATION = re.compile(
    r"^.+?\s*(?:\((?P<parenthesized>[^()]*)\)|\[(?P<bracketed>[^\[\]]*)\])\s*$"
)
_UNDERSCORE_EXPONENT = re.compile(r"^(?P<unit>.+?)(?P<exponent>\d+)$")
_READY_STATUSES = {"valid", "dimensionless", "not_applicable"}
_RESOLUTION_KINDS = {"unit", "dimensionless", "not_applicable", "unresolved"}
_RESOLUTION_SOURCES = {"detected", "user", "none"}
# Pint evaluates integer powers exactly before rejecting scaling factors, so
# ``10**10**8`` would hang the audit. Bound the input before Pint sees it.
_MAX_UNIT_LENGTH = 256
_MAX_UNIT_EXPONENT = 100
# Common "no unit" placeholders that Pint would otherwise accept (N/A parses
# as newton per ampere). Case-sensitive so real units such as nA still parse.
_UNIT_PLACEHOLDERS = {
    "N/A", "n/a", "NA", "na", "none", "None", "NONE", "null", "NULL",
    "nan", "NaN", "NAN", "-", "--", "?", "unknown", "Unknown", "UNKNOWN",
}

_UNIT_SUGGESTION_GROUPS = (
    {
        "quantity": "temperature",
        "variable_terms": ("temperature", "temp"),
        "units": (
            ("Celsius (°C)", "degree_Celsius"),
            ("Fahrenheit (°F)", "degree_Fahrenheit"),
            ("Kelvin (K)", "kelvin"),
        ),
    },
    {
        "quantity": "humidity",
        "variable_terms": ("humidity", "humid", "rh"),
        "units": (("Percent (%)", "percent"),),
    },
    {
        "quantity": "pressure",
        "variable_terms": ("pressure", "press", "barometric", "barometer"),
        "units": (
            ("Pascal (Pa)", "pascal"),
            ("Kilopascal (kPa)", "kilopascal"),
            ("Hectopascal (hPa)", "hectopascal"),
            ("Bar (bar)", "bar"),
            ("Pounds per square inch (psi)", "psi"),
            ("Atmosphere (atm)", "atmosphere"),
        ),
    },
    {
        "quantity": "length",
        "variable_terms": (
            "length",
            "distance",
            "height",
            "width",
            "depth",
            "radius",
            "diameter",
            "altitude",
            "elevation",
        ),
        "units": (
            ("Meter (m)", "meter"),
            ("Kilometer (km)", "kilometer"),
            ("Centimeter (cm)", "centimeter"),
            ("Millimeter (mm)", "millimeter"),
            ("Inch (in)", "inch"),
            ("Foot (ft)", "foot"),
            ("Mile (mi)", "mile"),
        ),
    },
    {
        "quantity": "time",
        "variable_terms": ("duration", "elapsed", "latency", "interval", "time"),
        "units": (
            ("Second (s)", "second"),
            ("Millisecond (ms)", "millisecond"),
            ("Microsecond (µs)", "microsecond"),
            ("Minute (min)", "minute"),
            ("Hour (h)", "hour"),
            ("Day (d)", "day"),
        ),
    },
    {
        "quantity": "mass",
        "variable_terms": ("mass", "weight"),
        "units": (
            ("Kilogram (kg)", "kilogram"),
            ("Gram (g)", "gram"),
            ("Milligram (mg)", "milligram"),
            ("Pound (lb)", "pound"),
        ),
    },
    {
        "quantity": "density",
        "variable_terms": ("density",),
        "units": (
            ("Kilograms per cubic meter (kg/m³)", "kilogram/meter**3"),
            ("Grams per cubic meter (g/m³)", "gram/meter**3"),
            ("Grams per cubic centimeter (g/cm³)", "gram/centimeter**3"),
            ("Kilograms per liter (kg/L)", "kilogram/liter"),
        ),
    },
    {
        "quantity": "speed",
        "variable_terms": ("speed", "velocity"),
        "units": (
            ("Meters per second (m/s)", "meter/second"),
            ("Kilometers per hour (km/h)", "kilometer/hour"),
            ("Miles per hour (mph)", "mile/hour"),
        ),
    },
    {
        "quantity": "acceleration",
        "variable_terms": ("acceleration", "accel"),
        "units": (
            ("Meters per second squared (m/s²)", "meter/second**2"),
            ("Standard gravity (g₀)", "standard_gravity"),
        ),
    },
    {
        "quantity": "volume",
        "variable_terms": ("volume", "capacity"),
        "units": (
            ("Liter (L)", "liter"),
            ("Milliliter (mL)", "milliliter"),
            ("Cubic meter (m³)", "meter**3"),
        ),
    },
    {
        "quantity": "energy",
        "variable_terms": ("energy",),
        "units": (
            ("Joule (J)", "joule"),
            ("Kilojoule (kJ)", "kilojoule"),
            ("Kilowatt-hour (kWh)", "kilowatt_hour"),
        ),
    },
    {
        "quantity": "power",
        "variable_terms": ("power",),
        "units": (("Watt (W)", "watt"), ("Kilowatt (kW)", "kilowatt")),
    },
    {
        "quantity": "frequency",
        "variable_terms": ("frequency", "freq"),
        "units": (("Hertz (Hz)", "hertz"),),
    },
    {
        "quantity": "voltage",
        "variable_terms": ("voltage",),
        "units": (("Volt (V)", "volt"),),
    },
    {
        "quantity": "current",
        "variable_terms": ("current", "amperage"),
        "units": (("Ampere (A)", "ampere"),),
    },
    {
        "quantity": "angle",
        "variable_terms": ("angle", "rotation", "bearing"),
        "units": (("Degree (°)", "degree"), ("Radian (rad)", "radian")),
    },
)


def unit_suggestion_catalog() -> List[Dict[str, Any]]:
    """Return curated, Pint-validated unit choices for editable clients."""
    return [
        {
            "quantity": group["quantity"],
            "variable_terms": list(group["variable_terms"]),
            "units": [
                {"label": label, "unit": unit}
                for label, unit in group["units"]
            ],
        }
        for group in _UNIT_SUGGESTION_GROUPS
    ]


def _decode_metadata(value: Any) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace").strip()
    return str(value).strip()


def _decode_underscore_unit(encoded: str) -> List[str]:
    """Return Pint expressions represented by a trailing underscore suffix."""
    candidates = [encoded]
    if encoded.count("_per_") == 1:
        numerator, denominator = encoded.split("_per_", 1)
        parts = []
        for value in (numerator, denominator):
            match = _UNDERSCORE_EXPONENT.fullmatch(value)
            parts.append(f"{match.group('unit')}^{match.group('exponent')}" if match else value)
        candidates.append(f"{parts[0]}/{parts[1]}")
    else:
        match = _UNDERSCORE_EXPONENT.fullmatch(encoded)
        if match:
            candidates.append(f"{match.group('unit')}^{match.group('exponent')}")
    return list(dict.fromkeys(candidates))


@lru_cache(maxsize=1)
def _curated_underscore_units() -> Dict[str, frozenset]:
    """Map simple unit spellings to matching variable-name terms."""
    spellings = {}
    for group in _UNIT_SUGGESTION_GROUPS:
        for _label, unit in group["units"]:
            normalized = _parse_unit(unit).get("normalized_unit")
            for spelling in (unit, normalized):
                if spelling:
                    spellings.setdefault(spelling, set()).update(group["variable_terms"])
    spellings.setdefault("g", set()).update(("acceleration", "accel"))
    return {spelling: frozenset(terms) for spelling, terms in spellings.items()}


def _matches_simple_underscore_unit(name: str, unit: str) -> bool:
    terms = _curated_underscore_units().get(unit, ())
    normalized_name = re.sub(r"([a-z])([A-Z])", r"\1 \2", name).lower()
    tokens = set(filter(None, re.split(r"[^a-z0-9]+", normalized_name)))
    return any(term.lower() in tokens for term in terms)


def _underscore_name_unit(name: str) -> Optional[str]:
    parts = name.split("_")
    for index in range(1, len(parts)):
        variable_name = "_".join(parts[:index])
        encoded = "_".join(parts[index:])
        for candidate in _decode_underscore_unit(encoded):
            is_explicit_expression = candidate != encoded
            if (
                _parse_unit(candidate)["status"] != "invalid"
                and (is_explicit_expression or _matches_simple_underscore_unit(variable_name, candidate))
            ):
                return candidate
    return None


def _name_unit(name: str) -> Optional[str]:
    match = _NAME_ANNOTATION.fullmatch(name)
    if match:
        unit = (match.group("parenthesized") or match.group("bracketed") or "").strip()
        if not unit:
            return None
        if match.group("bracketed") is not None and unit == "g":
            return "[g]"
        return unit
    return _underscore_name_unit(name)


def _candidate(source: str, unit: str) -> Dict[str, str]:
    return {"source": source, "unit": unit}


def _discover_parquet(file_path: str) -> List[Dict[str, Any]]:
    targets = []
    for field in pq.read_schema(file_path):
        metadata = field.metadata or {}
        candidates = []
        for key in (b"units", b"unit"):
            if key in metadata:
                candidates.append(_candidate(f"native:{key.decode()}", _decode_metadata(metadata[key])))
        annotation = _name_unit(field.name)
        if annotation is not None:
            candidates.append(_candidate("name", annotation))
        targets.append({
            "name": field.name,
            "dtype": str(field.type),
            "target_type": "column",
            "unit_candidates": candidates,
        })
    return targets


def _pandas_hdf_columns(file_path: str) -> List[Dict[str, Any]]:
    targets = []
    with open_hdf_store(file_path) as store:
        keys = store.keys()
        for key in keys:
            storer = store.get_storer(key)
            columns = []
            for _axis, labels in getattr(storer, "non_index_axes", []):
                columns.extend(str(label) for label in labels)
            for column in dict.fromkeys(columns):
                name = column if len(keys) == 1 else f"{key.lstrip('/')}:{column}"
                annotation = _name_unit(column)
                targets.append({
                    "name": name,
                    "dtype": "unknown",
                    "target_type": "column",
                    "unit_candidates": [] if annotation is None else [_candidate("name", annotation)],
                })
    return targets


def _discover_hdf5(file_info: tuple) -> List[Dict[str, Any]]:
    file_path = file_info[0]
    reader = hdf5Reader(file_path, logger)
    if reader._is_pandas_pytables_store():
        return _pandas_hdf_columns(file_path)

    selected = None
    selected_keys, _ = _unpack_file_info_extras(file_info)
    if selected_keys:
        selected = {str(value).lstrip("/") for value in selected_keys}

    targets = []
    with h5py.File(file_path, "r") as h5:
        def visit(name, obj):
            if not isinstance(obj, h5py.Dataset) or (selected is not None and name not in selected):
                return
            candidates = []
            for key in ("units", "unit"):
                if key in obj.attrs:
                    candidates.append(_candidate(f"native:{key}", _decode_metadata(obj.attrs[key])))
            path = f"/{name}"
            annotation = _name_unit(path)
            if annotation is not None:
                candidates.append(_candidate("name", annotation))
            targets.append({
                "name": path,
                "dtype": str(obj.dtype),
                "target_type": "hdf5_dataset",
                "unit_candidates": candidates,
            })

        h5.visititems(visit)
    return targets


def discover_variable_units(file_info: tuple) -> List[Dict[str, Any]]:
    """Discover logical variables and embedded unit declarations."""
    file_type = str(file_info[2] or "").lower()
    if file_type in {".h5", ".hdf5"}:
        return _discover_hdf5(file_info)
    if file_type == ".parquet":
        return _discover_parquet(file_info[0])

    targets = []
    for target in iter_targets(file_info):
        annotation = _name_unit(target["name"])
        targets.append({
            "name": target["name"],
            "dtype": target.get("dtype", "unknown"),
            "target_type": target.get("target_type", "column"),
            "unit_candidates": [] if annotation is None else [_candidate("name", annotation)],
        })
    return targets


def _schema_fingerprint(targets: List[Dict[str, Any]]) -> str:
    schema = [
        {
            "name": target["name"],
            "target_type": target.get("target_type", "column"),
            "dtype": target.get("dtype", "unknown"),
        }
        for target in targets
    ]
    encoded = json.dumps(schema, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return f"sha256:{hashlib.sha256(encoded).hexdigest()}"


class _UnitTooCostly(ValueError):
    pass


def _check_unit_cost(expression: str) -> None:
    """Dry-run Pint's parse tree with floats and reject oversized exponents."""
    if len(expression) > _MAX_UNIT_LENGTH:
        raise _UnitTooCostly(f"Unit is longer than {_MAX_UNIT_LENGTH} characters.")

    def power(base, exponent):
        if abs(exponent) > _MAX_UNIT_EXPONENT:
            raise _UnitTooCostly(f"Unit exponents must be at most {_MAX_UNIT_EXPONENT} in magnitude.")
        return base ** exponent

    def token_value(token):
        try:
            return float(token.string)
        except ValueError:
            return 1.0  # unit names only matter as operands here

    # Mirror pint.util.ParserHelper.from_string so the dry run sees the same tree.
    text = string_preprocessor(expression).replace("[", "__obra__").replace("]", "__cbra__")
    try:
        tree = pint_eval.build_eval_tree(pint_eval.tokenizer(text))
        tree.evaluate(token_value, {**pint_eval._BINARY_OPERATOR_MAP, "**": power})
    except _UnitTooCostly:
        raise
    except OverflowError:
        raise _UnitTooCostly("Unit expression evaluates to an out-of-range number.")
    except Exception:
        return  # malformed input: let Pint report the real syntax error


@lru_cache(maxsize=1)
def _astropy_units() -> Optional[Any]:
    """astropy.units when installed, else None. Optional extra: ``aidrin[astronomy]``."""
    try:
        from astropy import units as astropy_units
    except ImportError:
        return None
    return astropy_units


def _is_pint_unit(unit: Any) -> bool:
    """Whether a parsed unit came from Pint, so Pint-only helpers can stay confined."""
    return isinstance(unit, _UNIT_REGISTRY.Unit)


def _parse_unit_vounit(unit: str) -> Optional[Dict[str, Any]]:
    """Parse a unit Pint has no definition for using astropy's VOUnit vocabulary.

    IVOA VOUnit is what astronomical schemas declare -- Rubin's ``ivoa:unit``, FITS --
    and it carries units Pint does not define at all: jansky above all (``nJy`` is the
    single most common unit in Rubin's DP1 schema), plus magnitudes and ADU.

    Only the VOUnit parser is consulted, never astropy's free-form one: that one reads
    "Celsius degree" as degree times degree_Celsius, so it would rescue prose as a
    nonsense product rather than reject it.
    """
    units = _astropy_units()
    if units is None:
        return None
    try:
        parsed = units.Unit(unit, format="vounit")
    except Exception:
        return None
    return {
        "status": "valid",
        "original_unit": unit,
        "normalized_unit": parsed.to_string(),
        "dimensionality": str(parsed.physical_type),
        "message": "Unit is not defined by Pint but is recognized by astropy as VOUnit.",
        "_canonical_unit": unit,
        "_parsed": parsed,
    }


def _parse_unit(unit: str) -> Dict[str, Any]:
    original = unit
    stripped = unit.strip()
    if not stripped:
        return {
            "status": "missing",
            "original_unit": original,
            "normalized_unit": None,
            "dimensionality": None,
            "message": "Unit metadata is empty.",
        }
    if stripped in _UNIT_PLACEHOLDERS:
        return {
            "status": "ambiguous",
            "original_unit": original,
            "normalized_unit": None,
            "dimensionality": None,
            "message": f"'{stripped}' is a placeholder, not a unit. Mark the variable dimensionless or units not applicable, or add a unit.",
        }
    if stripped == "g":
        return {
            "status": "ambiguous",
            "original_unit": original,
            "normalized_unit": None,
            "dimensionality": None,
            "message": "Bare 'g' is ambiguous. Use 'gram' for mass or '[g]', 'g_0', or 'standard_gravity' for acceleration.",
        }
    if "//" in stripped:
        return {
            "status": "invalid",
            "original_unit": original,
            "normalized_unit": None,
            "dimensionality": None,
            "message": "Unit contains the unsupported floor-division operator '//'. Use '/' for division.",
        }

    # A trailing ``[g]`` name annotation explicitly means acceleration rather
    # than the ambiguous bare symbol ``g``. All other input goes directly to Pint.
    parse_value = "standard_gravity" if stripped == "[g]" else stripped
    try:
        _check_unit_cost(parse_value)
    except _UnitTooCostly as exc:
        return {
            "status": "invalid",
            "original_unit": original,
            "normalized_unit": None,
            "dimensionality": None,
            "message": str(exc),
        }
    try:
        parsed = _UNIT_REGISTRY.Unit(parse_value)
    except Exception as exc:
        # Pint has no definition for domain units such as nJy, mag, or adu.
        # This must stay below _check_unit_cost: "m**1000" is valid VOUnit, so a
        # fallback hoisted above the cost guard would accept it and defeat the guard.
        fallback = _parse_unit_vounit(parse_value)
        if fallback is not None:
            return fallback
        return {
            "status": "invalid",
            "original_unit": original,
            "normalized_unit": None,
            "dimensionality": None,
            "message": f"Unit is not recognized by Pint: {exc}",
        }

    status = "dimensionless" if parse_value == "1" else "valid"
    return {
        "status": status,
        "original_unit": original,
        "normalized_unit": format(parsed, "~"),
        "dimensionality": str(parsed.dimensionality),
        "message": "Dimensionless variable is explicitly declared with '1'." if status == "dimensionless" else "Unit is recognized by Pint.",
        "_canonical_unit": parse_value,
        "_parsed": parsed,
    }


def _units_equivalent(left: Dict[str, Any], right: Dict[str, Any]) -> bool:
    if left["status"] not in _READY_STATUSES or right["status"] not in _READY_STATUSES:
        return False
    if left["status"] == "not_applicable" or right["status"] == "not_applicable":
        return left["status"] == right["status"]
    return left.get("_parsed") == right.get("_parsed")


def _display_unit(parsed: Dict[str, Any], fallback: str) -> str:
    unit = parsed.get("_parsed")
    if unit is None:
        return fallback
    if not _is_pint_unit(unit):
        return parsed.get("normalized_unit") or fallback
    return format(unit, "~P")


def _has_affine_definition(unit: Any) -> bool:
    """Only known scale/offset converters can establish an affine formula.

    Inspect references too: a scale alias can depend on a logarithmic unit.
    Pint's definition map is private; keep that dependency confined here.
    """
    if not _is_pint_unit(unit):
        return False  # no conversion formula is derived across unit libraries
    pending = list(unit._units)
    seen = set()
    while pending:
        # References may use symbols or prefixes absent from the definition map.
        name = _UNIT_REGISTRY.get_name(pending.pop())
        if not name or name in seen:
            continue
        seen.add(name)
        definition = _UNIT_REGISTRY._units[name]
        # LogarithmicConverter inherits ScaleConverter, so isinstance is unsafe.
        if type(definition.converter) not in (ScaleConverter, OffsetConverter):
            return False
        if not definition.is_base:
            pending.extend(definition.reference)
    return True


def _conversion_detail(observed: Any, chosen: Any, observed_unit: str, resolved_unit: str) -> tuple[str, Optional[float], str]:
    """Describe a unit conversion, never converting dataset values."""
    unavailable = ("conversion", None, "conversion formula unavailable for these units")
    try:
        if not (_has_affine_definition(observed) and _has_affine_definition(chosen)):
            return unavailable
        source_scale, source_root = _UNIT_REGISTRY.get_root_units(observed, check_nonmult=False)
        target_scale, target_root = _UNIT_REGISTRY.get_root_units(chosen, check_nonmult=False)
        # Definition scales avoid subtracting two almost equal converted values
        # when an offset is large relative to the slope.
        slope = float(source_scale / target_scale)
        if source_root != target_root:
            # Roots such as radian, count, and dimensionless still convert 1:1.
            slope *= float(_UNIT_REGISTRY.Quantity(1, source_root).to(target_root).magnitude)
        offset = float(_UNIT_REGISTRY.Quantity(0, observed).to(chosen).magnitude)
    except (PintError, KeyError, ValueError, ArithmeticError):
        return unavailable
    if slope == 0 or not (math.isfinite(slope) and math.isfinite(offset)):
        return unavailable
    slope_text, offset_text = f"{slope:g}", f"{abs(offset):g}"
    # Mark rounded coefficients as approximate, especially reverse conversions.
    exact = math.isclose(slope, float(slope_text), rel_tol=1e-12, abs_tol=0) and math.isclose(
        abs(offset), float(offset_text), rel_tol=1e-12, abs_tol=0,
    )
    relation = "=" if exact else "≈"
    formula = f"{resolved_unit or 'dimensionless'} {relation} {observed_unit or 'dimensionless'} × {slope_text}"
    if offset != 0:
        formula += f" {'+' if offset > 0 else '-'} {offset_text}"
        return "offset", None, f"offset conversion: {formula}"
    return "scale", slope, f"{slope_text}× scale difference; {formula}"


def _override_mismatches(
    parsed_candidates: List[Any],
    chosen: Dict[str, Any],
    resolution: Dict[str, Any],
) -> List[Dict[str, Any]]:
    if resolution["kind"] != "not_applicable" and chosen["status"] not in _READY_STATUSES:
        return []
    mismatches = []
    for candidate, observed in parsed_candidates:
        if observed["status"] not in _READY_STATUSES or _units_equivalent(observed, chosen):
            continue
        observed_unit = _display_unit(observed, candidate["unit"])
        observed_label = observed_unit or "dimensionless"
        if resolution["kind"] == "not_applicable":
            mismatches.append({
                "kind": "classification",
                "source": candidate["source"],
                "observed_unit": observed_unit,
                "resolved_unit": None,
                "conversion_factor": None,
                "message": f"Unit mismatch: detected {observed_label}, overridden as not applicable.",
            })
            continue
        resolved_unit = _display_unit(chosen, resolution.get("unit", "1"))
        resolved_label = resolved_unit or "dimensionless"
        if observed.get("dimensionality") != chosen.get("dimensionality"):
            kind = "dimension"
            conversion_factor = None
            detail = "different dimensions"
        else:
            kind, conversion_factor, detail = _conversion_detail(
                observed["_parsed"], chosen["_parsed"], observed_unit, resolved_unit,
            )
        mismatches.append({
            "kind": kind,
            "source": candidate["source"],
            "observed_unit": observed_unit,
            "resolved_unit": resolved_unit,
            "conversion_factor": conversion_factor,
            "message": (
                f"Unit mismatch: detected {observed_label}, overridden with {resolved_label} "
                f"({detail}). Values were not converted."
            ),
        })
    return mismatches


def _public_observation(candidate: Dict[str, Any], parsed: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "source": candidate["source"],
        "unit": candidate["unit"],
        "normalized_unit": parsed.get("normalized_unit"),
        "dimensionality": parsed.get("dimensionality"),
        "status": parsed["status"],
        "message": parsed["message"],
    }


def _validate_resolution(name: str, resolution: Any) -> Dict[str, Any]:
    if not isinstance(resolution, dict):
        raise ValueError(f"Resolution for {name!r} must be an object")
    extra = set(resolution) - {"kind", "unit", "source"}
    if extra:
        raise ValueError(f"Resolution for {name!r} has unknown fields: {sorted(extra)}")
    kind = resolution.get("kind")
    source = resolution.get("source")
    if kind not in _RESOLUTION_KINDS:
        raise ValueError(f"Resolution kind for {name!r} must be one of {sorted(_RESOLUTION_KINDS)}")
    if source not in _RESOLUTION_SOURCES:
        raise ValueError(f"Resolution source for {name!r} must be one of {sorted(_RESOLUTION_SOURCES)}")
    if kind == "unresolved" and source != "none":
        raise ValueError(f"Unresolved resolution for {name!r} must use source 'none'")
    if kind != "unresolved" and source == "none":
        raise ValueError(f"Resolved metadata for {name!r} must use source 'detected' or 'user'")
    if kind == "not_applicable" and source != "user":
        raise ValueError(f"Not-applicable resolution for {name!r} must use source 'user'")
    unit = resolution.get("unit")
    if kind == "unit":
        if not isinstance(unit, str) or not unit.strip():
            raise ValueError(f"Unit resolution for {name!r} must contain a non-empty unit")
        stripped = unit.strip()
        parsed = _parse_unit(stripped)
        return {"kind": kind, "unit": parsed.get("_canonical_unit", stripped), "source": source}
    if kind == "dimensionless":
        if unit != "1":
            raise ValueError(f"Dimensionless resolution for {name!r} must use unit '1'")
        return {"kind": kind, "unit": "1", "source": source}
    if unit is not None:
        raise ValueError(f"Resolution kind {kind!r} for {name!r} must not contain a unit")
    return {"kind": kind, "source": source}


def _validate_sidecar(
    sidecar: Optional[Dict[str, Any]],
    targets: List[Dict[str, Any]],
) -> Dict[str, Dict[str, Any]]:
    if sidecar is None:
        return {}
    if not isinstance(sidecar, dict):
        raise ValueError("Variable-unit metadata must be a JSON object")
    required = {"$schema", "format", "version", "unit_vocabulary", "dataset", "variables", "summary"}
    if set(sidecar) != required:
        raise ValueError(f"Variable-unit metadata fields must be exactly {sorted(required)}")
    if sidecar["format"] != SIDECAR_FORMAT or sidecar["version"] != SIDECAR_VERSION:
        raise ValueError(f"Variable-unit metadata must use {SIDECAR_FORMAT!r} version {SIDECAR_VERSION}")
    if sidecar["$schema"] != SIDECAR_SCHEMA:
        raise ValueError(f"Variable-unit metadata must declare schema {SIDECAR_SCHEMA!r}")
    if sidecar["unit_vocabulary"] != UNIT_VOCABULARY:
        raise ValueError(f"unit_vocabulary must be {UNIT_VOCABULARY!r}")
    dataset = sidecar["dataset"]
    if not isinstance(dataset, dict) or set(dataset) != {"name", "file_type", "schema_fingerprint"}:
        raise ValueError("Variable-unit metadata dataset must contain name, file_type, and schema_fingerprint")
    if dataset["schema_fingerprint"] != _schema_fingerprint(targets):
        raise ValueError("Variable-unit metadata schema fingerprint does not match the dataset")
    if not isinstance(sidecar["variables"], list):
        raise ValueError("Variable-unit metadata variables must be an array")

    resolutions = {}
    for variable in sidecar["variables"]:
        if not isinstance(variable, dict):
            raise ValueError("Each variable-unit metadata entry must be an object")
        fields = {"name", "target_type", "dtype", "observed", "resolution", "finding"}
        if set(variable) != fields:
            raise ValueError(f"Variable-unit metadata entries must contain exactly {sorted(fields)}")
        name = variable.get("name")
        if not isinstance(name, str) or not name:
            raise ValueError("Variable-unit metadata names must be non-empty strings")
        if name in resolutions:
            raise ValueError(f"Duplicate variable-unit metadata entry: {name!r}")
        resolutions[name] = _validate_resolution(name, variable.get("resolution"))

    target_names = {target["name"] for target in targets}
    supplied_names = set(resolutions)
    if supplied_names != target_names:
        missing = sorted(target_names - supplied_names)
        unknown = sorted(supplied_names - target_names)
        raise ValueError(f"Variable-unit metadata variables do not match the dataset; missing={missing}, unknown={unknown}")
    return resolutions


def _detected_resolution(candidate: Dict[str, Any], parsed: Dict[str, Any]) -> Dict[str, Any]:
    kind = "dimensionless" if parsed["status"] == "dimensionless" else "unit"
    unit = parsed.get("_canonical_unit", candidate["unit"])
    return {"kind": kind, "unit": unit, "source": "detected"}


def _is_current_detected_resolution(
    resolution: Dict[str, Any],
    candidates: List[Dict[str, Any]],
) -> bool:
    if resolution.get("source") != "detected" or resolution.get("kind") not in {"unit", "dimensionless"}:
        return False
    return any(
        resolution["unit"] == _parse_unit(candidate["unit"]).get("_canonical_unit", candidate["unit"].strip())
        for candidate in candidates
    )


def _record_for_target(
    target: Dict[str, Any],
    supplied_resolution: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    # Empty unit attributes (common in HDF5/netCDF) declare nothing.
    candidates = [candidate for candidate in target.get("unit_candidates", []) if candidate["unit"].strip()]
    parsed_candidates = [(candidate, _parse_unit(candidate["unit"])) for candidate in candidates]
    observed = [_public_observation(candidate, parsed) for candidate, parsed in parsed_candidates]
    warnings = []
    override_mismatches = []
    explicit = supplied_resolution
    if explicit and explicit["kind"] == "unresolved":
        explicit = None
    if explicit and _is_current_detected_resolution(explicit, candidates):
        explicit = None

    if explicit is not None:
        if explicit["kind"] == "not_applicable":
            chosen = {
                "status": "not_applicable",
                "normalized_unit": None,
                "dimensionality": None,
                "message": "Variable is explicitly classified as not applicable.",
            }
            resolution = {"kind": "not_applicable", "source": "user"}
        else:
            unit = "1" if explicit["kind"] == "dimensionless" else explicit["unit"]
            chosen = _parse_unit(unit)
            kind = "dimensionless" if chosen["status"] == "dimensionless" else "unit"
            resolution = {"kind": kind, "unit": unit, "source": "user"}
        if candidates:
            warnings.append("User resolution overrides detected unit metadata.")
            override_mismatches = _override_mismatches(parsed_candidates, chosen, resolution)
    elif parsed_candidates:
        chosen_index = next(
            (index for index, item in enumerate(parsed_candidates) if item[0]["source"].startswith("native")),
            0,
        )
        chosen_candidate, chosen = parsed_candidates[chosen_index]
        comparisons = [item for index, item in enumerate(parsed_candidates) if index != chosen_index]
        if any(not _units_equivalent(chosen, other) for _candidate_item, other in comparisons):
            chosen = {
                "status": "conflicting",
                "normalized_unit": chosen.get("normalized_unit"),
                "dimensionality": chosen.get("dimensionality"),
                "message": "Detected unit declarations conflict; add a user resolution.",
            }
        resolution = _detected_resolution(chosen_candidate, chosen)
    else:
        chosen = {
            "status": "missing",
            "normalized_unit": None,
            "dimensionality": None,
            "message": "No unit metadata was detected. Add a unit, mark the variable dimensionless, or mark units not applicable.",
        }
        resolution = {"kind": "unresolved", "source": "none"}

    status = chosen["status"]
    return {
        "name": target["name"],
        "target_type": target.get("target_type", "column"),
        "dtype": target.get("dtype", "unknown"),
        "observed": observed,
        "resolution": resolution,
        "finding": {
            "status": status,
            "readiness": "ready" if status in _READY_STATUSES else "not_ready",
            "normalized_unit": chosen.get("normalized_unit"),
            "dimensionality": chosen.get("dimensionality"),
            "message": chosen["message"],
            "warnings": warnings,
            "override_mismatches": override_mismatches,
        },
    }


def _summarize(records: List[Dict[str, Any]]) -> Dict[str, Any]:
    counts = {
        "total": len(records),
        "valid": 0,
        "missing": 0,
        "invalid": 0,
        "ambiguous": 0,
        "conflicting": 0,
        "dimensionless": 0,
        "not_applicable": 0,
        "unit_mismatches": 0,
    }
    for record in records:
        counts[record["finding"]["status"]] += 1

    total = counts["total"]
    accounted = total - counts["missing"]
    ready = counts["valid"] + counts["dimensionless"] + counts["not_applicable"]
    applicable = total - counts["not_applicable"]
    valid_applicable = counts["valid"] + counts["dimensionless"]
    counts["unit_mismatches"] = sum(bool(record["finding"]["override_mismatches"]) for record in records)
    return {
        "counts": counts,
        "classification_coverage": None if total == 0 else accounted / total,
        "applicable_unit_coverage": None if total == 0 else (1.0 if applicable == 0 else valid_applicable / applicable),
        "metadata_validity": None if accounted == 0 else ready / accounted,
        "all_variables_ready": bool(total and ready == total),
    }


def calculate_variable_unit_validation(
    file_info: tuple,
    unit_metadata: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Return a complete, validated unit-metadata sidecar for a dataset."""
    targets = discover_variable_units(file_info)
    resolutions = _validate_sidecar(unit_metadata, targets)
    records = [_record_for_target(target, resolutions.get(target["name"])) for target in targets]
    return {
        "$schema": SIDECAR_SCHEMA,
        "format": SIDECAR_FORMAT,
        "version": SIDECAR_VERSION,
        "unit_vocabulary": UNIT_VOCABULARY,
        "dataset": {
            "name": str(file_info[1] or Path(file_info[0]).name),
            "file_type": str(file_info[2] or "").lower(),
            "schema_fingerprint": _schema_fingerprint(targets),
        },
        "variables": records,
        "summary": _summarize(records),
    }


@shared_task(ignore_result=False)
def variable_unit_validation(file_info: tuple, unit_metadata: Optional[Dict[str, Any]] = None):
    """Celery task wrapper for the variable-unit metadata audit."""
    return calculate_variable_unit_validation(file_info, unit_metadata)


__all__ = [
    "SIDECAR_FORMAT",
    "SIDECAR_SCHEMA",
    "SIDECAR_VERSION",
    "UNIT_VOCABULARY",
    "calculate_variable_unit_validation",
    "discover_variable_units",
    "unit_suggestion_catalog",
    "variable_unit_validation",
]
