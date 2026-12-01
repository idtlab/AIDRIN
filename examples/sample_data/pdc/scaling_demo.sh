#!/usr/bin/env bash
# Show AIDRIN's PDC column projection, shared reads and sampling against a live PDC server.
#
# Usage (with pdc_server already running in the directory that holds $PDC_TMPDIR):
#   PDC_TMPDIR=/path/to/pdc_tmp examples/sample_data/pdc/scaling_demo.sh [ROWS]
#
# Set AIDRIN=/path/to/aidrin if the aidrin command is not on PATH (e.g. .venv/bin/aidrin).
set -euo pipefail

: "${PDC_TMPDIR:?Set PDC_TMPDIR to the pdc_tmp directory of the running pdc_server}"

# macOS drops DYLD_LIBRARY_PATH when it starts /bin/bash, so rebuild it from the install dirs.
if [[ "$(uname)" == "Darwin" && -n "${PDC_DIR:-}" ]]; then
    export DYLD_LIBRARY_PATH="$PDC_DIR/lib${MERCURY_DIR:+:$MERCURY_DIR/lib}${LIBFABRIC_DIR:+:$LIBFABRIC_DIR/lib}${DYLD_LIBRARY_PATH:+:$DYLD_LIBRARY_PATH}"
fi

ROWS="${1:-2000000}"
AIDRIN="${AIDRIN:-aidrin}"
PYTHON="${PYTHON:-python}"
command -v "$PYTHON" >/dev/null && command -v "$AIDRIN" >/dev/null ||
    { echo "Activate AIDRIN's virtualenv first (source .venv/bin/activate), or set PYTHON and AIDRIN." >&2; exit 1; }
HERE="$(cd "$(dirname "$0")" && pwd)"
OUT="${OUT:-$PWD/pdc_demo}"
TIMEFORMAT='  -> took %Rs'

step() { printf '\n==== %s ====\n' "$*"; }
run() { printf '\n$ %s\n' "$*"; time "$@"; }

step "1. Write ${ROWS} rows x 7 columns into PDC (one object per column)"
run "$PYTHON" "$HERE/load_demo.py" --rows "$ROWS" --out "$OUT"

step "2. What the descriptor points at (metadata only, no data read)"
run "$AIDRIN" inventory "$OUT/demo.pdc"

step "3. Column projection: completeness reads all 7 objects, class-imbalance reads only demo_label"
run "$AIDRIN" run completeness "$OUT/demo.pdc" -v -o "$OUT/completeness.json"
run "$AIDRIN" run class-imbalance "$OUT/demo.pdc" demo_label -v -o "$OUT/class_imbalance.json"

step "4. Shared read: data-quality runs 3 metrics; without the cache each one fetches every object again"
printf '\n(shared read off: AIDRIN_FRAME_CACHE=0)'
AIDRIN_FRAME_CACHE=0 run "$AIDRIN" data-quality "$OUT/demo.pdc"
printf '\n(shared read on: the default)'
run "$AIDRIN" data-quality "$OUT/demo.pdc"

step "5. Sampling: the same data-quality on a 5% sample (compare the numbers with step 4)"
run "$AIDRIN" data-quality "$OUT/demo_sampled.pdc"

step "6. A metric that needs every row is refused on the sampled descriptor"
run "$AIDRIN" run k-anonymity "$OUT/demo_sampled.pdc" demo_age,demo_sex,demo_zip

printf '\nDone. JSON results are in %s\n' "$OUT"
