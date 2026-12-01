"""Benchmark how AIDRIN's cost grows with dataset size, from a Parquet file and from PDC.

For each size, the same synthetic data (load_demo.make_columns) is written into
PDC (and to a Parquet file when a Parquet mode runs), and one workload of
metrics is timed in each requested mode:

  parquet            AIDRIN reading a Parquet file (its frame cache on, started cold)
  pdc_plain          PDC, every metric reads every object, no shared read
  pdc_exact          PDC with column projection and the shared read (exact results)
  pdc_sampled        PDC reading a fixed-size sample of rows (estimates)
  proto_exact_seq    parallel_metrics_prototype.py, exact, metrics one after another
  proto_exact_par    the same, one forked process per metric
  proto_sampled_seq  the prototype on the sampled descriptor, one after another
  proto_sampled_par  the same, one forked process per metric

The first four run ``aidrin batch``. Each run is its own process; the script
records wall time and that process's peak memory (for the prototype, also its
own step timings). Needs a running pdc_server and PDC_TMPDIR, like scaling_demo.sh.

    PDC_TMPDIR=/path/to/pdc_tmp python examples/sample_data/pdc/benchmark_scaling.py \\
        --workload single --repeat 3 --sizes 2500000 5000000 10000000 20000000 40000000 --work ~/pdc/bench
"""

import argparse
import glob
import json
import os
import subprocess
import sys
import tempfile
import time

import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from load_demo import make_columns  # noqa: E402

# metric -> the batch-config arguments it needs
WORKLOADS = {
    # Six metrics: three read the whole table, three name one or two columns.
    "mixed": {
        "completeness": {},
        "outliers": {},
        "skewness": {},
        "class_imbalance": {"target_column": "demo_label"},
        "statistical_rates": {"y_true_column": "demo_label", "sensitive_attribute_column": "demo_sex"},
        "representation_rate": {"columns": ["demo_sex"]},
    },
    # Two light metrics that each read one column, so column projection applies fully.
    "single": {
        "class_imbalance": {"target_column": "demo_label"},
        "representation_rate": {"columns": ["demo_sex"]},
    },
}
BATCH_MODES = ["parquet", "pdc_plain", "pdc_exact", "pdc_sampled"]
PROTO_MODES = ["proto_exact_seq", "proto_exact_par", "proto_sampled_seq", "proto_sampled_par"]
MODES = BATCH_MODES + PROTO_MODES


def run_measured_peak(cmd, env):
    """Run cmd; return (wall s, peak memory MB of the process from wait4, exit code, last stdout line, stderr tail)."""
    start = time.time()
    with tempfile.TemporaryFile("w+") as err_file:
        proc = subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=err_file, text=True)
        # Read stdout to EOF (stderr goes to a file, so neither pipe can fill), then reap with wait4 for rusage.
        out = proc.stdout.read()
        _, status, usage = os.wait4(proc.pid, 0)
        err_file.seek(0)
        err = err_file.read()
    proc.returncode = os.waitstatus_to_exitcode(status)
    wall = time.time() - start
    peak = usage.ru_maxrss / (1e6 if sys.platform == "darwin" else 1e3)
    lines = [line for line in out.splitlines() if line.strip()]
    return wall, peak, proc.returncode, (lines[-1] if lines else ""), err[-600:]


def batch_config(path, data_path, workload, selected_keys=None):
    cfg = {"file_path": data_path, "metrics": list(WORKLOADS[workload]), "save_images": False}
    for kwargs in WORKLOADS[workload].values():
        cfg.update(kwargs)
    if selected_keys:
        cfg["selected_keys"] = selected_keys
    with open(path, "w") as fh:
        json.dump(cfg, fh, indent=2)
    return path


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--sizes", type=int, nargs="+", default=[2_500_000, 5_000_000, 10_000_000, 20_000_000])
    parser.add_argument("--sample-rows", type=int, default=1_000_000)
    parser.add_argument("--work", default=os.path.expanduser("~/pdc/bench"))
    parser.add_argument("--workload", choices=sorted(WORKLOADS), default="mixed")
    parser.add_argument("--modes", nargs="+", choices=MODES, default=BATCH_MODES, help="modes to run (default: the batch modes)")
    parser.add_argument("--repeat", type=int, default=1, help="runs per mode and size")
    parser.add_argument("--label", default=None, help="tag stored with each result, e.g. the PDC server count")
    parser.add_argument("--aidrin", default=os.path.join(os.path.dirname(sys.executable), "aidrin"))
    args = parser.parse_args(argv)

    if not os.environ.get("PDC_TMPDIR"):
        sys.exit("Set PDC_TMPDIR to the pdc_tmp directory of the running pdc_server.")
    os.makedirs(args.work, exist_ok=True)
    results_path = os.path.join(args.work, "results.jsonl")
    base_env = dict(os.environ)
    proto = os.path.join(HERE, "parallel_metrics_prototype.py")

    for rows in args.sizes:
        tag = f"{rows // 1_000_000 if rows % 1_000_000 == 0 else rows / 1e6}M"
        run_dir = os.path.join(args.work, f"rows_{rows}")
        os.makedirs(run_dir, exist_ok=True)
        print(f"\n=== {rows:,} rows, workload '{args.workload}': writing data", flush=True)

        objects = list(make_columns(1))  # names only
        parquet_path = os.path.join(run_dir, "demo.parquet")
        if "parquet" in args.modes:
            pd.DataFrame(make_columns(rows)).to_parquet(parquet_path, index=False)

        # A separate process writes PDC: a client holds port 8000 until it exits.
        load = subprocess.run(
            [sys.executable, os.path.join(HERE, "load_demo.py"), "--rows", str(rows),
             "--sample-rows", str(args.sample_rows), "--out", run_dir],
            env=base_env, capture_output=True, text=True,
        )
        if load.returncode:
            sys.exit(f"Writing to PDC failed:\n{load.stderr[-2000:]}")
        exact_pdc, sampled_pdc = os.path.join(run_dir, "demo.pdc"), os.path.join(run_dir, "demo_sampled.pdc")

        def command(mode, out_json):
            if mode in BATCH_MODES:
                data, keys, env = {
                    "parquet": (parquet_path, None, {}),
                    "pdc_plain": (exact_pdc, objects, {"AIDRIN_FRAME_CACHE": "0"}),
                    "pdc_exact": (exact_pdc, None, {}),
                    "pdc_sampled": (sampled_pdc, None, {}),
                }[mode]
                cfg = batch_config(os.path.join(run_dir, f"{mode}.json"), data, args.workload, keys)
                return [args.aidrin, "batch", cfg, "-o", out_json], env
            _, kind, how = mode.split("_")
            desc = exact_pdc if kind == "exact" else sampled_pdc
            return [sys.executable, proto, desc, how, "--workload", args.workload, "--out", out_json], {}

        for rep in range(1, args.repeat + 1):
            for mode in args.modes:
                for sidecar in glob.glob(parquet_path + ".*"):  # start every Parquet run cold
                    os.remove(sidecar)
                out_json = os.path.join(run_dir, f"{mode}.out.json")
                cmd, extra_env = command(mode, out_json)
                wall, peak_mb, code, last, err = run_measured_peak(cmd, {**base_env, **extra_env})
                record = {"rows": rows, "mode": mode, "rep": rep, "workload": args.workload,
                          "seconds": round(wall, 2), "peak_mb": round(peak_mb), "exit": code}
                if args.label:
                    record["label"] = args.label
                if mode in PROTO_MODES and code == 0:
                    record["steps"] = json.loads(last)
                if code:
                    record["stderr"] = err
                with open(results_path, "a") as fh:
                    fh.write(json.dumps(record) + "\n")
                print(f"  {tag:>5} rep {rep} {mode:18s} {wall:7.2f}s  {peak_mb:8,.0f} MB  exit {code}", flush=True)

        if os.path.exists(parquet_path):  # disk space: keep only the descriptors and results
            os.remove(parquet_path)
        for sidecar in glob.glob(parquet_path + ".*"):
            os.remove(sidecar)

    print(f"\nResults: {results_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
