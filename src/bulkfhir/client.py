"""The export client: kick off, poll, download, clean up."""

from __future__ import annotations

import time
from collections.abc import Callable, Iterable, Iterator
from typing import Any

import httpx

from .auth import Auth, NoAuth
from .errors import DownloadError, ExportFailed, ExportTimeout, KickoffError
from .models import ExportJob, Manifest, OutputFile
from .ndjson import iter_resources
from .retry import Backoff, parse_retry_after
from .sinks.base import Sink
from .state import NullStore, StateStore

FHIR_JSON = "application/fhir+json"
ProgressHook = Callable[[str | None, float], None]


class BulkExportClient:
    """A client for the FHIR Bulk Data ``$export`` operation.

    The three kick-off levels in the specification map to ``start_export``:
    system (no arguments), all patients (``patient=True``) and one group
    (``group_id=...``).
    """

    def __init__(
        self,
        base_url: str,
        *,
        auth: Auth | None = None,
        client: httpx.Client | None = None,
        backoff: Backoff | None = None,
        max_attempts: int = 6,
        timeout: float = 60.0,
        separate_export_status: bool = False,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.auth = auth or NoAuth()
        self.backoff = backoff or Backoff()
        self.max_attempts = max_attempts
        self.separate_export_status = separate_export_status
        self._client = client or httpx.Client(timeout=timeout, follow_redirects=True)
        self._owns_client = client is None

    def __enter__(self) -> BulkExportClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    # -- kick off ---------------------------------------------------------

    def _kickoff_url(self, group_id: str | None, patient: bool) -> str:
        if group_id and patient:
            raise ValueError("choose either group_id or patient, not both")
        if group_id:
            return f"{self.base_url}/Group/{group_id}/$export"
        if patient:
            return f"{self.base_url}/Patient/$export"
        return f"{self.base_url}/$export"

    def start_export(
        self,
        *,
        group_id: str | None = None,
        patient: bool = False,
        types: Iterable[str] | None = None,
        since: str | None = None,
        type_filter: str | None = None,
        extra_params: dict[str, str] | None = None,
    ) -> ExportJob:
        """Kick off an export and return the job holding its status URL.

        ``types`` becomes ``_type`` and ``since`` becomes ``_since``. Naming
        ``types`` is strongly advised: without it many servers export every
        resource type they hold, which can mean hours of needless work.
        """
        url = self._kickoff_url(group_id, patient)
        params: dict[str, str] = {}
        if types:
            params["_type"] = ",".join(types)
        if since:
            params["_since"] = since
        if type_filter:
            params["_typeFilter"] = type_filter
        if extra_params:
            params.update(extra_params)

        prefer = "respond-async"
        if self.separate_export_status:
            prefer += ",separate-export-status"
        headers = {"Accept": FHIR_JSON, "Prefer": prefer, **self.auth.headers(self._client)}

        response = self._client.get(url, params=params, headers=headers)
        if response.status_code != 202:
            raise KickoffError(
                f"expected 202 from {url}, got {response.status_code}: {response.text[:400]}"
            )
        status_url = response.headers.get("content-location")
        if not status_url:
            raise KickoffError("kick-off returned 202 without a Content-Location header")
        return ExportJob(status_url=status_url, kickoff_url=str(response.request.url))

    # -- poll -------------------------------------------------------------

    def poll_once(self, job: ExportJob) -> tuple[Manifest | None, str | None, float | None]:
        """One status request.

        Returns ``(manifest, progress, retry_after)``. The manifest is None
        while the export is still building.
        """
        headers = {"Accept": "application/json", **self.auth.headers(self._client)}
        response = self._client.get(job.status_url, headers=headers)
        retry_after = parse_retry_after(response.headers.get("retry-after"))

        if response.status_code == 200:
            manifest = Manifest.from_json(response.json())
            job.manifest = manifest
            return manifest, None, None
        if response.status_code == 202:
            return None, response.headers.get("x-progress"), retry_after
        if response.status_code == 429:
            return None, None, retry_after if retry_after is not None else 60.0
        outcome = None
        if FHIR_JSON in response.headers.get("content-type", ""):
            try:
                outcome = response.json()
            except ValueError:
                outcome = None
        raise ExportFailed(
            f"status request failed with {response.status_code}: {response.text[:400]}",
            outcome=outcome,
        )

    def wait_for_manifest(
        self,
        job: ExportJob,
        *,
        max_wait: float | None = None,
        default_interval: float = 30.0,
        on_progress: ProgressHook | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> Manifest:
        """Poll until the export completes, honouring Retry-After throughout.

        Raises ExportTimeout once ``max_wait`` is exceeded. The job's status URL
        stays valid, so a timeout is a reason to persist and resume, not to
        start the export again.
        """
        started = time.monotonic()
        attempt = 0
        while True:
            manifest, progress, retry_after = self.poll_once(job)
            if manifest is not None:
                return manifest
            wait = retry_after if retry_after is not None else default_interval
            if on_progress:
                on_progress(progress, wait)
            if max_wait is not None and time.monotonic() - started + wait > max_wait:
                raise ExportTimeout(
                    f"export not complete after {max_wait:.0f}s", status_url=job.status_url
                )
            sleep(wait)
            attempt += 1

    # -- download ---------------------------------------------------------

    def _stream_file(self, file: OutputFile, requires_token: bool) -> Iterator[bytes]:
        headers = {"Accept": "application/fhir+ndjson"}
        if requires_token:
            headers.update(self.auth.headers(self._client))
        last_error: Exception | None = None
        for attempt in range(self.max_attempts):
            try:
                with self._client.stream("GET", file.url, headers=headers) as response:
                    if response.status_code == 429 or response.status_code >= 500:
                        wait = self.backoff.wait_for(
                            attempt, response.headers.get("retry-after")
                        )
                        response.close()
                        time.sleep(wait)
                        continue
                    if response.status_code >= 400:
                        raise DownloadError(
                            f"{response.status_code} downloading {file.url}", url=file.url
                        )
                    yield from response.iter_bytes()
                    return
            except httpx.HTTPError as exc:
                last_error = exc
                time.sleep(self.backoff.delay(attempt))
        raise DownloadError(
            f"gave up on {file.url} after {self.max_attempts} attempts: {last_error}",
            url=file.url,
        )

    def download(
        self,
        job: ExportJob,
        sink: Sink,
        *,
        store: StateStore | None = None,
        include_errors: bool = True,
    ) -> list[str]:
        """Download every file not already fetched, saving progress as it goes.

        Each file is recorded in the job the moment it lands, so re-running
        after a crash fetches only what is missing.
        """
        if job.manifest is None:
            raise ValueError("job has no manifest; call wait_for_manifest first")
        store = store or NullStore()
        requires_token = job.manifest.requires_access_token
        written: list[str] = []
        for file in job.pending():
            if not include_errors and file in job.manifest.error:
                continue
            location = sink.write(file, self._stream_file(file, requires_token))
            job.downloaded.add(file.url)
            store.save(job)
            written.append(location)
        return written

    def iter_file(self, job: ExportJob, file: OutputFile) -> Iterator[dict[str, Any]]:
        """Yield the resources of one named file from the job's manifest.

        ``stream_resources`` flattens every file into a single stream, which
        loses track of which file a resource came from. Callers that record
        lineage, or that want to handle one resource type at a time, need the
        files kept apart -- so they get them one at a time here.
        """
        if job.manifest is None:
            raise ValueError("job has no manifest; call wait_for_manifest first")
        return iter_resources(self._stream_file(file, job.manifest.requires_access_token))

    def stream_resources(
        self, job: ExportJob, *, types: Iterable[str] | None = None
    ) -> Iterator[dict[str, Any]]:
        """Yield resources straight from the server without writing files."""
        if job.manifest is None:
            raise ValueError("job has no manifest; call wait_for_manifest first")
        wanted = set(types) if types else None
        requires_token = job.manifest.requires_access_token
        for file in job.manifest.output:
            if wanted and file.type not in wanted:
                continue
            yield from iter_resources(self._stream_file(file, requires_token))

    # -- clean up ---------------------------------------------------------

    def delete(self, job: ExportJob) -> bool:
        """Ask the server to discard the export. Good manners, and frees storage."""
        headers = {"Accept": FHIR_JSON, **self.auth.headers(self._client)}
        response = self._client.delete(job.status_url, headers=headers)
        return response.status_code in (200, 202)

    # -- convenience ------------------------------------------------------

    def export(
        self,
        sink: Sink,
        *,
        store: StateStore | None = None,
        on_progress: ProgressHook | None = None,
        **kwargs: Any,
    ) -> tuple[ExportJob, list[str]]:
        """Kick off, wait, download. Resumes from ``store`` when one is given."""
        store = store or NullStore()
        job = store.load()
        if job is None:
            job = self.start_export(**kwargs)
            store.save(job)
        if job.manifest is None:
            self.wait_for_manifest(job, on_progress=on_progress)
            store.save(job)
        return job, self.download(job, sink, store=store)
