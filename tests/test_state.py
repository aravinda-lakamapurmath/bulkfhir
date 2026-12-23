import json

from bulkfhir.models import ExportJob, Manifest
from bulkfhir.state import JsonFileStore


def test_round_trip(tmp_path):
    store = JsonFileStore(tmp_path / "job.json")
    job = ExportJob(status_url="https://x/status", kickoff_url="https://x/$export")
    job.manifest = Manifest.from_json(
        {"transactionTime": "t", "request": "r", "output": [{"type": "Patient", "url": "u"}]}
    )
    job.downloaded.add("u")
    store.save(job)

    loaded = store.load()
    assert loaded is not None
    assert loaded.status_url == job.status_url
    assert loaded.downloaded == {"u"}
    assert loaded.manifest is not None
    assert loaded.manifest.output[0].type == "Patient"


def test_pending_excludes_downloaded():
    job = ExportJob(status_url="s")
    job.manifest = Manifest.from_json(
        {"output": [{"type": "Patient", "url": "a"}, {"type": "Observation", "url": "b"}]}
    )
    job.downloaded.add("a")
    assert [f.url for f in job.pending()] == ["b"]


def test_missing_file_loads_as_none(tmp_path):
    assert JsonFileStore(tmp_path / "nope.json").load() is None


def test_save_is_atomic(tmp_path):
    path = tmp_path / "job.json"
    store = JsonFileStore(path)
    store.save(ExportJob(status_url="one"))
    store.save(ExportJob(status_url="two"))
    assert json.loads(path.read_text())["status_url"] == "two"
    assert not list(tmp_path.glob("*.tmp"))


def test_clear(tmp_path):
    path = tmp_path / "job.json"
    store = JsonFileStore(path)
    store.save(ExportJob(status_url="one"))
    store.clear()
    assert not path.exists()
