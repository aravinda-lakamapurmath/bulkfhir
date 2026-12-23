"""A mock Bulk Data server, good enough to exercise the whole flow."""

from __future__ import annotations

import json

import httpx
import pytest

BASE = "https://fhir.example.com/r4"
STATUS = "https://fhir.example.com/r4/bulkstatus/abc"
PATIENT_URL = "https://files.example.com/Patient.ndjson"
OBS_URL = "https://files.example.com/Observation.ndjson"
ERROR_URL = "https://files.example.com/error.ndjson"

PATIENTS = [{"resourceType": "Patient", "id": f"p{i}"} for i in range(3)]
OBSERVATIONS = [{"resourceType": "Observation", "id": f"o{i}"} for i in range(2)]

MANIFEST = {
    "transactionTime": "2026-12-01T00:00:00Z",
    "request": f"{BASE}/Group/g1/$export",
    "requiresAccessToken": True,
    "output": [
        {"type": "Patient", "url": PATIENT_URL, "count": 3},
        {"type": "Observation", "url": OBS_URL, "count": 2},
    ],
    "error": [{"type": "OperationOutcome", "url": ERROR_URL}],
    "deleted": [],
}


def ndjson(resources) -> bytes:
    return ("\n".join(json.dumps(r) for r in resources) + "\n").encode()


class MockServer:
    """Serves the kick-off, a configurable number of 202s, then the manifest."""

    def __init__(self, polls_before_ready: int = 2) -> None:
        self.polls_before_ready = polls_before_ready
        self.polls = 0
        self.kickoffs = 0
        self.deleted = False
        self.file_failures: dict[str, int] = {}
        self.token_requests = 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)

        if url.endswith("/token"):
            self.token_requests += 1
            return httpx.Response(
                200,
                json={
                    "access_token": f"token-{self.token_requests}",
                    "token_type": "bearer",
                    "expires_in": 300,
                },
            )

        if "$export" in url:
            self.kickoffs += 1
            return httpx.Response(202, headers={"Content-Location": STATUS})

        if url == STATUS:
            if request.method == "DELETE":
                self.deleted = True
                return httpx.Response(202)
            self.polls += 1
            if self.polls <= self.polls_before_ready:
                return httpx.Response(
                    202, headers={"X-Progress": "in progress", "Retry-After": "1"}
                )
            return httpx.Response(200, json=MANIFEST)

        if url in (PATIENT_URL, OBS_URL, ERROR_URL):
            remaining = self.file_failures.get(url, 0)
            if remaining:
                self.file_failures[url] = remaining - 1
                return httpx.Response(503, headers={"Retry-After": "0"})
            body = {
                PATIENT_URL: ndjson(PATIENTS),
                OBS_URL: ndjson(OBSERVATIONS),
                ERROR_URL: ndjson([{"resourceType": "OperationOutcome"}]),
            }[url]
            return httpx.Response(200, content=body)

        return httpx.Response(404, text=f"unexpected {url}")


@pytest.fixture
def server() -> MockServer:
    return MockServer()


@pytest.fixture
def http(server: MockServer) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(server.handler))
