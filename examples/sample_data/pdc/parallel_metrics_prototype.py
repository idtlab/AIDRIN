"""Prototype, not part of AIDRIN: run a workload's metrics one after another or in parallel processes.

The process reads the PDC data once (it is the only PDC client: a non-MPI client
holds port 8000), reading only the columns the workload's metrics need. In
parallel mode it then forks one child per metric; children inherit the read data
through the shared-read cache and never contact the server. Prints one JSON line
with its step timings; writes the metric results to --out.

    python parallel_metrics_prototype.py DESCRIPTOR {seq|par} --workload single --out results.json
"""

import argparse
import json
import multiprocessing as mp
import os
import resource
import sys
import time

T_START = time.time()

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from benchmark_scaling import WORKLOADS  # noqa: E402

from aidrin.file_handling.file_parser import read_file  # noqa: E402
from aidrin.file_handling.readers import pdc_reader  # noqa: E402
from aidrin.file_handling.readers.pdc_reader import allow_sampling, load_descriptor, pdc_read_session  # noqa: E402
from aidrin.headless.api import _pdc_projection, run_metric  # noqa: E402


def peak_mb():
    usage = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return usage / (1e6 if sys.platform == "darwin" else 1e3)


def run_one(desc, name, kwargs):
    t0 = time.time()
    result = run_metric(name, desc, save_images=False, **kwargs)
    return {"metric": name, "seconds": round(time.time() - t0, 3), "peak_mb": round(peak_mb()), "result": result}


def child(desc, name, kwargs, queue):
    queue.put(run_one(desc, name, kwargs))


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("descriptor")
    parser.add_argument("how", choices=["seq", "par"])
    parser.add_argument("--workload", choices=sorted(WORKLOADS), default="single")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    metrics = WORKLOADS[args.workload]
    desc = args.descriptor
    t_import = time.time() - T_START

    # The objects the workload needs: the union of each metric's projection, or everything if any metric needs it.
    needed = set()
    for name, kwargs in metrics.items():
        cols = _pdc_projection(name, desc, None, kwargs)
        if cols is None:
            needed = None
            break
        needed.update(cols)
    objects = load_descriptor(desc)["objects"]
    keys = [o for o in objects if needed is None or o in needed]

    with pdc_read_session(), allow_sampling():
        t0 = time.time()
        read_file((desc, "d.pdc", ".pdc", keys))  # one read; fills the shared-read cache
        t_read = time.time() - t0
        # The container was checked during that read; children must not contact the server again.
        pdc_reader.PDCClient.check_container = lambda self, name: None

        t0 = time.time()
        if args.how == "seq":
            runs = [run_one(desc, name, kwargs) for name, kwargs in metrics.items()]
        else:
            ctx = mp.get_context("fork")
            queue = ctx.Queue()
            procs = [ctx.Process(target=child, args=(desc, name, kwargs, queue)) for name, kwargs in metrics.items()]
            for p in procs:
                p.start()
            runs = [queue.get() for _ in procs]
            for p in procs:
                p.join()
        t_metrics = time.time() - t0

    order = list(metrics)
    runs.sort(key=lambda r: order.index(r["metric"]))
    with open(args.out, "w") as fh:
        json.dump({r["metric"]: r["result"] for r in runs}, fh, default=str)
    print(json.dumps({
        "how": args.how, "objects_read": keys, "import_s": round(t_import, 3), "read_s": round(t_read, 3),
        "metrics_s": round(t_metrics, 3), "total_s": round(time.time() - T_START, 3), "parent_peak_mb": round(peak_mb()),
        "per_metric": [{k: r[k] for k in ("metric", "seconds", "peak_mb")} for r in runs],
    }))


if __name__ == "__main__":
    main()
