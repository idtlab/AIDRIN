import base64
from io import BytesIO, StringIO
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np

# Function to add Laplace noise


def add_laplace_noise(data, epsilon):
    """Add zero-mean Laplace noise scaled by ``1 / epsilon`` to numeric data.

    Parameters
    ----------
    data : array-like, pandas.Series, or pandas.DataFrame
        Input values supporting vectorized addition with a noise array of
        length ``len(data)``.
    epsilon : float
        Privacy budget controlling the Laplace scale (``1 / epsilon``).

    Returns
    -------
    array-like, pandas.Series, or pandas.DataFrame
        Input data perturbed with Laplace(0, ``1 / epsilon``) noise.

    Raises
    ------
    Exception
        If ``epsilon`` is ``0`` (``"Epsilon cannot be 0"``).
    """
    try:
        scale = 1 / epsilon
        noise = np.random.laplace(0, scale, len(data))
        return data + noise
    except ZeroDivisionError:
        raise Exception("Epsilon cannot be 0")


def return_noisy_stats(
    add_noise_columns,
    epsilon,
    file_info,
    save_output=True,
    include_visualization=True,
    output_path=None,
):
    """Apply Laplace noise to selected columns and return summary statistics.

    Parameters
    ----------
    add_noise_columns : list of str
        Non-empty list of column names to perturb with Laplace noise.
    epsilon : float
        Positive privacy budget (``> 0``) used for noise scaling.
    file_info : str or pandas.DataFrame
        Serialized JSON dataset string or an already-loaded DataFrame.
    save_output : bool, default True
        Whether to save the non-null noisy DataFrame as a CSV file.
    include_visualization : bool, default True
        Whether to render and attach a base64-encoded PNG box-plot figure.
    output_path : str or pathlib.Path, optional
        Output CSV destination when ``save_output`` is ``True``. Defaults to
        ``noisy/noisy_data.csv``.

    Returns
    -------
    dict
        Before/after mean and variance entries per column, narrative
        ``"Description"`` and ``"Graph interpretation"`` fields, save status
        under ``"Noisy file saved"`` (and ``"Noisy file path"`` when saved),
        plus optional ``"DP Statistics Visualization"`` (base64 PNG).

    Raises
    ------
    Exception
        If ``epsilon <= 0``, ``add_noise_columns`` is empty, or the dataset has
        no remaining rows after ``dropna()``.
    """
    # Convert JSON back to DataFrame if needed, otherwise use DataFrame directly
    import pandas as pd

    if epsilon <= 0:
        raise Exception("Epsilon must be greater than 0")

    if not add_noise_columns:
        raise Exception("No columns selected for noise addition")

    if isinstance(file_info, str):
        df = pd.read_json(StringIO(file_info))
    else:
        df = file_info
    df_drop_na = df.dropna()
    df_drop_na = df_drop_na.reset_index(drop=True)
    if df_drop_na.empty:
        raise Exception("Dataset is empty")

    stat_dict = {}

    num_columns = len(add_noise_columns)

    # Set the maximum number of columns per row
    max_columns_per_row = 2
    num_rows = (num_columns + max_columns_per_row - 1) // max_columns_per_row
    num_cols = min(num_columns, max_columns_per_row)

    # Create subplots for the box plots
    fig = None
    if include_visualization:
        fig, axes = plt.subplots(num_rows, num_cols, figsize=(8, 8))

    try:
        for i, column in enumerate(add_noise_columns):
            if include_visualization:
                if num_rows == 1 and num_cols == 1:
                    current_ax = axes
                elif num_rows == 1:
                    current_ax = axes[i % num_cols]
                elif num_cols == 1:
                    current_ax = axes[i % num_rows, 0]
                else:
                    row, col = divmod(i, num_cols)
                    current_ax = axes[row, col]

            noisy_feature = add_laplace_noise(df_drop_na[column], epsilon)

            # Calculate summary statistics
            mean_norm = np.mean(df_drop_na[column])
            variance_norm = np.var(df_drop_na[column])
            mean_noisy = np.mean(noisy_feature)
            variance_noisy = np.var(noisy_feature)

            stat_dict[f"Mean of feature {column}(before noise)"] = mean_norm
            stat_dict[f"Variance of feature {column}(before noise)"] = variance_norm
            stat_dict[f"Mean of feature {column}(after noise)"] = mean_noisy
            stat_dict[f"Variance of feature {column}(after noise)"] = variance_noisy
            stat_dict['Description'] = (
                "The numerical features have been augmented with privacy-preserving "
                "measures through the addition of random Laplacian noise. This "
                "intentional introduction of noise ensures differential privacy "
                "guarantees. The accompanying box plots visually compare the "
                "distributions of the original and privacy-enhanced data"
            )
            stat_dict['Graph interpretation'] = (
                "The box plots show the distribution of original data (left) versus "
                "noise-added data (right) for each feature. The spread and position "
                "of the boxes indicate how much the noise affects the data "
                "distribution. Wider boxes suggest more variability introduced by "
                "the noise, while similar box positions indicate the noise preserves "
                "the central tendency of the data."
            )
            df_drop_na[f'noisy_{column}'] = noisy_feature

            if include_visualization:
                # Box plot for the normal feature
                current_ax.boxplot(
                    df_drop_na[column], positions=[0], widths=0.6, showfliers=False
                )
                current_ax.set_title(f"Normal vs Noisy representations: Feature {column}")
                current_ax.set_ylabel("Value")

                # Box plot for the noisy feature
                current_ax.boxplot(noisy_feature, positions=[1], widths=0.6, showfliers=False)
                current_ax.set_ylabel("Value")

        if include_visualization:
            # Adjust the spacing between subplots
            fig.tight_layout()

            # Save the chart as BytesIO
            img_buf = BytesIO()
            fig.savefig(img_buf, format="png")
            img_buf.seek(0)

            # Encode the combined image as base64
            combined_image_base64 = base64.b64encode(img_buf.getvalue()).decode("utf-8")
            img_buf.close()
            stat_dict["DP Statistics Visualization"] = combined_image_base64
    finally:
        if fig is not None:
            plt.close(fig)

    if save_output:
        try:
            target = Path(output_path) if output_path else Path("noisy") / "noisy_data.csv"
            target.parent.mkdir(parents=True, exist_ok=True)
            df_drop_na.to_csv(target, index=False)
            stat_dict["Noisy file saved"] = "Successful"
            stat_dict["Noisy file path"] = str(target.resolve())
        except Exception:
            stat_dict["Noisy file saved"] = "Error"
    else:
        stat_dict["Noisy file saved"] = "Skipped (readiness report preview only)"

    return stat_dict
