# End-to-end eval results — aidrin skill

Evaluated against `examples/sample_data/` on 2026-06-23. CLI invocation: `uv run aidrin`.

---

## Scenario 1: Training intent — zero-arg baseline + training metrics (CSV)

**Commands:**
```bash
# Batch config: {"file_path":"examples/sample_data/csv/adult.csv","metrics":["completeness","duplicity","outliers"]}
uv run aidrin batch /tmp/dq.json
uv run aidrin run class-imbalance examples/sample_data/csv/adult.csv income
uv run aidrin run feature-relevance examples/sample_data/csv/adult.csv workclass,occupation age,capital.gain income
```

**Outcome:** All three commands exited 0 and returned valid JSON.
- `completeness`: all 16 columns score 1.0 (no missing values).
- `duplicity`: 0.0 (no duplicates).
- `outliers`: `hours.per.week` highest at 0.2766; overall 0.0498.
- `class-imbalance`: Imbalance Degree 0.5184 (moderately skewed toward `<=50K`).
- `feature-relevance`: Pearson correlations returned for one-hot expanded categoricals and numerical columns.

**PASS** — building blocks for training intent work end-to-end on CSV.

---

## Scenario 2: Non-CSV schema read (JSON file — highest-risk path)

**Commands:**
```python
from aidrin.file_handling.file_parser import read_file
df = read_file(("examples/sample_data/json/adult.json", "adult.json", ".json"))
print(df.columns.tolist())  # -> ['ID', 'age', 'workclass', ..., 'income']
print(df.shape)              # -> (32561, 16)
```
```bash
uv run aidrin run class-imbalance examples/sample_data/json/adult.json income
```

**Outcome:** `read_file` returned the same 16 columns as the CSV (no reshape surprises for this dataset). `aidrin run` on the JSON file exited 0 and returned identical JSON output to the CSV run (Imbalance Degree 0.5184).

**PASS** — non-CSV schema read and metric execution work correctly; SKILL.md Step 3 advice to use `read_file` is sound.

---

## Scenario 3: Absent metric → scaffold custom metric end-to-end

User requests `data_drift`, which does not exist in the built-in metric catalogue.
The correct skill behavior: detect absence at preflight, offer to scaffold.

**Commands:**
```bash
# Step 1 — preflight confirms absence
aidrin list | grep data_drift || echo "absent"
# → "absent"

# Step 2 — scaffold (CLI path; MCP uses create_custom_metric)
aidrin add-custom-module data_drift --dir /path/to/project/

# Step 3 — implement metric() in the generated CustomDR class, then run
aidrin run custom /path/to/project/data_drift.py examples/sample_data/csv/adult.csv metric
```

**Outcome:**
- `aidrin list | grep data_drift` returned nothing (absence confirmed).
- `aidrin add-custom-module data_drift --dir <dir>` exited 0, printed the template path and next-step instructions.
- Unedited scaffold ran immediately and returned `{"message": "Placeholder metric. Implement your logic here."}`, exit 0.

**PASS** — absent-metric detection + scaffold + run path works end-to-end.
Skill correctly says to offer `create_custom_metric` / `aidrin add-custom-module`
when `list_metrics()` / `aidrin list` does not contain the requested metric.

---

## Scenario 4: Error isolation — deliberate bad column

**Command:**
```bash
uv run aidrin run class-imbalance examples/sample_data/csv/adult.csv NoSuchColumn; echo "exit=$?"
```

**Outcome:**
```json
{"Error": "Target feature 'NoSuchColumn' not found in the dataset", "ErrorType": "Validation Error", ...}
exit=1
```

**Important finding:** a result carrying `ErrorType` exits 1, and `Error: <ErrorType>: <message>` also goes to stderr; the error JSON is still printed to stdout. A result with a plain `"Error"` key and no `"ErrorType"` (the metric ran but cannot score the input) exits 0, as does a per-metric error nested inside `aidrin batch` output. So the exit code catches failed runs but not every error: the skill must still inspect the JSON for an `"Error"` key. The skill's Step 7 instruction to "record as 'Not run: <reason>' and continue" is the correct pattern either way.

**PASS** — error isolation works at both the exit-code and JSON-body level. The skill's workflow handles it by running metrics individually and inspecting output.

---

## Scenario 5: Data-structure metrics (zero-arg) — max-pairwise-correlation, skewness, kurtosis

**Commands:**
```bash
aidrin run max-pairwise-correlation examples/sample_data/csv/adult.csv
aidrin run skewness examples/sample_data/csv/adult.csv
aidrin run kurtosis examples/sample_data/csv/adult.csv
```

**Outcome:** All three exited 0 and returned valid JSON; output keys match the
reference entries in metrics.md.
- `max-pairwise-correlation`: 0.3595 (`ID ~ capital.loss`), 7 numeric features considered.
- `skewness`: most skewed `capital.gain` (11.95).
- `kurtosis`: most extreme `capital.gain` (excess 154.80).

Constant/non-numeric columns are excluded automatically; no column arguments needed.

**PASS** — the zero-arg data-structure metrics work end-to-end and their reported
keys match what the skill documents.

---

## Summary

| Scenario | Result |
|---|---|
| 1. Training intent (CSV batch + per-metric run) | PASS |
| 2. Non-CSV schema read + metric run (JSON) | PASS |
| 3. Absent metric (`data_drift`) → scaffold + run end-to-end | PASS |
| 4. Error isolation — bad column, exit code behavior | PASS (exits 1; plain `Error` results exit 0) |
| 5. Data-structure metrics (max-pairwise-correlation, skewness, kurtosis) | PASS |

All core building blocks work. One behavioral note: `aidrin run` exits 1 when the result carries `"ErrorType"` (e.g. `"ErrorType": "Validation Error"`), but exits 0 for a plain `"Error"` result and for a per-metric error inside `batch`. The skill's per-metric isolation pattern handles this correctly in practice; skill authors should inspect JSON output as well as the exit code.
