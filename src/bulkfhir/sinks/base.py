"""The Sink protocol."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Protocol

from ..models import OutputFile


class Sink(Protocol):
    """Consumes the bytes of one output file and reports where they landed."""

    def write(self, file: OutputFile, chunks: Iterable[bytes]) -> str: ...
