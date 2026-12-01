"""End-to-end PDC reader tests against a real PDC server through PDCpy.

Skipped unless PDCpy is installed and ``PDC_TMPDIR`` points at a running
``pdc_server``. Each run writes its own dummy objects under unique names, reads
them back through the CLI and ``read_file()``, then deletes them.

A PDC client that is not launched with MPI always binds port 8000, so only one
can run per host at a time, and PDCpy keeps its connection until the process
exits. The objects are therefore written by a subprocess, the CLI tests each
start their own client in a subprocess, and in-process tests connect through the
``in_process_client`` fixture. CLI tests require ``client_port_free``, which
skips them once this process has connected, so an order that runs an in-process
test first (``--lf``, ``-k``) skips the CLI tests instead of failing them. Run
this module in a single process: separate pytest-xdist workers on one host
would also contend for port 8000.
"""

import json
import os
import subprocess
import sys
import textwrap
import uuid

import numpy as np
import pytest

if sys.platform == "win32":
    pytest.skip("PDC does not support Windows", allow_module_level=True)

# Not importorskip: PDCpy installed without its libpdc on the library path
# raises a plain ImportError, which importorskip does not skip on newer pytest.
try:
    import pdc
except ImportError as exc:
    pytest.skip(f"PDCpy is not importable: {exc}", allow_module_level=True)

from aidrin.file_handling.file_parser import ReaderReturnedNone, read_file  # noqa: E402
from aidrin.file_handling.readers.pdc_reader import PDCClient, PDCError, allow_sampling, check_server, plan_blocks  # noqa: E402

_TMPDIR = os.environ.get("PDC_TMPDIR")
if not _TMPDIR:
    pytest.skip("PDC_TMPDIR is not set; no PDC server to test against", allow_module_level=True)
try:
    check_server(_TMPDIR)
except PDCError as exc:
    pytest.skip(f"No reachable PDC server: {exc}", allow_module_level=True)

N = 50

_WRITER = textwrap.dedent(
    """
    import sys
    import numpy as np
    import pdc
    from aidrin.file_handling.readers.pdc_reader import configure_pdc_logging

    configure_pdc_logging(pdc)
    pdc.init()
    container = pdc.Container(sys.argv[2])
    with np.load(sys.argv[1]) as arrays:
        for name in arrays.files:
            container.object_from_array(name, arrays[name])
    """
)


def _env():
    return dict(os.environ, PDC_TMPDIR=_TMPDIR)


@pytest.fixture(scope="module")
def dataset(tmp_path_factory):
    """Write dummy objects to the server from a subprocess; delete them afterwards."""
    tag = uuid.uuid4().hex[:8]
    rng = np.random.default_rng(0)
    arrays = {
        f"age_{tag}": rng.integers(18, 90, N).astype(np.int32),
        f"income_{tag}": rng.normal(50000, 8000, N),
        f"score_{tag}": rng.random(N).astype(np.float32),
        f"flag_{tag}": (np.arange(N) % 2).astype(np.uint8),
        f"grid_{tag}": np.arange(N * 3, dtype=np.float64).reshape(N, 3),
        f"short_{tag}": np.arange(5, dtype=np.int64),
    }
    npz = tmp_path_factory.mktemp("pdc") / "arrays.npz"
    np.savez(npz, **arrays)
    container = f"aidrin_test_{tag}"
    result = subprocess.run(
        [sys.executable, "-c", _WRITER, str(npz), container], capture_output=True, text=True, env=_env(), timeout=120
    )
    assert result.returncode == 0, result.stderr
    yield {"tag": tag, "container": container, "arrays": arrays}

    PDCClient.get(_TMPDIR)
    for name in arrays:
        pdc.Object.get(name).delete()
    # PDCpy marks Container._delete() as not actually deleting yet; try anyway
    # so the container goes once PDCpy fixes it.
    try:
        pdc.Container.get(container)._delete()
    except pdc.PDCError:
        pass


@pytest.fixture
def client_port_free():
    """Skip if this process already holds the PDC client port a CLI subprocess needs."""
    if PDCClient._instance is not None or pdc.ready():
        pytest.skip(
            "this process is already connected to PDC and holds port 8000, so a CLI subprocess "
            "cannot start its own client; run the CLI tests before the in-process ones"
        )


@pytest.fixture
def in_process_client(dataset):
    return PDCClient.get(_TMPDIR)


def _descriptor(tmp_path, objects, **extra):
    path = tmp_path / "data.pdc"
    path.write_text(json.dumps({"objects": objects, "pdc_tmpdir": _TMPDIR, **extra}))
    return str(path)


def _names(dataset, *keys):
    return [f"{key}_{dataset['tag']}" for key in keys]


def _cli(*args):
    return subprocess.run(
        [sys.executable, "-m", "aidrin.headless.cli", *args], capture_output=True, text=True, env=_env(), timeout=120
    )


# CLI tests: each starts its own PDC client in a subprocess.


def test_cli_inventory_stdout_is_json(dataset, client_port_free, tmp_path):
    names = _names(dataset, "age", "income", "grid")
    result = _cli("inventory", _descriptor(tmp_path, names))
    assert result.returncode == 0, result.stderr
    inventory = json.loads(result.stdout)  # PDC's own logging must not reach stdout
    assert inventory["type"] == "multi_dataset"
    shapes = {d["path"]: (list(d["shape"]), d["dtype"]) for d in inventory["datasets"]}
    assert shapes == {names[0]: ([N], "int32"), names[1]: ([N], "float64"), names[2]: ([N, 3], "float64")}


def test_cli_completeness(dataset, client_port_free, tmp_path):
    names = _names(dataset, "age", "income")
    result = _cli("run", "completeness", _descriptor(tmp_path, names))
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["Overall Completeness"] == 1.0


def test_cli_missing_object_fails_cleanly(dataset, client_port_free, tmp_path):
    result = _cli("run", "completeness", _descriptor(tmp_path, [f"missing_{dataset['tag']}"]))
    assert result.returncode == 1
    assert f"PDC object 'missing_{dataset['tag']}' not found" in result.stderr


def test_cli_sampled_completeness(dataset, client_port_free, tmp_path):
    names = _names(dataset, "age", "income")
    result = _cli("run", "completeness", _descriptor(tmp_path, names, sample={"rows": 20, "blocks": 4}))
    assert result.returncode == 0, result.stderr
    out = json.loads(result.stdout)
    assert out["Overall Completeness"] == 1.0
    assert (out["PDC sample"]["rows_read"], out["PDC sample"]["total_rows"]) == (20, N)


# In-process tests: these connect this process to PDC for the rest of the run.


def test_read_file_returns_exact_values_and_dtypes(dataset, in_process_client, tmp_path):
    names = _names(dataset, "age", "income", "score", "flag")
    path = _descriptor(tmp_path, names, container=dataset["container"])
    df = read_file((path, "data.pdc", ".pdc"))
    assert list(df.columns) == names
    for name in names:
        expected = dataset["arrays"][name]
        assert df[name].dtype == expected.dtype
        np.testing.assert_array_equal(df[name].to_numpy(), expected)


def test_2d_object(dataset, in_process_client, tmp_path):
    (grid,) = _names(dataset, "grid")
    df = read_file((_descriptor(tmp_path, [grid]), "data.pdc", ".pdc"))
    assert list(df.columns) == [f"{grid}_{i}" for i in range(3)]
    np.testing.assert_array_equal(df.to_numpy(), dataset["arrays"][grid])


def test_selected_keys(dataset, in_process_client, tmp_path):
    names = _names(dataset, "age", "income", "grid")
    df = read_file((_descriptor(tmp_path, names), "data.pdc", ".pdc", [names[1]]))
    assert list(df.columns) == [names[1]]


def test_mismatched_lengths_refused(dataset, in_process_client, tmp_path):
    with pytest.raises(ReaderReturnedNone, match="cannot form one table"):
        read_file((_descriptor(tmp_path, _names(dataset, "age", "short")), "data.pdc", ".pdc"))


def test_missing_container(dataset, in_process_client, tmp_path):
    path = _descriptor(tmp_path, _names(dataset, "age"), container=f"missing_{dataset['tag']}")
    with pytest.raises(PDCError, match="container .* not found"):
        read_file((path, "data.pdc", ".pdc"))


def test_sampled_read_returns_the_planned_rows(dataset, in_process_client, tmp_path):
    names = _names(dataset, "age", "income")
    path = _descriptor(tmp_path, names, sample={"rows": 20, "blocks": 4, "seed": 3})
    with allow_sampling() as records:
        df = read_file((path, "data.pdc", ".pdc"))
    rows = np.concatenate([np.arange(a, b) for a, b in plan_blocks(N, 20, 4, 3)])
    for name in names:
        np.testing.assert_array_equal(df[name].to_numpy(), dataset["arrays"][name][rows])
    assert records[0]["rows_read"] == 20


def test_sampled_read_of_2d_object(dataset, in_process_client, tmp_path):
    (grid,) = _names(dataset, "grid")
    path = _descriptor(tmp_path, [grid], sample={"rows": 10, "blocks": 2})
    with allow_sampling():
        df = read_file((path, "data.pdc", ".pdc"))
    rows = np.concatenate([np.arange(a, b) for a, b in plan_blocks(N, 10, 2, 0)])
    np.testing.assert_array_equal(df.to_numpy(), dataset["arrays"][grid][rows])
