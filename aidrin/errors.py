"""Validation errors shared by metrics and their callers."""


class PublicValidationError(ValueError):
    """Use only fixed guidance safe to display without input or exception details."""

    def __init__(self, message: str):
        super().__init__(message)
        self.public_message = message
