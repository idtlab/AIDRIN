import logging
from unittest.mock import patch

import pandas as pd

from aidrin.structured_data_metrics.outliers import outliers

SECRET = "secret-detail-/srv/aidrin/uploads/abc_private.csv"


def test_outliers_failure_hides_exception_text(caplog):
    df = pd.DataFrame({"x": [1.0, 2.0, 3.0]})
    with patch("aidrin.structured_data_metrics.outliers.read_file", return_value=df), \
            patch.object(pd.DataFrame, "select_dtypes", side_effect=ValueError(SECRET)), \
            caplog.at_level(logging.ERROR):
        result = outliers(("data.csv", "data.csv", ".csv"), include_visualization=False)
    assert result == {"Error": "Outlier detection failed."}
    assert SECRET not in str(result)
    assert SECRET in caplog.text
