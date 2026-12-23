"""Write output files to a local directory."""

from __future__ import annotations

import hashlib
import os
import re
from collections.abc import Iterable
from pathlib import Path

from ..models import OutputFile

_UNSAFE = re.compile(r"[^A-Za-z0-9._-]+")


def _safe_name(file: OutputFile) -> str:
    """A stable, filesystem-safe name derived from the file's type and URL.

    Output URLs are often opaque and repeat across types, so the URL digest
    keeps two files of the same resource type apart.
    """
    resource = _UNSAFE.sub("_", file.type or "resource")
    digest = hashlib.sha256(file.url.encode("utf-8")).hexdigest()[:12]
    return f"{resource}-{digest}.ndjson"


class LocalSink:
    """Stream each file to disk, writing to a temporary name first.

    A partially written file is never left under its final name, so a crash
    cannot leave behind a truncated file that later looks complete.
    """

    def __init__(self, directory: str | os.PathLike[str]) -> None:
        self.directory = Path(directory)

    def write(self, file: OutputFile, chunks: Iterable[bytes]) -> str:
        self.directory.mkdir(parents=True, exist_ok=True)
        final = self.directory / _safe_name(file)
        partial = final.with_suffix(".ndjson.partial")
        with partial.open("wb") as fh:
            for chunk in chunks:
                fh.write(chunk)
        os.replace(partial, final)
        return str(final)
