"""Unit tests for Zarr array selection on the remote (Globus Compute) runner."""

import numpy as np
import pytest

from aidrin.compute.remote import remote_metric_runner

zarr = pytest.importorskip("zarr")


def _write_multi_array_store(path):
    root = zarr.open_group(str(path), mode="w")
    short = root.create_array("short", shape=(3,), dtype="f8")
    short[:] = [1.0, 2.0, 3.0]
    longer = root.create_array("long", shape=(5,), dtype="f8")
    longer[:] = np.arange(5, dtype=np.float64)


def test_remote_inventory_lists_arrays_of_multi_array_store(tmp_path):
    store = tmp_path / "multi.zarr"
    _write_multi_array_store(store)
    inventory = remote_metric_runner("file_inventory", str(store), "multi.zarr", ".zarr")
    assert inventory["success"] is True
    assert inventory["type"] == "multi_dataset"
    assert {ds["path"] for ds in inventory["datasets"]} == {"short", "long"}


def test_remote_inventory_rejects_other_file_types(tmp_path):
    result = remote_metric_runner("file_inventory", str(tmp_path / "x.csv"), "x.csv", ".csv")
    assert result["success"] is False


def test_remote_metric_needs_selected_keys_for_multi_array_store(tmp_path):
    store = tmp_path / "multi.zarr"
    _write_multi_array_store(store)
    result = remote_metric_runner("completeness", str(store), "multi.zarr", ".zarr")
    assert "error" in result


def test_remote_metric_reads_only_the_selected_array(tmp_path):
    store = tmp_path / "multi.zarr"
    _write_multi_array_store(store)
    result = remote_metric_runner("completeness", str(store), "multi.zarr", ".zarr", selected_keys=["short"])
    assert "error" not in result
    assert list(result["Completeness scores"]) == ["short"]
