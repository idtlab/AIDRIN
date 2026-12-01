"""Reading an untrusted .h5 attribute must not execute its payload.

PyTables auto-unpickles attribute values (CVE-2026-134019). These tests craft
a file whose attribute pickle calls ``os.system`` and assert that AIDRIN's
HDF5 path refuses it while still reading legitimate pandas stores.
"""

import logging
import os
import pickle

import pandas as pd
import pytest
import tables

from aidrin.file_handling.hdf5_pickle_guard import (
    UnsafeHDF5Attribute,
    _RestrictedPickleModule,
    install,
    open_hdf_store,
)
from aidrin.file_handling.readers.hdf5_reader import hdf5Reader


class _Payload:
    """Pickles to ``os.system('touch <sentinel>')``."""

    def __init__(self, sentinel):
        self.sentinel = sentinel

    def __reduce__(self):
        return (os.system, (f"touch {self.sentinel}",))


def _malicious_store(tmp_path):
    """An .h5 whose root attribute pickle calls ``os.system`` when loaded."""
    install()
    sentinel = tmp_path / "SENTINEL"
    path = tmp_path / "malicious.h5"
    with tables.open_file(str(path), mode="w") as handle:
        handle.root._v_attrs.description = _Payload(sentinel)
    assert not sentinel.exists()
    return path, sentinel


def _malicious_object_array(tmp_path):
    """An .h5 whose ObjectAtom value, not attribute, holds the payload."""
    install()
    sentinel = tmp_path / "SENTINEL_VLARRAY"
    path = tmp_path / "malicious_vlarray.h5"
    with tables.open_file(str(path), mode="w") as handle:
        array = handle.create_vlarray(handle.root, "obj", tables.ObjectAtom())
        array.append(_Payload(sentinel))
    assert not sentinel.exists()
    return path, sentinel


def test_guard_blocks_attribute_payload(tmp_path):
    """PyTables degrades a refused pickle to its raw bytes, so the read is safe."""
    path, sentinel = _malicious_store(tmp_path)
    with tables.open_file(str(path), mode="r") as handle:
        value = handle.root._v_attrs.description
    assert isinstance(value, bytes)
    assert not sentinel.exists()


def test_guard_blocks_object_atom_payload(tmp_path):
    """pandas stores reach tables.atom too, so that reader needs the guard."""
    path, sentinel = _malicious_object_array(tmp_path)
    with tables.open_file(str(path), mode="r") as handle:
        with pytest.raises(UnsafeHDF5Attribute):
            handle.root.obj[0]
    assert not sentinel.exists()


def test_unpickler_refuses_disallowed_global():
    payload = pickle.dumps(_Payload("/tmp/never"))
    with pytest.raises(UnsafeHDF5Attribute):
        _RestrictedPickleModule.loads(payload)


def test_reader_does_not_execute_attribute_payload(tmp_path, caplog):
    path, sentinel = _malicious_store(tmp_path)
    reader = hdf5Reader(str(path), logging.getLogger(__name__))
    with caplog.at_level(logging.WARNING):
        reader.read()
    assert not sentinel.exists()


def test_legitimate_store_still_reads(tmp_path):
    frame = pd.DataFrame(
        {
            "value": [1.5, 2.5, 3.5],
            "label": ["a", "b", "c"],
        },
        index=pd.date_range("2024-01-01", periods=3, freq="D", tz="UTC", name="t"),
    )
    path = tmp_path / "clean.h5"
    frame.to_hdf(path, key="df", format="table")

    with open_hdf_store(path) as store:
        loaded = store.get("/df")
    # pandas itself drops the index freq through an HDFStore round-trip.
    pd.testing.assert_frame_equal(loaded, frame, check_freq=False)
    assert str(loaded.index.tz) == "UTC"

    read_back = hdf5Reader(str(path), logging.getLogger(__name__)).read()
    assert list(read_back.columns) == ["value", "label"]
    assert len(read_back) == 3
