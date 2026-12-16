"""Behavior boundaries for the shared collection pilot, using synthetic inputs."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import io
import json
from unittest.mock import patch

import pandas as pd
import pytest

from aidrin.file_handling.collection import CollectionMember, load_collection_config, make_collection_table
from aidrin.file_handling.file_parser import read_file, using_loaded_table
from aidrin.headless.api import METRIC_REGISTRY, run_collection_metrics


@pytest.fixture(autouse=True)
def no_source_sidecars(monkeypatch):
    monkeypatch.setenv("AIDRIN_FRAME_CACHE", "0")


def members(tmp_path, frames):
    selection = []
    for index, frame in enumerate(frames):
        path = tmp_path / f"{index}.parquet"
        frame.to_parquet(path, index=False)
        # Display names deliberately collide; identity and ordering cannot use them.
        selection.append(CollectionMember(str(index), str(path), "same.parquet"))
    return selection


def sequence_request(boundaries=True, **parameters):
    return {"name": "grouped_time_series", "source_columns": ["__aidrin_source_id"] if boundaries else [],
            "parameters": {"group_columns": ["__aidrin_source_id", "sensor"] if boundaries else ["sensor"],
                           "timestamp_column": "t", "expected_cadence": .01, **parameters}}


def test_independent_and_stacked_modes_and_explicit_sequence_boundaries(tmp_path):
    files = members(tmp_path, [pd.DataFrame({"sensor": ["A", "A"], "t": [0., .01]})] * 2)
    original = [Path(member.path).read_bytes() for member in files]
    independent = run_collection_metrics(files, [sequence_request(False)])
    assert len(independent["datasets"]) == 2
    assert all(not dataset["metrics"]["grouped_time_series"]["summary"]["finding_counts"] for dataset in independent["datasets"])
    default_request = sequence_request(False)
    del default_request["source_columns"]
    separated = run_collection_metrics(files, [default_request], "stacked")
    assert separated == run_collection_metrics(files, [sequence_request()], "stacked")
    for source_column in ("__aidrin_source_id", "__aidrin_source_row"):
        request = {**default_request, "source_columns": [source_column]}
        assert run_collection_metrics(files, [request], "stacked") == separated
    result = separated["datasets"][0]["metrics"]["grouped_time_series"]
    assert result["summary"]["group_count"] == 2
    assert result["summary"]["finding_counts"] == {}
    assert [group["group"]["__aidrin_source_id"] for group in result["groups"]] == ["0", "1"]
    continued = run_collection_metrics(files, [sequence_request(False)], "stacked")
    counts = continued["datasets"][0]["metrics"]["grouped_time_series"]["summary"]["finding_counts"]
    assert counts == {"duplicate_time": 2, "out_of_order": 1}
    assert [Path(member.path).read_bytes() for member in files] == original


def test_provenance_does_not_hide_duplicates_or_inflate_completeness(tmp_path):
    files = members(tmp_path, [pd.DataFrame({"sensor": ["A", "A"], "t": [0., .01], "value": [1., None]})] * 2)
    result = run_collection_metrics(files, [{"name": "duplicity"}, {"name": "completeness"}, sequence_request()], "stacked")
    dataset = result["datasets"][0]
    assert dataset["status"] == "ok"
    assert dataset["metrics"]["duplicity"]["Duplicity scores"]["Overall duplicity of the dataset"] == .5
    scores = dataset["metrics"]["completeness"]["Completeness scores"]
    assert set(scores) == {"sensor", "t", "value"}
    assert scores["value"] == .5
    assert dataset["sources"] == [
        {"id": "0", "name": "same.parquet", "start_row": 0, "row_count": 2},
        {"id": "1", "name": "same.parquet", "start_row": 2, "row_count": 2},
    ]


def test_selection_order_positions_and_large_integer_ticks_remain_exact(tmp_path):
    origin = 2**53
    files = members(tmp_path, [pd.DataFrame({"sensor": ["A", "A"], "t": [origin, origin + 1]}),
                               pd.DataFrame({"sensor": ["A", "A"], "t": [origin + 2, origin + 3]})])
    request = sequence_request(False, expected_cadence=1)
    result = run_collection_metrics(files[::-1], [request], "stacked")
    dataset = result["datasets"][0]
    assert [source["id"] for source in dataset["sources"]] == ["1", "0"]
    group = dataset["metrics"]["grouped_time_series"]["groups"][0]
    assert group["first_time"] == str(origin + 2)
    assert group["finding_counts"] == {"out_of_order": 1}
    assert group["findings"][0]["from_row_position"] == 1
    assert group["findings"][0]["to_row_position"] == 2


def test_stacking_aligns_column_order_but_refuses_name_and_dtype_mismatches(tmp_path):
    frames = [pd.DataFrame({"sensor": ["A"], "t": [0.]}), pd.DataFrame({"t": [.01], "sensor": ["A"]})]
    files = members(tmp_path, frames)
    assert run_collection_metrics(files, [sequence_request(False)], "stacked")["summary"]["datasets_with_errors"] == 0
    pd.DataFrame({"sensor": ["A"], "other": [.01]}).to_parquet(files[1].path)
    with pytest.raises(ValueError, match="same column names"):
        run_collection_metrics(files, [sequence_request()], "stacked")
    pd.DataFrame({"sensor": ["A"], "t": [1]}).to_parquet(files[1].path)
    with pytest.raises(ValueError, match="same parsed column dtypes"):
        run_collection_metrics(files, [sequence_request()], "stacked")


def test_input_failure_is_visible_and_does_not_silently_reduce_a_stack(tmp_path):
    files = members(tmp_path, [pd.DataFrame({"x": [1, 1]})])
    files.append(CollectionMember("missing", str(tmp_path / "missing.csv")))
    result = run_collection_metrics(files, [{"name": "duplicity"}])
    assert [dataset["status"] for dataset in result["datasets"]] == ["ok", "error"]
    assert result["summary"]["datasets_with_errors"] == 1
    assert "missing.csv" in result["datasets"][1]["errors"]["input"]
    with pytest.raises(ValueError, match="non-empty table"):
        run_collection_metrics(files, [{"name": "duplicity"}], "stacked")


def test_reserved_source_columns_and_duplicate_member_ids_are_rejected(tmp_path):
    files = members(tmp_path, [pd.DataFrame({"__aidrin_source_id": ["spoofed"], "x": [1]})])
    result = run_collection_metrics(files, [{"name": "duplicity"}])
    assert "reserved" in result["datasets"][0]["errors"]["input"]
    with pytest.raises(ValueError, match="unique"):
        run_collection_metrics(files * 2, [{"name": "duplicity"}])


def test_metric_failure_is_explicit_and_other_checks_continue(tmp_path):
    files = members(tmp_path, [pd.DataFrame({"sensor": ["A"], "t": [0.]})])
    result = run_collection_metrics(files, [sequence_request(timestamp_column="missing"), {"name": "duplicity"}])
    dataset = result["datasets"][0]
    assert dataset["status"] == "partial"
    assert "Columns not found" in dataset["errors"]["grouped_time_series"]
    assert "duplicity" in dataset["metrics"]


def test_new_tabular_metric_only_needs_registry_opt_in(tmp_path, monkeypatch):
    # This metric already exists but is outside the pilot. Opting in via its
    # registry contract must work without a new branch in the executor.
    monkeypatch.setitem(METRIC_REGISTRY["row_level_completeness"], "collection_modes", ("independent", "stacked"))
    files = members(tmp_path, [pd.DataFrame({"x": [1., None]})] * 2)
    result = run_collection_metrics(files, [{"name": "row_level_completeness", "parameters": {"required_columns": ["x"]}}], "stacked")
    assert result["datasets"][0]["metrics"]["row_level_completeness"]["Row-Level Completeness (%)"] == 50.


def test_loaded_table_reads_are_private_nested_and_context_local():
    frame = pd.DataFrame({"x": [1]})
    with using_loaded_table(frame) as outer:
        private = read_file(outer)
        private.loc[0, "x"] = 99
        assert read_file(outer).loc[0, "x"] == 1
        with using_loaded_table(pd.DataFrame({"x": [2]})) as inner:
            assert read_file(inner).loc[0, "x"] == 2
        assert read_file(outer).loc[0, "x"] == 1
    assert read_file(outer) is None or isinstance(read_file(outer), str)

    def read(value):
        with using_loaded_table(pd.DataFrame({"x": [value]})) as info:
            return read_file(info).loc[0, "x"]

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(read, [3, 4])) == [3, 4]


@pytest.mark.parametrize("metric_request", [
    {"name": "variable_unit_validation"},
    {"name": "duplicity", "parameters": {"loader": "untrusted.py:load"}},
    {"name": "duplicity", "source_columns": ["anything"]},
])
def test_unsupported_metric_and_input_overrides_fail_before_loading(tmp_path, metric_request):
    with pytest.raises(ValueError):
        run_collection_metrics([CollectionMember("missing", str(tmp_path / "missing"))], [metric_request])


def test_manifest_relative_paths_and_cli_report_actual_failures(tmp_path):
    path = tmp_path / "data.csv"
    path.write_text("sensor,t\nA,0.0\nA,0.01\n")
    config = {"files": [{"id": "a", "path": "data.csv"}], "mode": "stacked", "metrics": [sequence_request()]}
    manifest = tmp_path / "collection.json"
    manifest.write_text(json.dumps(config))
    assert load_collection_config(manifest)["files"][0].path == str(path)
    from aidrin.headless.cli import main

    output = io.StringIO()
    with patch("sys.argv", ["aidrin", "collection", str(manifest)]), patch("sys.stdout", output):
        main()
    result = json.loads(output.getvalue())
    assert result["datasets"][0]["metrics"]["grouped_time_series"]["parameters"]["expected_cadence"] == .01
    config["metrics"][0]["parameters"]["timestamp_column"] = "missing"
    manifest.write_text(json.dumps(config))
    with patch("sys.argv", ["aidrin", "collection", str(manifest)]), patch("sys.stdout", io.StringIO()), pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 1


def test_mcp_uses_the_same_collection_executor(tmp_path):
    pytest.importorskip("mcp")
    from aidrin.mcp.server import run_file_collection, list_collection_metrics

    files = members(tmp_path, [pd.DataFrame({"x": [1, 1]})])
    inputs = [{"id": member.id, "path": member.path} for member in files]
    result = json.loads(run_file_collection(inputs, [{"name": "duplicity"}]))
    assert result["datasets"][0]["metrics"]["duplicity"]["Duplicity scores"]["Overall duplicity of the dataset"] == .5
    assert "grouped_time_series" in json.loads(list_collection_metrics())["metrics"]


@pytest.mark.parametrize("columns", [("plot_id", "missing"), ("missing", "plot_id")])
def test_collection_preserves_plot_named_scores_and_emits_strict_json(tmp_path, columns):
    path = tmp_path / "scores.csv"
    pd.DataFrame({"plot_id": [0, 1, 2, 3, 100], "missing": [None] * 5}).to_csv(path, columns=list(columns), index=False)
    result = run_collection_metrics([CollectionMember("scores", str(path))], [
        {"name": "completeness"}, {"name": "outliers"},
    ])
    scores = result["datasets"][0]["metrics"]
    assert scores["completeness"]["Completeness scores"] == {"plot_id": 1.0, "missing": 0.0}
    assert scores["outliers"]["Outlier scores"]["plot_id"] == .2
    # An all-empty numerical column has no outlier score; it is listed separately.
    assert "missing" not in scores["outliers"]["Outlier scores"]
    assert scores["outliers"]["Columns without values"] == ["missing"]
    assert not any(key.endswith(" Visualization") for metric in scores.values() for key in metric)
    json.dumps(result, allow_nan=False)


def test_collection_supports_numeric_excel_headers(tmp_path):
    path = tmp_path / "wavelengths.xlsx"
    pd.DataFrame({450: [1, 2], 650: [1, None]}).to_excel(path, index=False)
    result = run_collection_metrics([CollectionMember("wavelengths", str(path))], [{"name": "completeness"}])
    assert result["datasets"][0]["metrics"]["completeness"]["Completeness scores"] == {"450": 1.0, "650": .5}


@pytest.mark.parametrize("name", ["completeness", "duplicity", "outliers"])
def test_measurement_metrics_reject_provenance_columns(tmp_path, name):
    files = members(tmp_path, [pd.DataFrame({"x": [1, 1]})])
    with pytest.raises(ValueError, match="does not support collection source columns"):
        run_collection_metrics(files, [{"name": name, "source_columns": ["__aidrin_source_id"]}], "stacked")



def test_collection_reuses_an_existing_frame_cache_without_creating_one(tmp_path, monkeypatch):
    from aidrin.file_handling.file_parser import _frame_cache_path

    monkeypatch.setenv("AIDRIN_FRAME_CACHE", "1")
    warm, cold = (tmp_path / name for name in ("warm.csv", "cold.csv"))
    for path in (warm, cold):
        path.write_text("x\n1\n1\n", encoding="utf-8")
    read_file((str(warm), warm.name, ".csv"))
    warm_cache = Path(_frame_cache_path(str(warm)))
    original = warm_cache.read_bytes()
    result = run_collection_metrics([CollectionMember(path.name, str(path)) for path in (warm, cold)], [{"name": "duplicity"}])
    assert result["summary"]["datasets_with_errors"] == 0
    assert warm_cache.read_bytes() == original
    assert not Path(_frame_cache_path(str(cold))).exists()


def test_stacked_duplicity_handles_nested_values_after_scalars(tmp_path):
    scalar, nested = (tmp_path / name for name in ("scalar.json", "nested.json"))
    scalar.write_text('[{"x":"a","n":1},{"x":2,"n":2}]', encoding="utf-8")
    nested.write_text('[{"x":[1,2],"n":1},{"x":[1,2],"n":1}]', encoding="utf-8")
    files = [CollectionMember(path.name, str(path)) for path in (scalar, nested)]
    for ordered in (files, files[::-1]):
        result = run_collection_metrics(ordered, [{"name": "duplicity"}], "stacked")["datasets"][0]
        assert result["status"] == "ok"
        assert result["metrics"]["duplicity"]["Duplicity scores"]["Overall duplicity of the dataset"] == .25


@pytest.mark.parametrize("csv_bytes", [b"x\n1\n", b"x\r\n1\r\n"])
def test_workspace_directory_size_is_unavailable_for_directory_stores(tmp_path, monkeypatch, csv_bytes):
    from aidrin.file_handling.workspace_summary import summarize_workspace_directory

    monkeypatch.setattr("aidrin.file_handling.workspace_summary.read_file", lambda *args, **kwargs: pd.DataFrame({"x": [1]}))
    (tmp_path / "records.zarr").mkdir()
    (tmp_path / "small.csv").write_bytes(csv_bytes)
    rows = summarize_workspace_directory(str(tmp_path), 2)["files"]
    assert "size" not in rows[0]["summary"]
    assert rows[0]["summary"]["records"] == 1
    assert rows[1]["summary"]["size"] == len(csv_bytes)


def test_stacked_duplicity_distinguishes_json_objects_from_arrays_of_pairs(tmp_path):
    mapping, array = (tmp_path / name for name in ("mapping.json", "array.json"))
    mapping.write_text('[{"payload":{"a":1},"n":42}]', encoding="utf-8")
    array.write_text('[{"payload":[["a",1]],"n":42}]', encoding="utf-8")
    files = [CollectionMember(path.name, str(path)) for path in (mapping, array)]
    for ordered in (files, files[::-1]):
        result = run_collection_metrics(ordered, [{"name": "duplicity"}], "stacked")["datasets"][0]
        assert result["metrics"]["duplicity"]["Duplicity scores"]["Overall duplicity of the dataset"] == 0


@pytest.mark.parametrize("cache", ["disabled", "cold", "warm"])
@pytest.mark.parametrize("duplicate", [False, True])
@pytest.mark.parametrize("first_id", [9007199254740992, 9007199254740993])
def test_stacked_csv_preserves_large_integers_missing_masks_and_real_duplicates(tmp_path, monkeypatch, cache, duplicate, first_id):
    from aidrin.file_handling.file_parser import _frame_cache_path

    monkeypatch.setenv("AIDRIN_FRAME_CACHE", "0" if cache == "disabled" else "1")
    second_id = 9007199254740993 if first_id == 9007199254740992 else 9007199254740992
    contents = [f"id,age,income\n{first_id},5,7\n,,8\n",
                f"id,age,income\n{second_id},5,7\n9,6,\n" + (f"{first_id},5,7\n" if duplicate else "")]
    files = []
    caches = {}
    for name, content in zip(("a", "b"), contents):
        path = tmp_path / f"{name}.csv"
        path.write_text(content, encoding="utf-8")
        files.append(CollectionMember(name, str(path)))
        if cache == "warm":
            # Seed a legacy rounded cache. The current reader skips caching
            # frames that need exact integer metadata for grouped audits.
            sidecar = Path(_frame_cache_path(str(path)))
            pd.read_csv(path).to_feather(sidecar)
            caches[sidecar] = sidecar.read_bytes()

    table = make_collection_table(files, [member.load(stacked=True) for member in files])
    expected = pd.DataFrame({
        "id": pd.array([first_id, None, second_id, 9] + ([first_id] if duplicate else []), dtype="Int64"),
        "age": pd.array([5, None, 5, 6] + ([5] if duplicate else []), dtype="Int64"),
        "income": pd.array([7, 8, 7, None] + ([7] if duplicate else []), dtype="Int64"),
    })
    pd.testing.assert_frame_equal(table.frame, expected)
    assert table.frame.isna().sum().to_dict() == {"id": 1, "age": 1, "income": 1}
    assert table.frame.duplicated().tolist() == [False] * 4 + ([True] if duplicate else [])

    # Exercise the public CLI and inspect JSON, not just the exit status.
    from aidrin.headless.cli import main

    manifest = tmp_path / "collection.json"
    manifest.write_text(json.dumps({"files": [{"id": f.id, "path": f.path} for f in files], "mode": "stacked",
                                    "metrics": [{"name": n} for n in ("completeness", "duplicity", "outliers")]}))
    output = io.StringIO()
    with patch("sys.argv", ["aidrin", "collection", str(manifest)]), patch("sys.stdout", output):
        main()
    dataset = json.loads(output.getvalue())["datasets"][0]
    assert dataset["status"] == "ok"
    assert dataset["sources"] == [
        {"id": "a", "name": "a.csv", "start_row": 0, "row_count": 2},
        {"id": "b", "name": "b.csv", "start_row": 2, "row_count": 2 + duplicate},
    ]
    expected_score = (3 + duplicate) / (4 + duplicate)
    assert dataset["metrics"]["completeness"]["Completeness scores"] == dict.fromkeys(expected.columns, expected_score)
    assert dataset["metrics"]["duplicity"]["Duplicity scores"]["Overall duplicity of the dataset"] == duplicate / (4 + duplicate)
    for sidecar, original in caches.items():
        assert sidecar.read_bytes() == original
    if cache != "warm":
        assert not list(tmp_path.glob("*.aidrin.feather"))
    assert [Path(f.path).read_text() for f in files] == contents


def test_stacked_csv_preserves_an_odd_large_integer_before_any_float_parse(tmp_path):
    path = tmp_path / "large.csv"
    path.write_text("id,other\n9007199254740993,1\n,2\n")
    member = CollectionMember("a", str(path))
    assert member.load(stacked=True)["id"].tolist() == [9007199254740993, pd.NA]
    # Independent mode and existing read_file callers retain their original parsing.
    ordinary = read_file((str(path), path.name, ".csv"))
    pd.testing.assert_frame_equal(member.load(), ordinary)
    assert ordinary["id"].dtype == "float64"


@pytest.mark.parametrize("values", [("1.25", "2.5"), ("0.1", "2.5e-1"), ("hello", "world")])
def test_stacked_csv_refuses_incompatible_types_with_valid_decimal_and_text_controls(tmp_path, values):
    files = []
    for name, value in zip(("a", "b"), values):
        path = tmp_path / f"{name}.csv"
        path.write_text(f"x,y\n{value},1\n,2\n")
        files.append(CollectionMember(name, str(path)))
    result = run_collection_metrics(files, [{"name": "completeness"}], "stacked")
    assert result["datasets"][0]["status"] == "ok"
    Path(files[1].path).write_text("x,y\n1,1\n,2\n")
    with pytest.raises(ValueError, match="same parsed column dtypes"):
        run_collection_metrics(files, [{"name": "completeness"}], "stacked")


def test_stacked_csv_rejects_a_decimal_column_that_rounds_integer_tokens(tmp_path):
    path = tmp_path / "lossy.csv"
    path.write_text("x,y\n9007199254740993,1\n1.5,2\n")
    with pytest.raises(ValueError, match="lose numeric precision"):
        run_collection_metrics([CollectionMember("a", str(path))], [{"name": "duplicity"}], "stacked")


def test_stacked_csv_does_not_change_unsigned_missing_masks(tmp_path):
    path = tmp_path / "unsigned.csv"
    path.write_text("x,y\n18446744073709551615,1\n,2\n")
    # The C parser may return strings including an empty string instead of NA.
    # Refuse this unsupported parse rather than silently report full completeness.
    with pytest.raises(ValueError, match="changed missing values"):
        run_collection_metrics([CollectionMember("a", str(path))], [{"name": "completeness"}], "stacked")


@pytest.mark.parametrize("suffix", [".parquet", ".xlsx", ".json"])
def test_stacked_csv_remains_compatible_with_other_numeric_table_formats(tmp_path, suffix):
    frame = pd.DataFrame({"id": [1, 2], "value": [1.25, 2.5], "label": ["hello", "world"]})
    csv = tmp_path / "a.csv"
    other = tmp_path / f"b{suffix}"
    frame.to_csv(csv, index=False)
    if suffix == ".parquet":
        frame.to_parquet(other, index=False)
    elif suffix == ".xlsx":
        frame.to_excel(other, index=False)
    else:
        frame.to_json(other, orient="records")
    result = run_collection_metrics([CollectionMember("a", str(csv)), CollectionMember("b", str(other))],
                                    [{"name": "duplicity"}], "stacked")
    assert result["datasets"][0]["status"] == "ok"
    assert result["datasets"][0]["metrics"]["duplicity"]["Duplicity scores"]["Overall duplicity of the dataset"] == .5


@pytest.mark.parametrize("suffix", [".0", "e0"])
def test_stacked_csv_cli_rejects_large_decimal_ids_that_would_become_false_duplicates(tmp_path, suffix):
    from aidrin.headless.cli import main

    (tmp_path / "a.csv").write_text(f"id,age,income\n9007199254740992{suffix},5,7\n,,8\n")
    (tmp_path / "b.csv").write_text(f"id,age,income\n9007199254740993{suffix},5,7\n9,6,\n")
    manifest = tmp_path / "collection.json"
    manifest.write_text(json.dumps({"files": [{"id": n, "path": f"{n}.csv"} for n in ("a", "b")], "mode": "stacked",
                                    "metrics": [{"name": "duplicity"}]}))
    errors = io.StringIO()
    with patch("sys.argv", ["aidrin", "collection", str(manifest)]), patch("sys.stderr", errors), pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 1
    assert "lose numeric precision" in errors.getvalue()


def test_stacked_csv_rejects_excess_decimal_precision_but_preserves_round_trip_decimals(tmp_path):
    path = tmp_path / "decimals.csv"
    path.write_text("x,y\n1.234567890123456789,1\n0.1,2\n")
    member = CollectionMember("a", str(path))
    with pytest.raises(ValueError, match="lose numeric precision"):
        member.load(stacked=True)
    path.write_text("x,y\n0.3066101993807091,1\n0.1,2\n")
    assert member.load(stacked=True)["x"].tolist() == [0.3066101993807091, 0.1]


@pytest.mark.parametrize("metric", ["completeness", "duplicity", "outliers"])
def test_stacked_csv_reads_excess_fractional_precision_as_doubles_for_non_grouped_metrics(tmp_path, metric):
    # Excess fractional digits, as written by %.17g or numpy.savetxt, parse
    # to the nearest double exactly as the single-file reader does.
    (tmp_path / "a.csv").write_text("v,w\n3.141592653589793238,1\n1.000000000000000056e-01,2\n")
    (tmp_path / "b.csv").write_text("v,w\n0.5,3\n,4\n")
    files = [CollectionMember(name, str(tmp_path / f"{name}.csv")) for name in ("a", "b")]
    result = run_collection_metrics(files, [{"name": metric}], "stacked")
    assert result["datasets"][0]["status"] == "ok", result["datasets"][0]["errors"]


def test_stacked_csv_keeps_strict_precision_when_grouped_time_series_is_requested(tmp_path):
    path = tmp_path / "a.csv"
    path.write_text("sensor,time\nA,0.10000000000000001\nA,0.2\n")
    request = {"name": "grouped_time_series", "parameters": {"group_columns": ["sensor"], "timestamp_column": "time",
                                                             "expected_cadence": 0.1}}
    for metrics in ([request], [request, {"name": "completeness"}]):
        with pytest.raises(ValueError, match="lose numeric precision"):
            run_collection_metrics([CollectionMember("a", str(path))], metrics, "stacked")


def test_numeric_dtype_compatibility_does_not_erase_other_extension_metadata(tmp_path):
    import pyarrow as pa

    frames = [pd.DataFrame({"time": pd.array([pd.Timestamp("2026-01-01", tz=zone)],
                                           dtype=pd.ArrowDtype(pa.timestamp("ns", tz=zone)))})
              for zone in ("UTC", "America/New_York")]
    files = members(tmp_path, frames)
    with pytest.raises(ValueError, match="same parsed column dtypes"):
        run_collection_metrics(files, [{"name": "duplicity"}], "stacked")


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("observed", ["1.25", "9007199254740993"])
def test_stacked_numeric_column_can_be_wholly_missing_in_one_member(tmp_path, reverse, observed):
    (tmp_path / "a.csv").write_text(f"x,y\n{observed},1\n,2\n")
    (tmp_path / "b.csv").write_text("x,y\n,3\n,4\n")
    files = [CollectionMember(name, str(tmp_path / f"{name}.csv")) for name in ("a", "b")]
    if reverse:
        files.reverse()
    originals = [member.load(stacked=True) for member in files]
    snapshots = [frame.copy(deep=True) for frame in originals]
    table = make_collection_table(files, originals)
    assert len(table.frame) == 4
    assert table.frame["x"].isna().tolist() == ([True, True, False, True] if reverse else [False, True, True, True])
    assert table.frame["x"].dropna().tolist() == [float(observed) if "." in observed else int(observed)]
    for original, snapshot in zip(originals, snapshots):
        pd.testing.assert_frame_equal(original, snapshot)
    result = run_collection_metrics(files, [{"name": "completeness"}, {"name": "duplicity"}, {"name": "outliers"}], "stacked")
    dataset = result["datasets"][0]
    assert dataset["status"] == "ok"
    assert dataset["metrics"]["completeness"]["Completeness scores"] == {"x": .25, "y": 1.}
    assert [s["start_row"] for s in dataset["sources"]] == [0, 2]


@pytest.mark.parametrize("reverse", [False, True])
def test_stacked_text_column_can_be_wholly_missing_in_one_member(tmp_path, reverse):
    # An all-blank CSV column parses as numeric; it must still stack with text in another file.
    (tmp_path / "a.csv").write_text("x,note\n1,\n2,\n")
    (tmp_path / "b.csv").write_text("x,note\n3,hi\n4,hi\n")
    files = [CollectionMember(name, str(tmp_path / f"{name}.csv")) for name in ("a", "b")]
    if reverse:
        files.reverse()
    result = run_collection_metrics(files, [{"name": "completeness"}, {"name": "duplicity"}], "stacked")
    dataset = result["datasets"][0]
    assert dataset["status"] == "ok"
    assert dataset["metrics"]["completeness"]["Completeness scores"] == {"x": 1., "note": .5}
    assert dataset["metrics"]["duplicity"]["Duplicity scores"]["Overall duplicity of the dataset"] == 0.
    table = make_collection_table(files, [member.load(stacked=True) for member in files])
    assert table.frame["note"].dropna().tolist() == ["hi", "hi"]


def test_stacked_csv_and_excel_text_missing_values_keep_duplicate_identity(tmp_path):
    csv = tmp_path / "a.csv"
    excel = tmp_path / "b.xlsx"
    csv.write_text('x\nhello\n""\nworld\n')
    pd.DataFrame({"x": ["hello", None, "world"]}).to_excel(excel, index=False)
    files = [CollectionMember("a", str(csv)), CollectionMember("b", str(excel))]
    for ordered in (files, files[::-1]):
        result = run_collection_metrics(ordered, [{"name": "duplicity"}, {"name": "completeness"}], "stacked")
        dataset = result["datasets"][0]
        assert dataset["status"] == "ok"
        assert dataset["metrics"]["duplicity"]["Duplicity scores"]["Overall duplicity of the dataset"] == .5
        assert dataset["metrics"]["completeness"]["Completeness scores"] == {"x": pytest.approx(2 / 3)}


@pytest.mark.parametrize("config, message", [
    ({"name": "run", "files": [{"id": "a", "path": "data.csv"}], "metrics": [{"name": "duplicity"}]}, "does not accept: name"),
    ({"files": [{"id": "a", "path": "data.csv"}], "modes": "stacked", "metrics": [{"name": "duplicity"}]}, "does not accept: modes"),
    ({"files": [{"id": "a", "path": "data.csv"}]}, "must include metrics"),
])
def test_collection_config_rejects_unknown_and_missing_keys(tmp_path, config, message):
    manifest = tmp_path / "collection.json"
    manifest.write_text(json.dumps(config))
    with pytest.raises(ValueError, match=message):
        load_collection_config(manifest)
