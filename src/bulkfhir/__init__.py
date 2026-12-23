"""bulkfhir: a resumable, streaming client for FHIR Bulk Data ($export)."""

from .auth import BackendServicesAuth, NoAuth, StaticTokenAuth, discover_token_endpoint
from .client import BulkExportClient
from .errors import (
    AuthError,
    BulkFhirError,
    DownloadError,
    ExportFailed,
    ExportTimeout,
    KickoffError,
)
from .models import ExportJob, Manifest, OutputFile
from .ndjson import iter_resources
from .retry import Backoff, parse_retry_after
from .sinks import LocalSink
from .state import JsonFileStore, NullStore

__version__ = "0.1.0"

__all__ = [
    "AuthError",
    "BackendServicesAuth",
    "Backoff",
    "BulkExportClient",
    "BulkFhirError",
    "DownloadError",
    "ExportFailed",
    "ExportJob",
    "ExportTimeout",
    "JsonFileStore",
    "KickoffError",
    "LocalSink",
    "Manifest",
    "NoAuth",
    "NullStore",
    "OutputFile",
    "StaticTokenAuth",
    "__version__",
    "discover_token_endpoint",
    "iter_resources",
    "parse_retry_after",
]
