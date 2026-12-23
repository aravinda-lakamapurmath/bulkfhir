"""Value types for an export job and its manifest."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class OutputFile:
    """One NDJSON file listed in a manifest's output, error or deleted array."""

    type: str
    url: str
    count: int | None = None

    @classmethod
    def from_json(cls, raw: dict[str, Any]) -> OutputFile:
        return cls(type=raw.get("type", ""), url=raw["url"], count=raw.get("count"))

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {"type": self.type, "url": self.url}
        if self.count is not None:
            out["count"] = self.count
        return out


@dataclass(frozen=True)
class Manifest:
    """The JSON body a server returns once an export is complete.

    ``error`` holds OperationOutcome files. Servers use it to report resources
    they could not include. It is routinely ignored by clients, which is how
    silent data loss happens, so bulkfhir surfaces it rather than dropping it.
    """

    transaction_time: str
    request: str
    requires_access_token: bool
    output: tuple[OutputFile, ...] = ()
    error: tuple[OutputFile, ...] = ()
    deleted: tuple[OutputFile, ...] = ()
    raw: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_json(cls, raw: dict[str, Any]) -> Manifest:
        def files(key: str) -> tuple[OutputFile, ...]:
            return tuple(OutputFile.from_json(f) for f in raw.get(key) or ())

        return cls(
            transaction_time=raw.get("transactionTime", ""),
            request=raw.get("request", ""),
            requires_access_token=bool(raw.get("requiresAccessToken", True)),
            output=files("output"),
            error=files("error"),
            deleted=files("deleted"),
            raw=raw,
        )

    @property
    def all_files(self) -> tuple[OutputFile, ...]:
        return self.output + self.error + self.deleted

    def __bool__(self) -> bool:
        return bool(self.output)


@dataclass
class ExportJob:
    """A kicked-off export, enough to resume it in a later process."""

    status_url: str
    kickoff_url: str = ""
    manifest: Manifest | None = None
    downloaded: set[str] = field(default_factory=set)

    def to_json(self) -> dict[str, Any]:
        return {
            "status_url": self.status_url,
            "kickoff_url": self.kickoff_url,
            "manifest": self.manifest.raw if self.manifest else None,
            "downloaded": sorted(self.downloaded),
        }

    @classmethod
    def from_json(cls, raw: dict[str, Any]) -> ExportJob:
        manifest = Manifest.from_json(raw["manifest"]) if raw.get("manifest") else None
        return cls(
            status_url=raw["status_url"],
            kickoff_url=raw.get("kickoff_url", ""),
            manifest=manifest,
            downloaded=set(raw.get("downloaded") or ()),
        )

    def pending(self) -> tuple[OutputFile, ...]:
        """Files in the manifest that have not been downloaded yet."""
        if not self.manifest:
            return ()
        return tuple(f for f in self.manifest.all_files if f.url not in self.downloaded)
