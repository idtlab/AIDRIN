"""Reading an untrusted .h5 attribute must not execute its payload.

PyTables auto-unpickles attribute values (CVE-2026-134019). These tests craft
a file whose attribute pickle calls ``os.system`` and assert that AIDRIN's
HDF5 path refuses it while still reading legitimate pandas stores.
"""

import importlib
import logging
import os
import pickle
import subprocess
import sys
import textwrap
from zoneinfo import ZoneInfo

import pandas as pd
import pytest
import tables

from aidrin.file_handling.hdf5_pickle_guard import (
    _PICKLE_NOT_ALLOWED,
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


def _poisoned_pandas_store(tmp_path):
    """A readable pandas store whose frame group also carries the payload."""
    sentinel = tmp_path / "SENTINEL_STORE"
    path = tmp_path / "poisoned.h5"
    frame = pd.DataFrame({"value": [1.0, 2.0, 3.0], "label": ["a", "b", "c"]})
    frame.to_hdf(path, key="df", format="table")
    install()
    with tables.open_file(str(path), mode="a") as handle:
        handle.get_node("/df")._v_attrs.description = _Payload(sentinel)
    assert not sentinel.exists()
    return path, sentinel, frame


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


def test_loads_accepts_pytables_allow_pickle_flag():
    """PyTables >= 3.12 calls ``loads(data, allow_pickle=...)``; a refusal must stand."""
    payload = pickle.dumps(frozenset({1, 2}))
    assert _RestrictedPickleModule.loads(payload, allow_pickle=True) == frozenset({1, 2})
    with pytest.raises(_PICKLE_NOT_ALLOWED):
        _RestrictedPickleModule.loads(payload, allow_pickle=False)
    with pytest.raises(UnsafeHDF5Attribute):
        _RestrictedPickleModule.loads(pickle.dumps(_Payload("/tmp/never")), allow_pickle=True)


def test_unpickler_refuses_dotted_global():
    """Protocol 4 walks dotted names, so a dot in the name must be refused.

    ``zoneinfo._tzpath`` sits in an allowed tree and imports ``os``, so
    ``os.system`` would resolve through it if only the module were checked.
    """
    payload = (
        pickle.PROTO
        + b"\x04"
        + pickle.SHORT_BINUNICODE
        + bytes([len("zoneinfo._tzpath")])
        + b"zoneinfo._tzpath"
        + pickle.SHORT_BINUNICODE
        + bytes([len("os.system")])
        + b"os.system"
        + pickle.STACK_GLOBAL
        + pickle.SHORT_BINUNICODE
        + bytes([len("echo unreachable")])
        + b"echo unreachable"
        + pickle.TUPLE1
        + pickle.REDUCE
        + pickle.STOP
    )
    with pytest.raises(UnsafeHDF5Attribute):
        _RestrictedPickleModule.loads(payload)


def test_unpickler_refuses_function_from_allowed_tree():
    """An allowed module tree yields classes only, never its functions."""
    payload = (
        pickle.PROTO
        + b"\x04"
        + pickle.SHORT_BINUNICODE
        + bytes([len("pandas._libs.tslibs.offsets")])
        + b"pandas._libs.tslibs.offsets"
        + pickle.SHORT_BINUNICODE
        + bytes([len("to_offset")])
        + b"to_offset"
        + pickle.STACK_GLOBAL
        + pickle.SHORT_BINUNICODE
        + bytes([len("1D")])
        + b"1D"
        + pickle.TUPLE1
        + pickle.REDUCE
        + pickle.STOP
    )
    with pytest.raises(UnsafeHDF5Attribute):
        _RestrictedPickleModule.loads(payload)


def test_reader_reads_poisoned_store_without_executing_payload(tmp_path, caplog):
    """The frame still loads through _read_pandas_store; the payload does not run."""
    path, sentinel, frame = _poisoned_pandas_store(tmp_path)
    reader = hdf5Reader(str(path), logging.getLogger(__name__))
    with caplog.at_level(logging.WARNING, logger="aidrin.file_handling.hdf5_pickle_guard"):
        loaded = reader.read()

    assert loaded is not None, "the malicious attribute must not stop the read"
    assert list(loaded.columns) == ["value", "label"]
    assert len(loaded) == len(frame)
    assert not sentinel.exists()
    # The read really did meet the payload rather than skipping past it.
    assert any("Refused to unpickle" in message for message in caplog.messages)


def test_reader_installs_guard_in_a_fresh_process(tmp_path):
    """Nothing but the production entry point may be relied on for the patch.

    The in-process tests all call install() themselves, which would hide a
    reader that never installs the guard, so this one starts a clean
    interpreter and goes straight through hdf5Reader.
    """
    path, sentinel, _frame = _poisoned_pandas_store(tmp_path)
    script = textwrap.dedent(
        """
        import logging
        import sys

        from aidrin.file_handling.readers.hdf5_reader import hdf5Reader

        frame = hdf5Reader(sys.argv[1], logging.getLogger("fresh")).read()
        assert frame is not None and len(frame) == 3, frame
        """
    )
    result = subprocess.run(
        [sys.executable, "-c", script, str(path)],
        capture_output=True,
        text=True,
        cwd=os.getcwd(),
        env={**os.environ, "PYTHONPATH": os.getcwd()},
    )
    assert result.returncode == 0, result.stderr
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


@pytest.mark.parametrize("fmt", ["fixed", "table"])
@pytest.mark.parametrize("tz", ["Europe/Berlin", ZoneInfo("UTC")])
def test_zoneinfo_store_round_trips(tmp_path, fmt, tz):
    """pandas 3 stores named timezones as ZoneInfo, which unpickles via getattr."""
    index = pd.date_range("2024-01-01", periods=3, freq="D", tz=tz, name="t")
    frame = pd.DataFrame({"value": [1.5, 2.5, 3.5]}, index=index)
    path = tmp_path / f"zoneinfo_{fmt}.h5"
    frame.to_hdf(path, key="df", format=fmt)

    with open_hdf_store(path) as store:
        loaded = store.get("/df")
    pd.testing.assert_frame_equal(loaded, frame, check_freq=False)

    read_back = hdf5Reader(str(path), logging.getLogger(__name__)).read()
    assert read_back is not None
    assert list(read_back.columns) == ["value"]


def test_unpickler_limits_getattr_to_zoneinfo_unpickle():
    """getattr is allowed for ZoneInfo._unpickle only, not other attributes."""
    allowed = b"c__builtin__\ngetattr\n(czoneinfo\nZoneInfo\nV_unpickle\ntR(VUTC\nI01\ntR."
    assert _RestrictedPickleModule.loads(allowed) is ZoneInfo("UTC")

    refused = b"c__builtin__\ngetattr\n(czoneinfo\nZoneInfo\nVfrom_file\ntR."
    with pytest.raises(UnsafeHDF5Attribute):
        _RestrictedPickleModule.loads(refused)


@pytest.mark.parametrize(
    "module, cls",
    [
        ("dateutil.tz.tz", "tzutc"),
        ("tables.filters", "Filters"),
        ("zoneinfo", "ZoneInfo"),
    ],
)
def test_unpickler_refuses_build_on_allowed_class(module, cls):
    """BUILD with a slot state calls setattr on its target, here the class itself.

    The C unpickler would let a file overwrite attributes of any mutable
    allowed class for the rest of the process.
    """
    target = getattr(importlib.import_module(module), cls)
    payload = f"c{module}\n{cls}\n(N(dVpoisoned\nI99\nstb.".encode()
    with pytest.raises(UnsafeHDF5Attribute):
        _RestrictedPickleModule.loads(payload)
    assert not hasattr(target, "poisoned")


def test_reader_refuses_store_whose_object_block_is_rejected(tmp_path, caplog):
    """A rejected ObjectAtom must not fall back to walking pandas' raw blocks.

    That walk returns axis labels and pickle bytes as rows, so the metrics
    would score storage internals instead of reporting an unreadable file.
    """
    sentinel = tmp_path / "SENTINEL_BLOCK"
    path = tmp_path / "poisoned_block.h5"
    pd.DataFrame({"name": ["a", None, 3], "v": [1.0, 2.0, 3.0]}).to_hdf(path, key="df", format="fixed")
    install()
    with tables.open_file(str(path), mode="a") as handle:
        block = next(node for node in handle.walk_nodes("/df") if isinstance(node, tables.VLArray))
        attrs = {name: block._v_attrs[name] for name in block._v_attrs._v_attrnamesuser}
        parent, name = block._v_parent, block._v_name
        block._f_remove()
        replacement = handle.create_vlarray(parent, name, tables.ObjectAtom())
        replacement.append(_Payload(sentinel))
        for key, value in attrs.items():
            replacement._v_attrs[key] = value

    with caplog.at_level(logging.ERROR):
        result = hdf5Reader(str(path), logging.getLogger(__name__)).read()

    assert result is None
    assert not sentinel.exists()
    assert any("Could not decode pandas HDFStore" in message for message in caplog.messages)
