"""Exceptions raised by bulkfhir."""

from __future__ import annotations


class BulkFhirError(Exception):
    """Base class for every error this library raises."""


class KickoffError(BulkFhirError):
    """The server refused to start the export."""


class ExportFailed(BulkFhirError):
    """The server reported that the export itself failed.

    ``outcome`` holds the OperationOutcome body when the server sent one.
    """

    def __init__(self, message: str, outcome: dict | None = None) -> None:
        super().__init__(message)
        self.outcome = outcome


class ExportTimeout(BulkFhirError):
    """The export did not finish inside the caller's time budget.

    The job is not lost: its status URL is still valid, so the caller can
    persist the job and resume polling later.
    """

    def __init__(self, message: str, status_url: str) -> None:
        super().__init__(message)
        self.status_url = status_url


class DownloadError(BulkFhirError):
    """A single output file could not be downloaded after all retries."""

    def __init__(self, message: str, url: str) -> None:
        super().__init__(message)
        self.url = url


class AuthError(BulkFhirError):
    """The token endpoint refused to issue an access token."""
