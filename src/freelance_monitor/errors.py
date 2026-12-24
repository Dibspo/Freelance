"""Errors shared by source collection components."""


class SourceUnavailableError(RuntimeError):
    """Raised when a source has no currently permitted collection interface."""
