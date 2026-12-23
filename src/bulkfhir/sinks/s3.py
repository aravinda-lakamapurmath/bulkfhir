"""Write output files to S3. Requires the ``s3`` extra."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from ..models import OutputFile
from .local import _safe_name


class S3Sink:
    """Upload each file to ``s3://bucket/prefix/`` without buffering it in memory."""

    def __init__(self, bucket: str, prefix: str = "", client: Any | None = None) -> None:
        if client is None:  # pragma: no cover - needs boto3
            try:
                import boto3
            except ModuleNotFoundError:
                raise RuntimeError("S3Sink needs boto3: pip install 'bulkfhir[s3]'") from None
            client = boto3.client("s3")
        self.bucket = bucket
        self.prefix = prefix.strip("/")
        self.client = client

    def write(self, file: OutputFile, chunks: Iterable[bytes]) -> str:
        key = f"{self.prefix}/{_safe_name(file)}" if self.prefix else _safe_name(file)
        self.client.upload_fileobj(_ChunkReader(chunks), self.bucket, key)
        return f"s3://{self.bucket}/{key}"


class _ChunkReader:
    """Adapts an iterable of chunks to the minimal file object boto3 reads."""

    def __init__(self, chunks: Iterable[bytes]) -> None:
        self._chunks = iter(chunks)
        self._buffer = b""

    def read(self, size: int = -1) -> bytes:
        if size is None or size < 0:
            rest = self._buffer + b"".join(self._chunks)
            self._buffer = b""
            return rest
        while len(self._buffer) < size:
            try:
                self._buffer += next(self._chunks)
            except StopIteration:
                break
        out, self._buffer = self._buffer[:size], self._buffer[size:]
        return out
