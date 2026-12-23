"""Streaming NDJSON.

An export file can be several gigabytes. These helpers never hold more than one
line in memory, and they cope with a line that straddles two network chunks,
which is the bug people hit when they split on newline per chunk.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator
from typing import Any


def iter_lines(chunks: Iterable[bytes]) -> Iterator[bytes]:
    """Yield complete lines from an iterable of arbitrary byte chunks."""
    buffer = b""
    for chunk in chunks:
        buffer += chunk
        while True:
            index = buffer.find(b"\n")
            if index == -1:
                break
            line, buffer = buffer[:index], buffer[index + 1 :]
            line = line.rstrip(b"\r")
            if line:
                yield line
    tail = buffer.rstrip(b"\r\n")
    if tail:
        yield tail


def iter_resources(chunks: Iterable[bytes], *, strict: bool = True) -> Iterator[dict[str, Any]]:
    """Parse NDJSON chunks into resource dicts.

    With ``strict=False`` a malformed line is skipped instead of raising, which
    is occasionally needed for a server that emits a stray blank or truncated
    record at the end of a file.
    """
    for number, line in enumerate(iter_lines(chunks), start=1):
        try:
            yield json.loads(line)
        except json.JSONDecodeError:
            if strict:
                raise ValueError(f"line {number} is not valid JSON") from None
            continue
