"""Write a synthetic dataset into a running PDC server for the scaling demo.

Creates one 1D object per column (``demo_age``, ``demo_sex``, ...) in the
container ``aidrin_demo``, replacing any earlier copies, and writes two
descriptors to ``--out``: ``demo.pdc`` (every row) and ``demo_sampled.pdc``
(the same objects with a ``"sample"`` entry). See ``scaling_demo.sh``.

    PDC_TMPDIR=/path/to/pdc_tmp python examples/sample_data/pdc/load_demo.py --rows 2000000 --out ./pdc_demo
"""

import argparse
import json
import os
import sys

import numpy as np

CONTAINER = "aidrin_demo"


def make_columns(rows: int) -> dict:
    rng = np.random.default_rng(42)
    income = rng.normal(52000, 15000, rows)
    income[rng.random(rows) < 0.03] = np.nan  # 3% missing
    score = rng.random(rows)
    score[rng.random(rows) < 0.01] = np.nan  # 1% missing
    return {
        "demo_age": rng.integers(18, 90, rows, dtype=np.int32),
        "demo_sex": rng.integers(0, 2, rows, dtype=np.int32),
        "demo_zip": rng.integers(0, 50, rows, dtype=np.int32),
        "demo_hours": rng.integers(10, 70, rows, dtype=np.int32),
        "demo_income": income,
        "demo_score": score,
        "demo_label": (rng.random(rows) < 0.2).astype(np.int32),  # imbalanced: 20% positive
    }


def write_descriptors(out: str, names: list, tmpdir: str, sample_rows: int) -> None:
    os.makedirs(out, exist_ok=True)
    base = {"objects": names, "container": CONTAINER, "pdc_tmpdir": os.path.abspath(tmpdir)}
    with open(os.path.join(out, "demo.pdc"), "w") as fh:
        json.dump(base, fh, indent=2)
    with open(os.path.join(out, "demo_sampled.pdc"), "w") as fh:
        json.dump({**base, "sample": {"rows": sample_rows, "blocks": 64, "seed": 0}}, fh, indent=2)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--rows", type=int, default=2_000_000, help="rows per column (default 2,000,000)")
    parser.add_argument("--sample-rows", type=int, default=None, help="rows in demo_sampled.pdc (default 5%% of --rows)")
    parser.add_argument("--out", default="pdc_demo", help="directory for the descriptors (default ./pdc_demo)")
    args = parser.parse_args(argv)

    try:
        import pdc
    except ImportError:
        sys.exit("PDCpy is not installed. See https://github.com/hpc-io/PDCpy.")

    from aidrin.file_handling.readers.pdc_reader import PDCError, check_server, configure_pdc_logging

    tmpdir = os.environ.get("PDC_TMPDIR")
    if not tmpdir:
        sys.exit("Set PDC_TMPDIR to the directory the PDC server was started with.")
    try:
        check_server(tmpdir)
    except PDCError as exc:
        sys.exit(str(exc))

    columns = make_columns(args.rows)
    configure_pdc_logging(pdc)
    pdc.init()
    try:
        container = pdc.Container.get(CONTAINER)
    except pdc.PDCError:
        container = pdc.Container(CONTAINER)

    for name, values in columns.items():
        try:
            pdc.Object.get(name).delete()  # replace an earlier run's copy, which may have another length
        except pdc.PDCError:
            pass
        container.object_from_array(name, np.ascontiguousarray(values))
        print(f"{name}: wrote {len(values):,} values ({values.dtype}, {values.nbytes / 1e6:.0f} MB)")

    sample_rows = args.sample_rows or max(1, args.rows // 20)
    write_descriptors(args.out, list(columns), tmpdir, sample_rows)
    print(f"Descriptors: {os.path.join(args.out, 'demo.pdc')} and demo_sampled.pdc ({sample_rows:,} sampled rows)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
