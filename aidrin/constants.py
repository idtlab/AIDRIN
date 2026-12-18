"""Shared tuning constants."""

# Max distinct values for a column to be treated as a categorical sensitive
# attribute. Used by the readiness report's fairness section and by the
# representation rate metric.
FAIRNESS_SENSITIVE_MAX_UNIQUE = 30
