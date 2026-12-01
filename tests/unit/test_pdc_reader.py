"""Unit tests for the PDC (.pdc descriptor) reader.

Fakes stand in for PDCpy and the PDC server, so these run without either.
"""

import json
import logging
import os
import socket
import sys
import tempfile
import types
import unittest
from unittest import mock

import numpy as np
import pandas as pd
import pytest

from aidrin.file_handling import file_parser
from aidrin.file_handling.file_parser import READER_MAP, ReaderReturnedNone, read_file
from aidrin.file_handling.readers import pdc_reader
from aidrin.file_handling.readers.pdc_reader import PDCError, load_descriptor, pdcReader

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="PDC does not support Windows")

_log = logging.getLogger("test")


class FakeClient:
    """Stands in for PDCClient: objects maps name -> array, or (array, None) for a type PDCpy cannot read."""

    def __init__(self, objects, containers=("cont",)):
        self.objects = objects
        self.containers = set(containers)
        self.reads = []
        self.block_reads = []

    def check_container(self, name):
        if name not in self.containers:
            raise PDCError(f"PDC container '{name}' not found.")

    def _lookup(self, name):
        if name not in self.objects:
            raise PDCError(f"PDC object '{name}' not found.")
        value = self.objects[name]
        return (value, value.dtype) if isinstance(value, np.ndarray) else value

    def describe(self, name):
        arr, dtype = self._lookup(name)
        return tuple(arr.shape), dtype

    def read(self, name):
        arr, dtype = self._lookup(name)
        if dtype is None:
            raise PDCError(f"PDC object '{name}' has a data type PDCpy cannot read: unimplemented type")
        self.reads.append(name)
        return arr

    def read_blocks(self, names, blocks):
        out = {}
        for name in names:
            arr, dtype = self._lookup(name)
            if dtype is None:
                raise PDCError(f"PDC object '{name}' has a data type PDCpy cannot read: unimplemented type")
            self.block_reads.append((name, tuple(blocks)))
            out[name] = np.concatenate([arr[start:stop] for start, stop in blocks])
        return out


def _write_descriptor(spec, directory=None) -> str:
    fd, path = tempfile.mkstemp(suffix=".pdc", dir=directory)
    with os.fdopen(fd, "w") as fh:
        if isinstance(spec, str):
            fh.write(spec)
        else:
            json.dump(spec, fh)
    return path


def _objects():
    n = 6
    return {
        "age": np.arange(20, 20 + n, dtype=np.int32),
        "income": np.linspace(1000.0, 2000.0, n),
        "score": (np.arange(n) / 2.0).astype(np.float32),
        "grid": np.arange(n * 3, dtype=float).reshape(n, 3),
        "cube": np.zeros((2, 2, 2)),
        "short": np.arange(3, dtype=np.int32),
        "flags": (np.zeros(n), None),
    }


class TestLoadDescriptor(unittest.TestCase):
    def _path(self, spec):
        path = _write_descriptor(spec)
        self.addCleanup(os.remove, path)
        return path

    def test_minimal(self):
        spec = load_descriptor(self._path({"objects": ["a", "b"]}))
        self.assertEqual(spec, {"objects": ["a", "b"], "container": None, "pdc_tmpdir": None, "sample": None})

    def test_relative_tmpdir_resolves_against_descriptor(self):
        path = self._path({"objects": ["a"], "pdc_tmpdir": "pdc_tmp"})
        spec = load_descriptor(path)
        self.assertEqual(spec["pdc_tmpdir"], os.path.join(os.path.dirname(path), "pdc_tmp"))

    def test_absolute_tmpdir_kept(self):
        spec = load_descriptor(self._path({"objects": ["a"], "pdc_tmpdir": "/scratch/pdc_tmp"}))
        self.assertEqual(spec["pdc_tmpdir"], "/scratch/pdc_tmp")

    def test_rejects_bad_descriptors(self):
        bad = [
            "not json",
            [],
            {},
            {"objects": []},
            {"objects": "age"},
            {"objects": ["age", ""]},
            {"objects": ["age", "age"]},
            {"objects": ["age"], "container": ""},
            {"objects": ["age"], "pdc_tmpdir": 3},
        ]
        for spec in bad:
            with self.subTest(spec=spec):
                with self.assertRaises(PDCError):
                    load_descriptor(self._path(spec))


class TestPdcReader(unittest.TestCase):
    def setUp(self):
        self.client = FakeClient(_objects())

    def _reader(self, objects, selected_keys=None, **extra):
        path = _write_descriptor({"objects": objects, **extra})
        self.addCleanup(os.remove, path)
        return pdcReader(path, _log, selected_keys=selected_keys, client=self.client)

    def test_equal_length_1d_objects_become_columns(self):
        df = self._reader(["age", "income", "score"]).read()
        self.assertEqual(list(df.columns), ["age", "income", "score"])
        self.assertEqual(len(df), 6)
        self.assertEqual(df["age"].dtype, np.int32)
        self.assertEqual(df["score"].dtype, np.float32)
        np.testing.assert_allclose(df["income"], np.linspace(1000.0, 2000.0, 6))

    def test_single_2d_object_splits_into_columns(self):
        df = self._reader(["grid"]).read()
        self.assertEqual(list(df.columns), ["grid_0", "grid_1", "grid_2"])
        self.assertEqual(df.shape, (6, 3))
        self.assertEqual(df.iloc[1].tolist(), [3.0, 4.0, 5.0])

    def test_selected_keys_subset(self):
        df = self._reader(["age", "income", "grid"], selected_keys="income, age").read()
        self.assertEqual(list(df.columns), ["income", "age"])
        self.assertNotIn("grid", self.client.reads)

    def test_selected_keys_must_be_in_descriptor(self):
        with self.assertRaisesRegex(PDCError, "not listed in the PDC descriptor: secret"):
            self._reader(["age"], selected_keys=["secret"]).read()

    def test_repeated_selected_keys_are_refused(self):
        for keys, repeated in (("grid,grid", "grid"), (["age", "income", "age"], "age")):
            with self.subTest(keys=keys):
                with self.assertRaisesRegex(PDCError, f"more than once: {repeated}$"):
                    self._reader(["age", "income", "grid"], selected_keys=keys).read()
        self.assertEqual(self.client.reads, [])

    def test_incompatible_objects_are_refused_before_reading(self):
        for objects in (["age", "short"], ["age", "grid"], ["cube"]):
            with self.subTest(objects=objects):
                self.client.reads.clear()
                with self.assertRaisesRegex(ReaderReturnedNone, "cannot form one table"):
                    self._reader(objects).read()
                self.assertEqual(self.client.reads, [])

    def test_missing_object_raises(self):
        with self.assertRaisesRegex(PDCError, "'nope' not found"):
            self._reader(["age", "nope"]).read()

    def test_unsupported_type_raises(self):
        with self.assertRaisesRegex(PDCError, "data type PDCpy cannot read"):
            self._reader(["flags"]).read()

    def test_inventory_layouts(self):
        cases = {
            ("age",): "single_dataset",
            ("age", "income", "score"): "legacy",
            ("age", "short"): "multi_dataset",
            ("age", "grid"): "multi_dataset",
        }
        for objects, layout in cases.items():
            with self.subTest(objects=objects):
                inv = self._reader(list(objects)).inventory()
                self.assertEqual(inv["type"], layout)
                self.assertEqual([d["path"] for d in inv["datasets"]], list(objects))

    def test_inventory_reports_shape_and_dtype(self):
        inv = self._reader(["grid", "flags"]).inventory()
        grid, flags = inv["datasets"]
        self.assertEqual((grid["shape"], grid["ndim"], grid["dtype"], grid["size"]), ((6, 3), 2, "float64", 18))
        self.assertEqual(flags["dtype"], "unsupported")
        self.assertEqual(self.client.reads, [])

    def test_parse_lists_descriptor_objects(self):
        self.assertEqual(self._reader(["age", "grid"]).parse(), ["age", "grid"])


class TestReadFileIntegration(unittest.TestCase):
    """The reader as wired into file_parser.read_file()."""

    def setUp(self):
        self.client = FakeClient(_objects())
        patcher = mock.patch.object(pdc_reader.PDCClient, "get", return_value=self.client)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.path = _write_descriptor({"objects": ["age", "income"], "container": "cont"})
        self.addCleanup(os.remove, self.path)

    def test_registered(self):
        self.assertIs(READER_MAP[".pdc"], pdcReader)
        self.assertIn(".pdc", file_parser._SELECTION_FILE_TYPES)
        self.assertNotIn(".pdc", [t for t, _ in file_parser.SUPPORTED_FILE_TYPES])

    def test_read_file_returns_frame(self):
        df = read_file((self.path, "data.pdc", ".pdc"))
        self.assertIsInstance(df, pd.DataFrame)
        self.assertEqual(list(df.columns), ["age", "income"])

    def test_read_file_passes_selected_keys(self):
        df = read_file((self.path, "data.pdc", ".pdc", ["income"]))
        self.assertEqual(list(df.columns), ["income"])

    def test_read_file_columns_argument(self):
        df = read_file((self.path, "data.pdc", ".pdc"), columns=["age"])
        self.assertEqual(list(df.columns), ["age"])

    def test_pdc_errors_reach_the_caller(self):
        self.client.containers = set()
        with self.assertRaisesRegex(PDCError, "container 'cont' not found"):
            read_file((self.path, "data.pdc", ".pdc"))

    def test_not_cached(self):
        read_file((self.path, "data.pdc", ".pdc"))
        prefix = os.path.basename(self.path) + "."
        sidecars = [f for f in os.listdir(os.path.dirname(self.path)) if f.startswith(prefix)]
        self.assertEqual(sidecars, [])


class TestProjectObjects(unittest.TestCase):
    def setUp(self):
        self.path = _write_descriptor({"objects": ["age", "income", "score"]})
        self.addCleanup(os.remove, self.path)

    def test_returns_named_objects_in_descriptor_order(self):
        self.assertEqual(pdc_reader.project_objects(self.path, ["score", "age", "age"]), ["age", "score"])

    def test_no_projection_when_a_column_is_not_an_object(self):
        self.assertIsNone(pdc_reader.project_objects(self.path, ["age", "grid_0"]))

    def test_no_projection_without_columns(self):
        self.assertIsNone(pdc_reader.project_objects(self.path, []))
        self.assertIsNone(pdc_reader.project_objects(self.path, None))

    def test_no_projection_for_unreadable_descriptor(self):
        bad = _write_descriptor("not json")
        self.addCleanup(os.remove, bad)
        self.assertIsNone(pdc_reader.project_objects(bad, ["age"]))
        self.assertIsNone(pdc_reader.project_objects(bad + ".missing", ["age"]))


class TestReadSession(unittest.TestCase):
    def setUp(self):
        self.client = FakeClient(_objects())
        patcher = mock.patch.object(pdc_reader.PDCClient, "get", return_value=self.client)
        patcher.start()
        self.addCleanup(patcher.stop)
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("AIDRIN_FRAME_CACHE", None)
        self.path = _write_descriptor({"objects": ["age", "income"]})
        self.addCleanup(os.remove, self.path)
        self.info = (self.path, "data.pdc", ".pdc")

    def test_without_session_every_read_hits_the_server(self):
        read_file(self.info)
        read_file(self.info)
        self.assertEqual(self.client.reads, ["age", "income", "age", "income"])

    def test_session_reads_each_object_once(self):
        with pdc_reader.pdc_read_session():
            read_file(self.info)
            read_file((self.path, "data.pdc", ".pdc", ["income"]))
            df = read_file(self.info)
        self.assertEqual(self.client.reads, ["age", "income"])
        self.assertEqual(list(df.columns), ["age", "income"])

    def test_nested_session_shares_the_outer_cache(self):
        with pdc_reader.pdc_read_session():
            read_file(self.info)
            with pdc_reader.pdc_read_session():
                read_file(self.info)
        self.assertEqual(self.client.reads, ["age", "income"])

    def test_cache_is_dropped_when_the_session_ends(self):
        with pdc_reader.pdc_read_session():
            read_file(self.info)
        read_file(self.info)
        self.assertEqual(self.client.reads, ["age", "income", "age", "income"])

    def test_frame_cache_switch_turns_it_off(self):
        os.environ["AIDRIN_FRAME_CACHE"] = "0"
        with pdc_reader.pdc_read_session():
            read_file(self.info)
            read_file(self.info)
        self.assertEqual(len(self.client.reads), 4)

    def test_editing_a_frame_does_not_change_the_next_read(self):
        for objects in (["age", "income"], ["grid"]):
            with self.subTest(objects=objects):
                path = _write_descriptor({"objects": objects})
                self.addCleanup(os.remove, path)
                info = (path, "data.pdc", ".pdc")
                with pdc_reader.pdc_read_session():
                    first = read_file(info)
                    expected = first.copy()
                    first.iloc[0, 0] = -1
                    pd.testing.assert_frame_equal(read_file(info), expected)


class TestHeadlessProjection(unittest.TestCase):
    """run_metric/run_data_quality read only the PDC objects a metric needs, once per run."""

    def setUp(self):
        from aidrin.headless import api

        self.api = api
        self.client = FakeClient(_objects())
        patcher = mock.patch.object(pdc_reader.PDCClient, "get", return_value=self.client)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.path = _write_descriptor({"objects": ["age", "income", "score"]})
        self.addCleanup(os.remove, self.path)

    def _projection(self, metric, file_type=None, **kwargs):
        return self.api._pdc_projection(metric, self.path, file_type, kwargs)

    def test_run_metric_reads_only_the_named_objects(self):
        result = self.api.run_metric("class-imbalance", self.path, target_column="score", save_images=False)
        self.assertNotIn("Error", result)
        self.assertEqual(self.client.reads, ["score"])

    def test_data_quality_reads_each_object_once(self):
        result = self.api.run_data_quality(self.path)
        self.assertEqual(set(result), {"completeness", "duplicity", "outliers"})
        self.assertEqual(sorted(self.client.reads), ["age", "income", "score"])

    def test_projection_pools_argument_groups(self):
        self.assertEqual(self._projection("l_diversity", quasi_identifiers="score,age", sensitive_column="income"),
                         ["age", "income", "score"])
        self.assertEqual(self._projection("feature_relevance", target_column="age", num_columns=["score"]), ["age", "score"])
        self.assertEqual(self._projection("statistical_rates", target_column="age", sensitive_column="score"), ["age", "score"])

    def test_no_projection_when_it_could_change_the_result(self):
        cases = {
            "whole-table metric": ("completeness", {}),
            "differential privacy drops rows on any null": ("differential_privacy", {"columns": ["age"], "epsilon": 1}),
            "null_count_trend with no targets covers every column": ("null_count_trend", {"batch_column": "age"}),
            "a column that is not an object": ("class_imbalance", {"target_column": "nope"}),
            "explicit selected_keys win": ("class_imbalance", {"target_column": "age", "selected_keys": ["income"]}),
            "a custom loader decides what is read": ("class_imbalance", {"target_column": "age", "loader": "x.py:load"}),
        }
        for label, (metric, kwargs) in cases.items():
            with self.subTest(label):
                self.assertIsNone(self._projection(metric, **kwargs))

    def test_no_projection_for_other_formats(self):
        self.assertIsNone(self.api._pdc_projection("class_imbalance", "data.csv", None, {"target_column": "age"}))
        self.assertIsNone(self._projection("class_imbalance", file_type="csv", target_column="age"))


class TestSampleDescriptor(unittest.TestCase):
    def _load(self, sample):
        path = _write_descriptor({"objects": ["a"], "sample": sample})
        self.addCleanup(os.remove, path)
        return load_descriptor(path)["sample"]

    def test_defaults(self):
        self.assertEqual(self._load({"rows": 100}), {"rows": 100, "blocks": pdc_reader.DEFAULT_SAMPLE_BLOCKS, "seed": 0})
        self.assertEqual(self._load({"rows": 100, "blocks": 4, "seed": 7}), {"rows": 100, "blocks": 4, "seed": 7})

    def test_rejects_bad_samples(self):
        bad = [100, [], {}, {"rows": 0}, {"rows": True}, {"rows": "100"}, {"rows": 1.5},
               {"rows": 10, "blocks": 0}, {"rows": 10, "seed": -1}, {"rows": 10, "fraction": 0.1}]
        for sample in bad:
            with self.subTest(sample=sample):
                with self.assertRaises(PDCError):
                    self._load(sample)


class TestPlanBlocks(unittest.TestCase):
    def test_no_plan_when_the_sample_covers_every_row(self):
        self.assertIsNone(pdc_reader.plan_blocks(100, 100, 8, 0))
        self.assertIsNone(pdc_reader.plan_blocks(100, 500, 8, 0))

    def test_blocks_are_disjoint_ordered_and_one_per_stratum(self):
        for total, rows, blocks in ((1_000_000, 10_000, 64), (1000, 999, 7), (10, 3, 64), (5, 4, 3)):
            with self.subTest(total=total, rows=rows, blocks=blocks):
                plan = pdc_reader.plan_blocks(total, rows, blocks, seed=1)
                self.assertEqual(len(plan), min(blocks, rows))
                edges = np.linspace(0, total, len(plan) + 1).astype(int)
                for (start, stop), lo, hi in zip(plan, edges[:-1], edges[1:]):
                    self.assertTrue(lo <= start < stop <= hi, (start, stop, lo, hi))
                read = sum(stop - start for start, stop in plan)
                self.assertLessEqual(read, rows)
                if total >= 2 * rows:
                    self.assertEqual(read, rows)

    def test_seeded(self):
        plan = pdc_reader.plan_blocks(10**6, 5000, 16, seed=3)
        self.assertEqual(plan, pdc_reader.plan_blocks(10**6, 5000, 16, seed=3))
        self.assertNotEqual(plan, pdc_reader.plan_blocks(10**6, 5000, 16, seed=4))


def _big_objects(n=10_000):
    age = np.arange(n, dtype=np.int64)
    return {"age": age, "income": age * 10.0, "grid": np.arange(n * 2, dtype=float).reshape(n, 2), "flags": (age, None)}


class TestSampledReads(unittest.TestCase):
    def setUp(self):
        self.client = FakeClient(_big_objects())
        patcher = mock.patch.object(pdc_reader.PDCClient, "get", return_value=self.client)
        patcher.start()
        self.addCleanup(patcher.stop)
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("AIDRIN_FRAME_CACHE", None)

    def _info(self, objects=("age", "income"), **sample):
        path = _write_descriptor({"objects": list(objects), "sample": {"rows": 500, "blocks": 10, **sample}})
        self.addCleanup(os.remove, path)
        return (path, "data.pdc", ".pdc")

    def test_refused_unless_the_caller_allows_sampling(self):
        with self.assertRaisesRegex(PDCError, "samples rows"):
            read_file(self._info())
        self.assertEqual((self.client.reads, self.client.block_reads), ([], []))

    def test_reads_the_planned_rows_aligned_across_objects(self):
        info = self._info()
        with pdc_reader.allow_sampling() as records:
            df = read_file(info)
        plan = pdc_reader.plan_blocks(10_000, 500, 10, 0)
        expected = np.concatenate([np.arange(a, b) for a, b in plan])
        np.testing.assert_array_equal(df["age"], expected)
        np.testing.assert_array_equal(df["income"], expected * 10.0)  # rows line up across objects
        self.assertEqual(self.client.reads, [])  # no full read
        self.assertEqual(records, [{"descriptor": info[0], "objects": ["age", "income"], "total_rows": 10_000,
                                    "rows_read": 500, "blocks": 10, "seed": 0}])

    def test_2d_object_keeps_whole_rows(self):
        with pdc_reader.allow_sampling():
            df = read_file(self._info(objects=["grid"]))
        self.assertEqual(df.shape, (500, 2))
        np.testing.assert_array_equal(df["grid_1"], df["grid_0"] + 1)

    def test_sample_larger_than_the_data_reads_everything(self):
        with pdc_reader.allow_sampling() as records:
            df = read_file(self._info(rows=50_000))
        self.assertEqual(len(df), 10_000)
        self.assertEqual(self.client.reads, ["age", "income"])
        self.assertEqual((records[0]["rows_read"], records[0]["blocks"]), (10_000, 0))

    def test_session_fetches_each_sampled_object_once(self):
        info = self._info()
        with pdc_reader.pdc_read_session(), pdc_reader.allow_sampling():
            first = read_file(info)
            again = read_file((info[0], "data.pdc", ".pdc", ["income"]))
        self.assertEqual([name for name, _ in self.client.block_reads], ["age", "income"])
        pd.testing.assert_series_equal(first["income"], again["income"])

    def test_unreadable_type_fails_before_reading(self):
        with pdc_reader.allow_sampling():
            with self.assertRaisesRegex(PDCError, "cannot read"):
                read_file(self._info(objects=["flags"]))


class TestHeadlessSampling(unittest.TestCase):
    def setUp(self):
        from aidrin.headless import api

        self.api = api
        rng = np.random.default_rng(0)
        n = 20_000
        self.client = FakeClient({
            "age": rng.integers(18, 90, n).astype(float),
            "income": rng.normal(5e4, 1e4, n),
            "sex": rng.integers(0, 2, n),
        })
        patcher = mock.patch.object(pdc_reader.PDCClient, "get", return_value=self.client)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.path = _write_descriptor({"objects": ["age", "income", "sex"], "sample": {"rows": 2000, "blocks": 20}})
        self.addCleanup(os.remove, self.path)

    def test_safe_metric_runs_on_the_sample_and_says_so(self):
        result = self.api.run_metric("completeness", self.path, save_images=False)
        self.assertEqual(result["Overall Completeness"], 1.0)
        self.assertEqual({k: result["PDC sample"][k] for k in ("rows_read", "total_rows", "blocks", "seed")},
                         {"rows_read": 2000, "total_rows": 20_000, "blocks": 20, "seed": 0})
        self.assertEqual(self.client.reads, [])

    def test_sampling_combines_with_projection(self):
        result = self.api.run_metric("class-imbalance", self.path, target_column="sex", save_images=False)
        self.assertNotIn("Error", result)
        self.assertEqual([name for name, _ in self.client.block_reads], ["sex"])

    def test_unsafe_metric_is_refused_without_reading(self):
        for metric, kwargs in (("k_anonymity", {"quasi_identifiers": ["age"]}), ("duplicity", {}),
                               ("differential_privacy", {"columns": ["age"], "epsilon": 1.0})):
            with self.subTest(metric=metric):
                result = self.api.run_metric(metric, self.path, save_images=False, **kwargs)
                self.assertEqual(result["ErrorType"], "Sampling")
                self.assertIn("needs every row", result["Error"])
        self.assertEqual((self.client.reads, self.client.block_reads), ([], []))

    def test_data_quality_samples_what_it_can(self):
        result = self.api.run_data_quality(self.path)
        self.assertEqual(result["duplicity"]["ErrorType"], "Sampling")
        for metric in ("completeness", "outliers"):
            self.assertEqual(result[metric]["PDC sample"]["rows_read"], 2000)
        self.assertEqual(sorted(name for name, _ in self.client.block_reads), ["age", "income", "sex"])

    def test_readiness_report_refuses_a_sampled_descriptor(self):
        report = self.api.run_readiness_report(self.path)
        errors = [v["error"] for v in report.values() if isinstance(v, dict) and "error" in v]
        self.assertTrue(errors)
        self.assertTrue(all("samples rows" in e for e in errors), errors)
        self.assertEqual(self.client.block_reads, [])

    def test_cli_summaries_say_the_figures_are_sampled(self):
        import contextlib
        import io

        from aidrin.headless import cli

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cli._summarize_data_quality(self.api.run_data_quality(self.path))
            cli._summarize_metric("skewness", self.api.run_metric("skewness", self.path, save_images=False))
        text = buf.getvalue()
        self.assertIn("Duplicity:     N/A (needs every row; the PDC descriptor samples rows)", text)
        self.assertEqual(text.count("Sampled:       2,000 of 20,000 rows (20 blocks, seed 0); figures are estimates."), 2)
        self.assertNotIn("PDC sample:", text)

    def test_sample_safe_set_names_real_metrics(self):
        # A typo here would silently refuse a metric meant to be allowed.
        self.assertLessEqual(self.api._PDC_SAMPLE_SAFE, set(self.api.METRIC_REGISTRY))


class TestClientReadBlocks(unittest.TestCase):
    """PDCClient.read_blocks against a fake PDCpy that logs when transfers start and finish."""

    def setUp(self):
        self.events = []
        self.fake = _fake_pdcpy(ready=True)
        self.fake.region = _SliceFactory()
        self.arrays = {"a": np.arange(100), "b": np.arange(100) * 2.0}
        self.fail_on = None
        test = self

        class Request:
            def __init__(self, name, sl):
                self.name, self.sl, self.waits = name, sl, 0
                test.events.append(("start", name, sl.start))

            def wait(self):
                self.waits += 1
                test.events.append(("wait", self.name, self.sl.start))
                if (self.name, self.sl.start) == test.fail_on:
                    raise test.fake.PDCError("transfer failed")
                return test.arrays[self.name][self.sl]

        class Obj:
            def __init__(self, name):
                self.name = name
                self.type = types.SimpleNamespace(as_numpy_type=lambda: test.arrays[name].dtype)

            def get_data(self, region=None):
                return Request(self.name, region)

        self.fake.Object = types.SimpleNamespace(get=Obj)
        self.client = pdc_reader.PDCClient(self.fake, "/srv/pdc")

    def test_starts_every_transfer_before_waiting(self):
        out = self.client.read_blocks(["a", "b"], [(0, 3), (50, 52)])
        np.testing.assert_array_equal(out["a"], [0, 1, 2, 50, 51])
        np.testing.assert_array_equal(out["b"], [0.0, 2.0, 4.0, 100.0, 102.0])
        kinds = [kind for kind, _, _ in self.events]
        self.assertEqual(kinds, ["start"] * 4 + ["wait"] * 4)

    def test_failure_waits_out_started_transfers(self):
        self.fail_on = ("a", 0)
        with self.assertRaisesRegex(PDCError, "Reading sampled rows of PDC objects a, b failed"):
            self.client.read_blocks(["a", "b"], [(0, 3), (50, 52)])
        waited = {(name, start) for kind, name, start in self.events if kind == "wait"}
        self.assertEqual(waited, {("a", 0), ("a", 50), ("b", 0), ("b", 50)})


class _SliceFactory:
    def __getitem__(self, sl):
        return sl


def _fake_pdcpy(ready=False):
    """A stand-in for the PDCpy ``pdc`` module."""
    fake = types.SimpleNamespace(PDCError=type("PDCError", (Exception,), {}))
    fake.ready = mock.Mock(return_value=ready)
    fake.init = mock.Mock()
    fake.main = types.SimpleNamespace(__file__="/nonexistent/pdc_main.so")
    return fake


class TestPDCClient(unittest.TestCase):
    def setUp(self):
        pdc_reader.PDCClient._instance = None
        self.addCleanup(setattr, pdc_reader.PDCClient, "_instance", None)
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("PDC_TMPDIR", None)

    def test_missing_pdcpy_is_an_import_error_with_guidance(self):
        with mock.patch.dict(sys.modules, {"pdc": None}):
            with self.assertRaisesRegex(ImportError, "pip install PDCpy"):
                pdc_reader.PDCClient.get()

    def _server_dir(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        open(os.path.join(tmp.name, "server.cfg"), "w").close()
        return tmp.name

    def _chdir(self, path):
        cwd = os.getcwd()
        os.chdir(path)
        self.addCleanup(os.chdir, cwd)

    def test_missing_server_cfg_refused_before_init(self):
        fake = _fake_pdcpy()
        tmp = tempfile.mkdtemp()
        self.addCleanup(os.rmdir, tmp)
        with mock.patch.object(pdc_reader, "_require_pdcpy", return_value=fake):
            with self.assertRaisesRegex(PDCError, "No PDC server found"):
                pdc_reader.PDCClient.get(tmp)
        fake.init.assert_not_called()
        self.assertNotIn("PDC_TMPDIR", os.environ)
        self.assertIsNone(pdc_reader.PDCClient._instance)

    def test_nothing_configured_probes_pdc_default_before_init(self):
        fake = _fake_pdcpy()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self._chdir(tmp.name)
        with mock.patch.object(pdc_reader, "_require_pdcpy", return_value=fake):
            with self.assertRaises(PDCError) as ctx:
                pdc_reader.PDCClient.get()
        message = str(ctx.exception)
        self.assertIn(os.path.join("pdc_tmp", "server.cfg"), message)
        self.assertIn("PDC_TMPDIR", message)
        self.assertIn('"pdc_tmpdir"', message)
        fake.init.assert_not_called()

    def test_nothing_configured_uses_pdc_default_when_server_is_there(self):
        fake = _fake_pdcpy()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        os.mkdir(os.path.join(tmp.name, "pdc_tmp"))
        open(os.path.join(tmp.name, "pdc_tmp", "server.cfg"), "w").close()
        self._chdir(tmp.name)
        with mock.patch.object(pdc_reader, "_require_pdcpy", return_value=fake):
            client = pdc_reader.PDCClient.get()
        fake.init.assert_called_once()
        self.assertEqual(client.tmpdir, os.path.abspath("pdc_tmp"))
        self.assertEqual(os.environ["PDC_TMPDIR"], client.tmpdir)

    def test_init_once_with_tmpdir(self):
        fake = _fake_pdcpy()
        tmp = self._server_dir()
        with mock.patch.object(pdc_reader, "_require_pdcpy", return_value=fake):
            first = pdc_reader.PDCClient.get(tmp)
            second = pdc_reader.PDCClient.get(tmp)
        self.assertIs(first, second)
        fake.init.assert_called_once()
        self.assertEqual(os.environ["PDC_TMPDIR"], tmp)

    def test_second_server_refused(self):
        fake = _fake_pdcpy(ready=True)
        with mock.patch.object(pdc_reader, "_require_pdcpy", return_value=fake):
            pdc_reader.PDCClient.get("/srv/a")
            with self.assertRaisesRegex(PDCError, "already connected"):
                pdc_reader.PDCClient.get("/srv/b")
        fake.init.assert_not_called()

    def test_second_server_refused_when_first_had_no_tmpdir(self):
        fake = _fake_pdcpy(ready=True)
        with mock.patch.object(pdc_reader, "_require_pdcpy", return_value=fake):
            pdc_reader.PDCClient.get()
            with self.assertRaisesRegex(PDCError, "already connected"):
                pdc_reader.PDCClient.get("/srv/b")

    def test_second_server_refused_when_only_env_differs(self):
        fake = _fake_pdcpy(ready=True)
        with mock.patch.object(pdc_reader, "_require_pdcpy", return_value=fake):
            pdc_reader.PDCClient.get("/srv/a")
            os.environ["PDC_TMPDIR"] = "/srv/b"
            with self.assertRaisesRegex(PDCError, "already connected"):
                pdc_reader.PDCClient.get()

    def test_same_server_reused_however_it_is_named(self):
        fake = _fake_pdcpy(ready=True)
        with mock.patch.object(pdc_reader, "_require_pdcpy", return_value=fake):
            first = pdc_reader.PDCClient.get("/srv/a")
            os.environ["PDC_TMPDIR"] = "/srv/x/../a"
            self.assertIs(pdc_reader.PDCClient.get(), first)
            self.assertIs(pdc_reader.PDCClient.get("/srv/a/"), first)

    def test_init_failure_becomes_pdc_error(self):
        fake = _fake_pdcpy()
        fake.init.side_effect = fake.PDCError("Could not initialize PDC")
        with mock.patch.object(pdc_reader, "_require_pdcpy", return_value=fake):
            with self.assertRaisesRegex(PDCError, "Could not connect to a PDC server"):
                pdc_reader.PDCClient.get(self._server_dir())


class TestConfigurePdcLogging(unittest.TestCase):
    def _configure(self, env):
        lib = mock.MagicMock()
        with mock.patch.object(pdc_reader.ctypes, "CDLL", return_value=lib), mock.patch.dict(os.environ, env):
            pdc_reader.configure_pdc_logging(_fake_pdcpy())
        return lib

    def test_logs_go_to_stderr_and_info_is_dropped(self):
        lib = self._configure({"PDC_DEBUG": "0"})
        self.assertEqual([c.args for c in lib.setLogFile.call_args_list], [(level, b"stderr") for level in range(4)])
        lib.setLogLevel.assert_called_once_with(1)  # LOG_LEVEL_WARNING

    def test_pdc_debug_keeps_info(self):
        lib = self._configure({"PDC_DEBUG": "1"})
        self.assertEqual(lib.setLogFile.call_count, 4)
        lib.setLogLevel.assert_not_called()

    def test_missing_library_warns(self):
        with mock.patch.object(pdc_reader.ctypes, "CDLL", side_effect=OSError("no such file")):
            with self.assertLogs(pdc_reader._log, "WARNING") as logs:
                pdc_reader.configure_pdc_logging(_fake_pdcpy())
        self.assertIn("no such file", logs.output[0])

    def test_missing_logger_functions_warn(self):
        lib = types.SimpleNamespace(setLogFile=mock.Mock())
        with mock.patch.object(pdc_reader.ctypes, "CDLL", return_value=lib):
            with self.assertLogs(pdc_reader._log, "WARNING") as logs:
                pdc_reader.configure_pdc_logging(_fake_pdcpy())
        self.assertIn("lacks setLogLevel", logs.output[0])
        lib.setLogFile.assert_not_called()


class TestCheckServer(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name

    def _cfg(self, address):
        with open(os.path.join(self.tmp, "server.cfg"), "w") as fh:
            fh.write(f"1\n{address}\n")

    def test_missing_cfg(self):
        with self.assertRaisesRegex(PDCError, "No PDC server found"):
            pdc_reader.check_server(self.tmp)

    def test_listening_server_passes(self):
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            self._cfg(f"ofi+tcp;ofi_rxm://127.0.0.1:{listener.getsockname()[1]}")
            pdc_reader.check_server(self.tmp)

    def test_stale_cfg_is_refused(self):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        self._cfg(f"ofi+tcp;ofi_rxm://127.0.0.1:{port}")
        with self.assertRaisesRegex(PDCError, f"No PDC server is listening at 127.0.0.1:{port}"):
            pdc_reader.check_server(self.tmp, timeout=1.0)

    def test_non_tcp_transport_not_probed(self):
        self._cfg("ofi+cxi://0x12345")
        pdc_reader.check_server(self.tmp)


if __name__ == "__main__":
    unittest.main()
