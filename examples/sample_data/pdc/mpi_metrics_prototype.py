"""Prototype, not part of AIDRIN: compute metrics with several PDC clients launched together by MPI.

This follows PDC's own parallel-read pattern (examples/bdcats.c in the PDC repo):
every MPI rank is a PDC client, reads only its own share of the rows, and works
on that share; results are combined at the end. Launching clients with MPI is
also what lets several of them run on one machine.

Each rank reads its slice of the columns the workload needs (or its share of
the descriptor's sample blocks), counts the values in it, and rank 0 adds the
counts up and applies AIDRIN's formulas. Only metrics whose result follows from
value counts are supported: class imbalance (EU distance, AIDRIN's default) and
representation rate.

    mpirun -n 4 python mpi_metrics_prototype.py DESCRIPTOR {exact|sampled} --out results.json

Rank 0 prints one JSON line with timings, per-rank memory and the rows read.
"""

import time

T_START = time.time()

import argparse  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import resource  # noqa: E402
import sys  # noqa: E402
from collections import Counter  # noqa: E402
from math import sqrt  # noqa: E402

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from mpi4py import MPI  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from benchmark_scaling import WORKLOADS  # noqa: E402

from aidrin.file_handling.readers.pdc_reader import PDCClient, load_descriptor, plan_blocks  # noqa: E402


def peak_mb():
    usage = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return usage / (1e6 if sys.platform == "darwin" else 1e3)


def imbalance_degree_eu(counts):
    """AIDRIN's imbalance_degree (EU distance) from class counts, step for step."""
    class_counts = np.array([counts[k] for k in sorted(counts)])  # np.unique order
    if len(class_counts) == 0:
        return None
    if len(class_counts) == 1:
        return 0.0
    empirical = class_counts / class_counts.sum()
    K = len(class_counts)
    e = 1 / K
    m = len(empirical[empirical < e])
    i_m = np.concatenate((np.zeros(m), np.ones(K - m - 1) * (1 / K), np.array([1 - (K - m - 1) / K])))

    def eu(d, e_):
        return sqrt(np.vectorize(lambda p: pow(p - e_, 2))(np.array(d)).sum())

    dist_ed, dist_im = eu(empirical, e), eu(i_m, e)
    if dist_ed == 0 or dist_im == 0:
        return 0.0
    return (dist_ed / dist_im) + (m - 1)


def representation_rates(column, counts):
    """AIDRIN's calculate_representation_rate for one column, from value counts."""
    shares = pd.Series(counts).sort_values(ascending=False)
    shares = shares / shares.sum()
    out, seen = {}, set()
    for a in shares.index:
        for b in shares.index:
            if a == b or f"{b} vs {a}" in seen:
                continue
            seen.add(f"{a} vs {b}")
            out[f"Column: '{column}', Probability ratio for '{a}' to '{b}'"] = shares[a] / shares[b]
    return out


def needed_columns(workload):
    cols = []
    for name, kwargs in WORKLOADS[workload].items():
        if name == "class_imbalance":
            cols.append(kwargs["target_column"])
        elif name == "representation_rate":
            cols.extend(kwargs["columns"])
        else:
            raise SystemExit(f"{name} is not supported by this prototype: its result does not follow from value counts.")
    return list(dict.fromkeys(cols))


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("descriptor")
    parser.add_argument("mode", choices=["exact", "sampled"])
    parser.add_argument("--workload", default="single")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    comm = MPI.COMM_WORLD
    rank, size = comm.Get_rank(), comm.Get_size()
    t_import = time.time() - T_START

    spec = load_descriptor(args.descriptor)
    columns = needed_columns(args.workload)
    t0 = time.time()
    client = PDCClient.get(spec["pdc_tmpdir"])
    total_rows = client.describe(columns[0])[0][0]
    t_connect = time.time() - t0

    # This rank's row ranges: an equal slice of the rows, or every size-th block of the sample plan.
    if args.mode == "exact" or spec["sample"] is None:
        blocks = [(rank * total_rows // size, (rank + 1) * total_rows // size)]
    else:
        s = spec["sample"]
        plan = plan_blocks(total_rows, s["rows"], s["blocks"], s["seed"]) or [(0, total_rows)]
        blocks = plan[rank::size]

    comm.Barrier()
    t0 = time.time()
    arrays = client.read_blocks(columns, blocks) if blocks else {c: np.array([]) for c in columns}
    t_read = time.time() - t0

    t0 = time.time()
    counts = {}
    for col, arr in arrays.items():
        if arr.dtype.kind == "f":
            arr = arr[~np.isnan(arr)]
        values, n = np.unique(arr, return_counts=True)
        counts[col] = dict(zip(values.tolist(), n.tolist()))
    rows_read = len(next(iter(arrays.values())))
    del arrays
    t_count = time.time() - t0

    t0 = time.time()
    gathered = comm.gather({"counts": counts, "rows": rows_read, "read_s": t_read, "count_s": t_count,
                            "import_s": t_import, "connect_s": t_connect, "peak_mb": peak_mb()}, root=0)
    t_gather = time.time() - t0
    if rank != 0:
        return

    t0 = time.time()
    merged = {col: Counter() for col in columns}
    for g in gathered:
        for col, c in g["counts"].items():
            merged[col].update(c)
    results = {}
    for name, kwargs in WORKLOADS[args.workload].items():
        if name == "class_imbalance":
            results[name] = {"Imbalance degree": {"Imbalance Degree score": imbalance_degree_eu(merged[kwargs["target_column"]])}}
        elif name == "representation_rate":
            ratios = {}
            for col in kwargs["columns"]:
                ratios.update(representation_rates(col, merged[col]))
            results[name] = {"Probability ratios": ratios}
    t_combine = time.time() - t0
    with open(args.out, "w") as fh:
        json.dump(results, fh, default=float)

    print(json.dumps({
        "ranks": size, "mode": args.mode, "columns": columns, "total_rows": int(total_rows),
        "rows_read": sum(g["rows"] for g in gathered),
        "import_s_max": round(max(g["import_s"] for g in gathered), 3),
        "connect_s_max": round(max(g["connect_s"] for g in gathered), 3),
        "read_s_max": round(max(g["read_s"] for g in gathered), 3),
        "count_s_max": round(max(g["count_s"] for g in gathered), 3),
        "gather_s": round(t_gather, 3), "combine_s": round(t_combine, 4),
        "total_s_rank0": round(time.time() - T_START, 3),
        "peak_mb_per_rank": [round(g["peak_mb"]) for g in gathered],
    }))


if __name__ == "__main__":
    main()
