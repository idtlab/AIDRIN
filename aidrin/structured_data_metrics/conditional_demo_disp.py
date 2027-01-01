import logging

import pandas as pd
from celery import Task, shared_task
from celery.exceptions import SoftTimeLimitExceeded

logger = logging.getLogger(__name__)


@shared_task(bind=True, ignore_result=False)
def conditional_demographic_disparity(self: Task, target, sensitive, accepted_value):
    """
    Calculate the demographic disparity metric for multiple target and sensitive groups.

    Parameters:
    target (list or array): The target feature.
    sensitive (list or array): The sensitive attribute.
    accepted_value: The value in the target feature representing an accepted outcome.

    Returns:
    dict: Each group's share of all accepted and all rejected outcomes, with
        a disparity flag, or an error message if the metric cannot run.
    """
    try:
        # Validate input data
        if target is None or sensitive is None or len(target) == 0 or len(sensitive) == 0:
            return {"Error": "Target and sensitive columns cannot be empty"}

        if len(target) != len(sensitive):
            return {"Error": "Target and sensitive columns must have the same length"}

        target_values = pd.Series(target, dtype=object).dropna().unique()
        matched_value = next((value for value in target_values if value == accepted_value), None)
        if matched_value is None and isinstance(accepted_value, str):
            # HTML forms submit text. Match an observed value rather than casting
            # with the first row's type (which may be missing or boolean).
            matches = [value for value in target_values if str(value) == accepted_value]
            if len(matches) == 1:
                matched_value = matches[0]
        if matched_value is None:
            return {"Error": f"Accepted value '{accepted_value}' not found in target column"}
        accepted_value = matched_value

        logger.info("Computing conditional demographic disparity: %d rows, accepted_value=%r", len(target), accepted_value)
        # Create a DataFrame from the input lists
        df = pd.DataFrame({"target": target, "sensitive": sensitive})
        # Convert target to binary (1 for accepted, 0 for rejected)
        df["target_binary"] = df["target"].eq(accepted_value).fillna(False).astype(int)
        # Calculate counts for each group and target combination
        group_counts = (
            df.groupby(["sensitive", "target_binary"]).size().unstack(fill_value=0)
        )

        # Ensure both columns exist (0 and 1)
        if 0 not in group_counts.columns:
            group_counts[0] = 0
        if 1 not in group_counts.columns:
            group_counts[1] = 0

        # Calculate the total numbers of rejected and accepted outcomes
        total_rejected = group_counts[0].sum()
        total_accepted = group_counts[1].sum()

        # Check if we have both accepted and rejected values
        if total_rejected == 0 and total_accepted == 0:
            return {"Error": "No valid target values found in the data"}
        if total_rejected == 0:
            return {"Error": "No rejected values found in the target column"}
        if total_accepted == 0:
            return {"Error": "No accepted values found in the target column"}

        # Initialize a list to store results
        results = {}

        # Calculate the proportions and disparities for each group
        for group in group_counts.index:
            proportion_rejected = (
                group_counts.loc[group, 0] / total_rejected if total_rejected > 0 else 0
            )
            proportion_accepted = (
                group_counts.loc[group, 1] / total_accepted if total_accepted > 0 else 0
            )

            # Determine demographic disparity
            disparity = proportion_rejected > proportion_accepted

            # Add results to the dictionary
            results[group] = {
                f"proportion_{accepted_value}": proportion_accepted,
                f"proportion_not_{accepted_value}": proportion_rejected,
                "disparity": str(disparity),
            }

        logger.info("Conditional demographic disparity computed for %d sensitive groups", len(results))
        return {"Disparities": results}
    except SoftTimeLimitExceeded:
        raise Exception("Conditional demographic disparity task timed out.")
