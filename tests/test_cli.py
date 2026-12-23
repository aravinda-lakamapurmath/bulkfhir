import httpx
import pytest
from conftest import BASE

from bulkfhir import cli
from bulkfhir.client import BulkExportClient


@pytest.fixture
def patched_cli(monkeypatch, http):
    """Point the CLI at the in-process mock server and skip real sleeping."""
    monkeypatch.setattr(cli, "BulkExportClient",
                        lambda base, **kw: BulkExportClient(base, client=http))
    monkeypatch.setattr("bulkfhir.client.time.sleep", lambda _: None)
    return cli


def test_export_writes_files_and_cleans_up(patched_cli, server, tmp_path, capsys):
    code = patched_cli.main([
        "export", "--base", BASE, "--group", "g1",
        "--type", "Patient,Observation", "--out", str(tmp_path / "out"),
    ])
    assert code == 0
    assert server.deleted is True

    written = capsys.readouterr().out.strip().splitlines()
    assert len(written) == 3
    assert (tmp_path / "out").exists()


def test_keep_skips_the_delete(patched_cli, server, tmp_path):
    patched_cli.main([
        "export", "--base", BASE, "--group", "g1",
        "--out", str(tmp_path / "out"), "--keep",
    ])
    assert server.deleted is False


def test_state_file_enables_resume(patched_cli, server, tmp_path):
    state = tmp_path / "job.json"
    patched_cli.main([
        "export", "--base", BASE, "--group", "g1",
        "--out", str(tmp_path / "out"), "--state", str(state),
    ])
    assert server.kickoffs == 1
    assert not state.exists()  # cleared on success


def test_static_token_is_sent(patched_cli, tmp_path, http, server):
    seen = {}
    original = server.handler

    def spy(request):
        if "$export" in str(request.url):
            seen["auth"] = request.headers.get("authorization")
        return original(request)

    http._transport = httpx.MockTransport(spy)
    patched_cli.main([
        "export", "--base", BASE, "--patient",
        "--out", str(tmp_path / "out"), "--token", "abc123",
    ])
    assert seen["auth"] == "Bearer abc123"


def test_group_and_patient_are_mutually_exclusive():
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args(
            ["export", "--base", "b", "--out", "o", "--group", "g", "--patient"]
        )
