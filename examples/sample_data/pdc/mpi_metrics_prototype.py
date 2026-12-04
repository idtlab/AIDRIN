"""Prototype, not part of AIDRIN: run AIDRIN with several PDC clients launched together by MPI.

This follows PDC's own parallel-read pattern (examples/bdcats.c in the PDC repo):
every MPI rank is a PDC client and reads only its own share of the rows.

Each rank runs AIDRIN exactly as one AIDRIN + PDC process does, on its slice of
rows: AIDRIN's PDC reader fetches the columns the workload's metrics need (only
this rank's rows), builds AIDRIN's table, and ``run_metric`` computes every
metric. The one change is that the reader asks PDC for this rank's region of
rows instead of the whole object.

Rank 0 gathers each slice's results and combines them as a row-weighted mean of
every number in the result. That is exact for a slice-additive score and an
approximation for the others (class imbalance and representation rate among
them): each slice is scored on its own rows. The per-slice results are kept in
--out next to the combined one.

    mpirun -n 4 python mpi_metrics_prototype.py DESCRIPTOR --out results.json

Rank 0 prints one JSON line with timings, per-rank memory and the rows read.
"""

import time

T_START = time.time()

import argparse  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import resource  # noqa: E402
import sys  # noqa: E402

from mpi4py import MPI  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from benchmark_scaling import WORKLOADS  # noqa: E402

from aidrin.file_handling.file_parser import read_file  # noqa: E402
from aidrin.file_handling.readers import pdc_reader  # noqa: E402
from aidrin.file_handling.readers.pdc_reader import load_descriptor, pdc_read_session  # noqa: E402
from aidrin.headless.api import _pdc_projection, run_metric  # noqa: E402


def peak_mb():
    usage = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return usage / (1e6 if sys.platform == "darwin" else 1e3)


def read_only_rows(rank, size):
    """Make AIDRIN's PDC reader fetch this rank's equal slice of rows instead of whole objects."""

    def _read_arrays(self, names, total_rows):
        start, stop = rank * total_rows // size, (rank + 1) * total_rows // size
        return self._read_sampled(names, [(start, stop)])  # one region per object, through the session cache

    pdc_reader.pdcReader._read_arrays = _read_arrays


RATIO = re.compile(r"^(Column: '.*', Probability ratio for )'(.*)' to '(.*)'$")


def for_gather(results):
    """Drop chart images, and write each representation ratio as 'a to b' with a < b, so slices line up.

    AIDRIN names a ratio by the larger group first, which can differ from slice to slice.
    """
    out = {}
    for name, result in results.items():
        if not isinstance(result, dict):
            out[name] = result
            continue
        result = {k: v for k, v in result.items() if "Visualization" not in k}
        ratios = result.get("Probability ratios")
        if isinstance(ratios, dict):
            fixed = {}
            for key, value in ratios.items():
                m = RATIO.match(key)
                if m and m.group(2) > m.group(3) and isinstance(value, (int, float)) and value:
                    key, value = f"{m.group(1)}'{m.group(3)}' to '{m.group(2)}'", 1 / value
                fixed[key] = value
            result["Probability ratios"] = fixed
        out[name] = result
    return out


def larger_group_first(ratios):
    """Turn combined ratios back into AIDRIN's form: larger group first, so every ratio is >= 1."""
    out = {}
    for key, value in ratios.items():
        m = RATIO.match(key)
        if m and isinstance(value, (int, float)) and 0 < value < 1:
            key, value = f"{m.group(1)}'{m.group(3)}' to '{m.group(2)}'", 1 / value
        out[key] = value
    return out


def combine(results, weights):
    """Row-weighted mean of every number in the slice results; other values come from the first slice."""
    first = results[0]
    if isinstance(first, dict):
        keys = list(dict.fromkeys(k for r in results if isinstance(r, dict) for k in r))
        out = {}
        for k in keys:
            have = [(r[k], w) for r, w in zip(results, weights) if isinstance(r, dict) and k in r]
            out[k] = combine([v for v, _ in have], [w for _, w in have])
        return out
    if isinstance(first, (int, float)) and not isinstance(first, bool):
        nums = [(v, w) for v, w in zip(results, weights) if isinstance(v, (int, float)) and not isinstance(v, bool)]
        total = sum(w for _, w in nums)
        return sum(v * w for v, w in nums) / total if total else None
    return first


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("descriptor")
    parser.add_argument("--workload", choices=sorted(WORKLOADS), default="single")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    comm = MPI.COMM_WORLD
    rank, size = comm.Get_rank(), comm.Get_size()
    t_import = time.time() - T_START
    desc, metrics = args.descriptor, WORKLOADS[args.workload]
    if load_descriptor(desc)["sample"] is not None:
        raise SystemExit("Use a descriptor without \"sample\": each rank already reads its own slice of rows.")

    # The objects the workload needs: the union of each metric's projection, or everything if any metric needs it.
    needed = set()
    for name, kwargs in metrics.items():
        cols = _pdc_projection(name, desc, None, kwargs)
        if cols is None:
            needed = None
            break
        needed.update(cols)
    keys = [o for o in load_descriptor(desc)["objects"] if needed is None or o in needed]
    read_only_rows(rank, size)

    with pdc_read_session():
        comm.Barrier()
        t0 = time.time()
        df = read_file((desc, "d.pdc", ".pdc", keys))  # AIDRIN's read: this rank's rows, into AIDRIN's table
        t_read = time.time() - t0
        rows = len(df)
        del df

        t0 = time.time()
        results = {name: run_metric(name, desc, save_images=False, **kwargs) for name, kwargs in metrics.items()}
        t_metrics = time.time() - t0

    gathered = comm.gather({"results": for_gather(results), "rows": rows, "read_s": t_read, "metrics_s": t_metrics,
                            "import_s": t_import, "peak_mb": peak_mb()}, root=0)
    if rank != 0:
        return

    weights = [g["rows"] for g in gathered]
    combined = {name: combine([g["results"][name] for g in gathered], weights) for name in metrics}
    for result in combined.values():
        if isinstance(result, dict) and isinstance(result.get("Probability ratios"), dict):
            result["Probability ratios"] = larger_group_first(result["Probability ratios"])
    with open(args.out, "w") as fh:
        json.dump({"combined": combined, "per_slice": [{"rows": g["rows"], **g["results"]} for g in gathered]},
                  fh, default=str)

    print(json.dumps({
        "ranks": size, "objects_read": keys, "rows_read": sum(weights),
        "import_s_max": round(max(g["import_s"] for g in gathered), 3),
        "read_s_max": round(max(g["read_s"] for g in gathered), 3),
        "metrics_s_max": round(max(g["metrics_s"] for g in gathered), 3),
        "total_s_rank0": round(time.time() - T_START, 3),
        "peak_mb_per_rank": [round(g["peak_mb"]) for g in gathered],
    }))


if __name__ == "__main__":
    main()
