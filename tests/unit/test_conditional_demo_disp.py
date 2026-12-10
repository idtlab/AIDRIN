from aidrin.structured_data_metrics.conditional_demo_disp import conditional_demographic_disparity


def test_invalid_accepted_value_is_a_validation_error():
    result = conditional_demographic_disparity([0, 1], ["a", "b"], 2)
    assert result["ErrorType"] == "Validation Error"
    assert "Accepted value '2' not found" in result["Error"]


def test_no_rejected_values_cannot_be_scored():
    result = conditional_demographic_disparity([1, 1], ["a", "b"], 1)
    assert result == {"Error": "No rejected values found in the target column"}
