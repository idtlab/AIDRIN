"""Tests for the categorical summary in ``aidrin.headless.api.summarize_dataset``."""

import json

from aidrin.headless.api import summarize_dataset


def test_all_null_categorical_column_does_not_crash(tmp_path):
    """An all-null column (common in JSON/Parquet) used to raise
    "cannot convert float NaN to integer" because describe() reports top/freq as NaN.
    """
    path = tmp_path / "data.json"
    path.write_text(
        json.dumps(
            [
                {"a": 1, "b": "x", "empty": None},
                {"a": 2, "b": "y", "empty": None},
                {"a": 3, "b": "x", "empty": None},
                {"a": 4, "b": "z", "empty": None},
            ]
        )
    )

    result = summarize_dataset(str(path))

    assert result["categorical"]["empty"] == {"count": 0, "unique": 0, "top": "—", "freq": 0, "missing": 4}
    assert result["categorical"]["b"] == {"count": 4, "unique": 3, "top": "x", "freq": 2, "missing": 0}
