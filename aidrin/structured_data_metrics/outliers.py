import base64
import io
import logging

import matplotlib.pyplot as plt
import numpy as np
from celery import Task, shared_task
from celery.exceptions import SoftTimeLimitExceeded

from aidrin.file_handling.file_parser import read_file

logger = logging.getLogger(__name__)


@shared_task(bind=True, ignore_result=False)
def outliers(self: Task, file_info, include_visualization=True):
    """Detect outliers in numerical columns using the IQR method.

    For each numerical column, computes the inter-quartile range (IQR) and
    flags values below ``Q1 - 1.5*IQR`` or above ``Q3 + 1.5*IQR`` as
    outliers.  Columns with zero IQR receive a score of 0. If their
    non-null values vary, they are reported separately because outlier
    detection was skipped.
    Numerical columns with no values at all have no defined score; they are
    left out of the scores and listed under ``"Columns without values"``.
    An overall outlier score is the mean across all column scores.  A bar-chart
    visualisation of per-column scores is included.

    Parameters
    ----------
    file_info : tuple
        ``(file_path, file_name, file_type)`` describing the dataset to read.

    Returns
    -------
    dict
        ``{"Outlier scores": {col: float, "Overall outlier score": float},
        "Outliers Visualization": base64_str}``
        where each per-column score is the proportion of outliers in ``[0, 1]``.
        ``"Columns without values"`` (list of names) is present only when some
        numerical column is entirely empty.
        ``"Nonconstant columns with zero IQR"`` is present only when at least
        one zero-IQR column has distinct non-null values.
        Returns ``{"Error": str}`` if no numerical columns are found, or if none
        of them has any values.
    """
    try:
        logger.info("Outliers task started")
        file = read_file(file_info)

        # Ensure DataFrame columns are strings to avoid numpy array issues
        if hasattr(file, 'columns'):
            file.columns = [str(col) for col in file.columns]

        try:
            out_dict = {}
            # Select numerical columns for outlier detection
            numerical_columns = file.select_dtypes(include=[np.number])

            if numerical_columns.empty:
                return {"Error": "No numerical features found in the dataset."}

            proportions_dict = {}
            columns_without_values = []
            nonconstant_zero_iqr_columns = []

            # Process each column separately
            for col in numerical_columns.columns:
                series = numerical_columns[col].dropna()

                if series.empty:
                    # An all-empty column has no defined outlier proportion. A NaN
                    # score here would poison every aggregate and chart built from
                    # the scores, so report the column separately instead.
                    columns_without_values.append(str(col))
                    continue

                q1 = series.quantile(0.25)
                q3 = series.quantile(0.75)
                IQR = q3 - q1

                if IQR == 0:
                    # Identical quartiles do not imply that every value is equal.
                    if (series != series.iloc[0]).any():
                        nonconstant_zero_iqr_columns.append(str(col))
                    proportions_dict[col] = 0.0
                    continue

                # Identify outliers using IQR
                mask = (series < (q1 - 1.5 * IQR)) | (series > (q3 + 1.5 * IQR))
                proportions_dict[col] = mask.mean()  # proportion of outliers

            if not proportions_dict:
                return {
                    "Error": "No numerical feature has any values, so outliers cannot be scored.",
                    "Columns without values": columns_without_values,
                }

            # Overall score is the mean of the per-column proportions
            proportions_dict["Overall outlier score"] = np.mean(list(proportions_dict.values()))

            # Ensure all column names are strings to avoid numpy array issues
            proportions_dict = {str(k): v for k, v in proportions_dict.items()}

            out_dict["Outlier scores"] = proportions_dict
            if columns_without_values:
                out_dict["Columns without values"] = columns_without_values
            if nonconstant_zero_iqr_columns:
                out_dict["Nonconstant columns with zero IQR"] = nonconstant_zero_iqr_columns

            # Create bar chart for feature-level outlier proportions only
            feature_scores = {
                k: v for k, v in proportions_dict.items() if k != "Overall outlier score"
            }

            if feature_scores and include_visualization:  # only plot if there are valid features
                labels = list(feature_scores.keys())
                values = list(feature_scores.values())
                n = len(labels)
                text_color = "#6b7280"

                fig_height = max(3, n * 0.3)
                fig, ax = plt.subplots(figsize=(8, fig_height))
                fig.patch.set_alpha(0)
                ax.set_facecolor("none")

                bars = ax.barh(range(n), values, color="#D86470", height=0.7)
                ax.set_xlabel("Proportion of Outliers", fontsize=10, color=text_color)
                ax.set_yticks(range(n))
                ax.set_yticklabels(labels, fontsize=9, color=text_color)
                ax.tick_params(axis="x", colors=text_color, labelsize=8)
                ax.set_xlim(0, max(max(values) * 1.15, 0.1))
                ax.invert_yaxis()
                ax.set_ylim(n - 0.5, -0.5)

                for spine in ax.spines.values():
                    spine.set_color(text_color)

                for bar, val in zip(bars, values):
                    if val > max(values) * 0.15:
                        ax.text(val - 0.005, bar.get_y() + bar.get_height() / 2,
                                f'{val:.3f}', ha='right', va='center', fontsize=8, color='white', fontweight='bold')
                    else:
                        ax.text(val + 0.005, bar.get_y() + bar.get_height() / 2,
                                f'{val:.3f}', ha='left', va='center', fontsize=8, color=text_color)

                fig.tight_layout(pad=0.5)

                img_buf = io.BytesIO()
                fig.savefig(img_buf, format="png", dpi=150, transparent=True)
                img_buf.seek(0)
                img_base64 = base64.b64encode(img_buf.read()).decode("utf-8")

                out_dict["Outliers Visualization"] = img_base64
                plt.close(fig)

            logger.info("Outliers task completed: %d numerical columns processed", len(numerical_columns.columns))
            return out_dict

        except Exception as e:
            logger.error("Outlier detection failed: %s", e)
            return {"Error": f"Outlier detection failed: {str(e)}"}

    except SoftTimeLimitExceeded:
        logger.error("Outliers task timed out")
        raise Exception("Outliers task timed out.")
