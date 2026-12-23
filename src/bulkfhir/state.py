"""Persisting a job so an export survives a restart.

An export can take hours. If the process dies, the work the server has already
done is still there: the status URL stays valid. Saving the job after every
downloaded file turns a crash from "start again" into "carry on".
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Protocol

from .models import ExportJob


class StateStore(Protocol):
    """Somewhere a job can be written to and read back."""

    def save(self, job: ExportJob) -> None: ...

    def load(self) -> ExportJob | None: ...

    def clear(self) -> None: ...


class JsonFileStore:
    """Store the job as JSON, replaced atomically so a crash mid-write is safe."""

    def __init__(self, path: str | os.PathLike[str]) -> None:
        self.path = Path(path)

    def save(self, job: ExportJob) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle, tmp = tempfile.mkstemp(dir=self.path.parent, suffix=".tmp")
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as fh:
                json.dump(job.to_json(), fh, indent=2)
            os.replace(tmp, self.path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    def load(self) -> ExportJob | None:
        if not self.path.exists():
            return None
        with self.path.open(encoding="utf-8") as fh:
            return ExportJob.from_json(json.load(fh))

    def clear(self) -> None:
        self.path.unlink(missing_ok=True)


class NullStore:
    """Keeps nothing. The default, for callers that do not want resumability."""

    def save(self, job: ExportJob) -> None:
        return None

    def load(self) -> ExportJob | None:
        return None

    def clear(self) -> None:
        return None
