import httpx
import pytest
from conftest import BASE, OBS_URL, PATIENT_URL, STATUS

from bulkfhir.client import BulkExportClient
from bulkfhir.errors import ExportFailed, ExportTimeout, KickoffError
from bulkfhir.sinks import LocalSink
from bulkfhir.state import JsonFileStore


@pytest.fixture
def client(http):
    return BulkExportClient(BASE, client=http)


def test_kickoff_sends_async_prefer_and_type(client, server, http):
    seen = {}
    original = server.handler

    def spy(request):
        if "$export" in str(request.url):
            seen["headers"] = dict(request.headers)
            seen["url"] = str(request.url)
        return original(request)

    http._transport = httpx.MockTransport(spy)
    job = client.start_export(group_id="g1", types=["Patient", "Observation"])

    assert job.status_url == STATUS
    assert seen["headers"]["prefer"] == "respond-async"
    assert seen["headers"]["accept"] == "application/fhir+json"
    assert "_type=Patient%2CObservation" in seen["url"]
    assert "/Group/g1/%24export" in seen["url"] or "/Group/g1/$export" in seen["url"]


def test_separate_export_status_prefer(http, server):
    seen = {}
    original = server.handler

    def spy(request):
        if "$export" in str(request.url):
            seen["prefer"] = request.headers.get("prefer")
        return original(request)

    http._transport = httpx.MockTransport(spy)
    client = BulkExportClient(BASE, client=http, separate_export_status=True)
    client.start_export(patient=True)
    assert seen["prefer"] == "respond-async,separate-export-status"


def test_kickoff_without_content_location_raises(http):
    client = BulkExportClient(
        BASE, client=httpx.Client(transport=httpx.MockTransport(
            lambda r: httpx.Response(202)))
    )
    with pytest.raises(KickoffError, match="Content-Location"):
        client.start_export()


def test_kickoff_rejects_group_and_patient(client):
    with pytest.raises(ValueError):
        client.start_export(group_id="g1", patient=True)


def test_wait_honours_retry_after(client, server):
    waits: list[float] = []
    job = client.start_export(group_id="g1")
    manifest = client.wait_for_manifest(job, sleep=waits.append)

    assert server.polls == server.polls_before_ready + 1
    assert waits == [1.0, 1.0]  # the Retry-After the mock sent, not the default
    assert len(manifest.output) == 2
    assert manifest.transaction_time == "2026-12-01T00:00:00Z"


def test_progress_hook_receives_x_progress(client):
    seen: list[tuple[str | None, float]] = []
    job = client.start_export(group_id="g1")
    client.wait_for_manifest(job, on_progress=lambda s, w: seen.append((s, w)),
                             sleep=lambda _: None)
    assert seen and seen[0][0] == "in progress"


def test_timeout_keeps_status_url(client):
    job = client.start_export(group_id="g1")
    with pytest.raises(ExportTimeout) as exc:
        client.wait_for_manifest(job, max_wait=0.5, sleep=lambda _: None)
    assert exc.value.status_url == STATUS


def test_status_error_surfaces_operation_outcome(http):
    outcome = {"resourceType": "OperationOutcome", "issue": [{"severity": "error"}]}

    def handler(request):
        if "$export" in str(request.url):
            return httpx.Response(202, headers={"Content-Location": STATUS})
        return httpx.Response(
            500, json=outcome, headers={"Content-Type": "application/fhir+json"}
        )

    client = BulkExportClient(BASE, client=httpx.Client(
        transport=httpx.MockTransport(handler)))
    job = client.start_export()
    with pytest.raises(ExportFailed) as exc:
        client.poll_once(job)
    assert exc.value.outcome == outcome


def test_download_writes_every_file_including_errors(client, tmp_path):
    job = client.start_export(group_id="g1")
    client.wait_for_manifest(job, sleep=lambda _: None)
    written = client.download(job, LocalSink(tmp_path))

    assert len(written) == 3  # two output files plus the OperationOutcome
    assert not list(tmp_path.glob("*.partial"))
    patient_file = next(p for p in tmp_path.iterdir() if p.name.startswith("Patient"))
    assert len(patient_file.read_text().strip().splitlines()) == 3


def test_download_can_skip_error_files(client, tmp_path):
    job = client.start_export(group_id="g1")
    client.wait_for_manifest(job, sleep=lambda _: None)
    written = client.download(job, LocalSink(tmp_path), include_errors=False)
    assert len(written) == 2


def test_download_resumes_and_refetches_nothing(client, tmp_path):
    state = JsonFileStore(tmp_path / "job.json")
    job = client.start_export(group_id="g1")
    client.wait_for_manifest(job, sleep=lambda _: None)

    job.downloaded.add(PATIENT_URL)  # pretend a previous run got this one
    state.save(job)

    resumed = state.load()
    assert resumed is not None
    assert [f.url for f in resumed.pending()] == [OBS_URL, resumed.manifest.error[0].url]

    written = client.download(resumed, LocalSink(tmp_path), store=state)
    assert len(written) == 2
    assert not any(p.name.startswith("Patient") for p in tmp_path.iterdir())


def test_download_retries_a_failing_file(client, server, tmp_path, monkeypatch):
    monkeypatch.setattr("bulkfhir.client.time.sleep", lambda _: None)
    server.file_failures[PATIENT_URL] = 2
    job = client.start_export(group_id="g1")
    client.wait_for_manifest(job, sleep=lambda _: None)

    written = client.download(job, LocalSink(tmp_path))
    assert len(written) == 3


def test_stream_resources_without_writing_files(client):
    job = client.start_export(group_id="g1")
    client.wait_for_manifest(job, sleep=lambda _: None)
    patients = list(client.stream_resources(job, types=["Patient"]))
    assert [p["id"] for p in patients] == ["p0", "p1", "p2"]


def test_download_before_manifest_is_a_programming_error(client, tmp_path):
    job = client.start_export(group_id="g1")
    with pytest.raises(ValueError):
        client.download(job, LocalSink(tmp_path))


def test_delete_cleans_up(client, server):
    job = client.start_export(group_id="g1")
    assert client.delete(job) is True
    assert server.deleted is True


def test_export_convenience_resumes_instead_of_restarting(client, server, tmp_path):
    state = JsonFileStore(tmp_path / "job.json")
    job, written = client.export(
        LocalSink(tmp_path / "out"), store=state, group_id="g1"
    )
    assert len(written) == 3
    assert server.kickoffs == 1

    state.save(job)
    _, again = client.export(LocalSink(tmp_path / "out2"), store=state, group_id="g1")
    assert again == []            # everything already downloaded
    assert server.kickoffs == 1   # and the export was not started a second time


def test_iter_file_keeps_files_apart(client, server):
    """iter_file yields one manifest file at a time, so lineage survives."""
    job = client.start_export()
    client.wait_for_manifest(job)
    assert job.manifest is not None
    per_file = {f.type: list(client.iter_file(job, f)) for f in job.manifest.output}
    assert sorted(per_file) == ["Observation", "Patient"]
    assert len(per_file["Patient"]) == 3
    assert len(per_file["Observation"]) == 2
    assert all(r["resourceType"] == "Patient" for r in per_file["Patient"])
