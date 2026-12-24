# bulkfhir

A resumable, streaming Python client for FHIR Bulk Data (`$export`).

[![PyPI](https://img.shields.io/pypi/v/bulkfhir)](https://pypi.org/project/bulkfhir/)
[![Python](https://img.shields.io/pypi/pyversions/bulkfhir)](https://pypi.org/project/bulkfhir/)
[![License](https://img.shields.io/pypi/l/bulkfhir)](LICENSE)
[![CI](https://github.com/aravinda-lakamapurmath/bulkfhir/actions/workflows/ci.yml/badge.svg)](https://github.com/aravinda-lakamapurmath/bulkfhir/actions/workflows/ci.yml)

```bash
pip install bulkfhir
```

Pulling a population-scale export out of an EHR is not a download. It is a
long-running conversation with a server that will make you wait, throttle you
if you ask too often, hand you files that are gigabytes long, and quietly tell
you about the records it could not give you in a place most clients never look.

`bulkfhir` handles that conversation.

```python
from bulkfhir import BulkExportClient, LocalSink, JsonFileStore, StaticTokenAuth

with BulkExportClient("https://fhir.example.com/r4", auth=StaticTokenAuth(token)) as client:
    job, files = client.export(
        LocalSink("./data"),
        store=JsonFileStore("./export-job.json"),   # resume if this dies
        group_id="my-cohort",
        types=["Patient", "Condition", "Observation"],
        since="2026-01-01T00:00:00Z",
    )

print(f"{len(files)} files, {len(job.manifest.error)} error files to review")
```

Kill that process halfway through and run it again. It picks up the same
export, skips the files it already has, and finishes.

## Why this exists

The `$export` flow is only four steps, and every one of them has a sharp edge:

```
1. Kick off     GET [base]/Group/[id]/$export
                Accept: application/fhir+json
                Prefer: respond-async
                -> 202 Accepted, Content-Location: <status URL>

2. Poll         GET <status URL>
                -> 202 while it builds (X-Progress, Retry-After)
                -> 429 if you poll too eagerly
                -> 200 with the manifest when it is done

3. Manifest     transactionTime, request, requiresAccessToken,
                output[], error[], deleted[]

4. Download     GET each output[].url  ->  NDJSON, one resource per line
                DELETE <status URL> when you are finished
```

Most client code written against this gets the happy path right and then falls
over in production.

## The parts that actually hurt

**`Retry-After` is not advisory.** It arrives on the 202 while the export
builds, and again on the 429 when you poll too often. A fixed `sleep(30)` loop
will get you throttled, and on some servers, blocked. `bulkfhir` parses both
forms of the header, the delta-seconds form and the HTTP-date form, and never
polls faster than the server asked.

**Exports outlive their access tokens.** A large export can take hours; a SMART
access token typically lasts five minutes. Any design that fetches a token once
at the start will die partway through the download. `bulkfhir` asks its auth
strategy for headers immediately before every request, so the token refreshes
underneath a running export without the caller noticing.

**The `error` array is not an error.** It holds `OperationOutcome` NDJSON files
describing resources the server could not include. It is routinely ignored,
which is how a pipeline silently loses records and nobody finds out for a
quarter. `bulkfhir` downloads those files alongside the rest and reports the
count, so the omission is visible.

**A line can straddle two chunks.** The obvious NDJSON reader splits each
network chunk on `\n`, which corrupts every record unlucky enough to span a
boundary. This library buffers across chunks and never holds more than one line
in memory, so a 4 GB file costs 4 GB of time and almost no memory.

**A crash should not mean starting again.** The server has already done the
expensive work, and the status URL stays valid. Job state is persisted after
every file lands, written to a temporary name and renamed into place so an
interrupted write cannot leave a truncated file looking complete.

**`_type` is not optional in practice.** Omit it and many servers export every
resource type they hold. That is the difference between a ten-minute export and
an overnight one.

## Install

```bash
pip install bulkfhir                 # core
pip install "bulkfhir[jwt]"          # SMART Backend Services auth
pip install "bulkfhir[s3]"           # write output straight to S3
```

## Authentication

Open server, or mTLS handled at the transport layer:

```python
from bulkfhir import BulkExportClient
client = BulkExportClient("https://fhir.example.com/r4")
```

A token you obtained elsewhere:

```python
from bulkfhir import StaticTokenAuth
client = BulkExportClient(base, auth=StaticTokenAuth("eyJ..."))
```

SMART Backend Services, the usual production path. The client authenticates
with a short-lived JWT signed by its private key rather than a shared secret,
and the token endpoint can be discovered from the server's SMART configuration:

```python
from bulkfhir import BackendServicesAuth, BulkExportClient, discover_token_endpoint
import httpx

http = httpx.Client()
auth = BackendServicesAuth(
    token_url=discover_token_endpoint("https://fhir.example.com/r4", http),
    client_id="your-registered-client-id",
    private_key=open("private.pem", "rb").read(),
    scope="system/*.read",
    algorithm="RS384",      # or ES384
    kid="your-key-id",
)
client = BulkExportClient("https://fhir.example.com/r4", auth=auth, client=http)
```

For mutual TLS, hand `BulkExportClient` an `httpx.Client` configured with your
client certificate; the library does not get in the way.

## Streaming without writing files

When the data is going somewhere else anyway, skip the disk:

```python
job = client.start_export(group_id="my-cohort", types=["Observation"])
client.wait_for_manifest(job)

for observation in client.stream_resources(job, types=["Observation"]):
    warehouse.write(observation)
```

`stream_resources` flattens every file in the manifest into one stream, which loses
track of which file a resource came from. When that matters — recording lineage, or
handling one resource type at a time — take the files one at a time instead:

```python
for f in job.manifest.output:
    for resource in client.iter_file(job, f):
        warehouse.write(resource, source_file=f.url)
```

## Taking control of the loop

`export()` is the convenience wrapper. The steps underneath are all public, so
a long export can be driven from a scheduler rather than a blocking process:

```python
job = client.start_export(group_id="my-cohort", types=["Patient"])
store.save(job)

try:
    client.wait_for_manifest(job, max_wait=600, on_progress=print)
except ExportTimeout as exc:
    # Not a failure. The export is still building; come back later.
    print(f"still running at {exc.status_url}")
else:
    client.download(job, LocalSink("./data"), store=store)
    client.delete(job)
```

## Command line

```bash
bulkfhir export \
  --base https://fhir.example.com/r4 \
  --group my-cohort \
  --type Patient,Condition,Observation \
  --since 2026-01-01T00:00:00Z \
  --out ./data \
  --state ./export-job.json
```

Run the same command again after an interruption and it resumes.

## Scope

In: the export half of the Bulk Data Access IG — kick-off at system, patient
and group level, status polling, the manifest, NDJSON download, cancellation,
and SMART Backend Services auth.

Out: bulk import, resource validation, FHIR data models, and transforming
resources into a warehouse schema. Those are different problems and they
deserve different libraries.

## Development

```bash
pip install -e ".[dev]"
pytest
ruff check src tests
```

The test suite runs against an in-process mock server, so it needs no network
and no FHIR sandbox.

## References

- [Bulk Data Access IG](https://hl7.org/fhir/uv/bulkdata/) — the export operation
- [SMART Backend Services](https://hl7.org/fhir/smart-app-launch/backend-services.html) — the auth flow

## Licence

MIT.
