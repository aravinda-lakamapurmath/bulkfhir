"""Where downloaded NDJSON is written."""

from .base import Sink
from .local import LocalSink

__all__ = ["LocalSink", "S3Sink", "Sink"]


def __getattr__(name: str):  # pragma: no cover - lazy optional import
    if name == "S3Sink":
        from .s3 import S3Sink

        return S3Sink
    raise AttributeError(name)
