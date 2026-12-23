# What the FHIR Bulk Data spec doesn't tell you

The `$export` operation is four HTTP requests. The specification is short, the
examples are clear, and a working client takes an afternoon. Then you point it
at a real EHR with a real cohort and discover that the afternoon bought you a
prototype, not a pipeline.

These are the things that break in production. None of them are secret — most
are implied somewhere in the Bulk Data Access IG — but none are obvious from
reading the happy path, and all of them cost me time.

## The flow, briefly

```
1. Kick off     GET [base]/Group/[id]/$export?_type=Patient,Observation
                Accept: application/fhir+json
                Prefer: respond-async
                -> 202 Accepted, Content-Location: <status URL>

2. Poll         GET <status URL>
                -> 202 while building (X-Progress, Retry-After)
                -> 200 with the manifest when done

3. Manifest     transactionTime, request, requiresAccessToken,
                output[], error[], deleted[]

4. Download     GET each output[].url  ->  NDJSON, one resource per line
                DELETE <status URL> when finished
```

Three kick-off levels exist: `[base]/$export` for the whole server,
`[base]/Patient/$export` for all patients, and `[base]/Group/[id]/$export` for
one group's members. Most real work happens at the group level.

## 1. `Retry-After` is an instruction, not a hint

It shows up twice, and both matter.

On the **202** while the export builds, it tells you when to poll next. On the
**429**, it tells you that you polled too often and when you may resume.

The naive loop — `while not done: sleep(30)` — ignores both. On a server that
takes two hours to assemble a cohort, that is 240 pointless requests, and the
polite ones among those servers will start returning 429 long before you
finish. The impolite ones will stop talking to you.

There is a second trap inside the header itself. `Retry-After` has two legal
forms: delta-seconds (`120`) and an HTTP-date
(`Wed, 21 Oct 2026 07:28:00 GMT`). Clients that only parse the integer form
silently fall back to their default interval against any server that uses
dates — which is to say they ignore the header exactly when it matters.

In Python, `email.utils.parsedate_to_datetime` handles the date form. Note that
it *raises* on malformed input rather than returning `None`; I shipped that bug
and my own test caught it.

## 2. Your access token will expire mid-export

A SMART access token commonly lives five minutes. A population export can take
hours, and the download that follows can take hours more.

Any design that fetches a token once at startup and stashes it in a header dict
will die partway through, usually after the expensive part has already
succeeded. The fix is structural, not a patch: ask your auth layer for headers
immediately before every request, and let it decide whether to refresh. Once
that is the shape of the code, token lifetime stops being something you think
about.

## 3. The `error` array is where your missing records went

The manifest has three arrays: `output`, `error` and `deleted`. Most client
code reads `output` and stops.

`error` holds `OperationOutcome` NDJSON files describing resources the server
could not include. It is not a transport failure — the export succeeded, with
omissions. If you ignore it, your warehouse is quietly short of records, every
downstream count is wrong, and nobody finds out until someone reconciles
against the source months later.

Download those files. Count them. Put the count where someone will see it.

## 4. A JSON line can straddle two network chunks

The obvious NDJSON reader:

```python
for chunk in response.iter_bytes():
    for line in chunk.split(b"\n"):
        yield json.loads(line)   # wrong
```

Chunk boundaries do not respect your line endings. Any record unlucky enough to
span two chunks is split into two fragments, neither of which is valid JSON.
This is intermittent, data-dependent, and looks like server corruption when you
first meet it.

Buffer across chunks, emit only complete lines, and keep the tail for the next
chunk. Done properly it costs nothing: a four-gigabyte file never puts more
than one line in memory.

## 5. Omitting `_type` can turn ten minutes into overnight

`_type` is optional in the specification. In practice, leaving it off asks the
server for every resource type it holds for every member of the cohort.

Name the resource types you actually want. If you need a narrower cut, `_since`
and `_typeFilter` exist. The export you do not ask for is the cheapest one.

## 6. A crash is not a reason to start again

This is the one that changes how the whole client is shaped.

When your process dies, the server's work is not lost. The status URL stays
valid. The manifest, once issued, keeps pointing at the same files. Everything
expensive has already happened on the other side of the connection.

So persist two things: the status URL, and the set of file URLs you have
already downloaded. Save after every file lands. Now a crash costs you one
partial file instead of a four-hour export, and "resume" is just "download the
files not in the set".

Write the file under a temporary name and rename it into place when complete,
or your resume logic will happily treat a truncated file as finished.

## 7. Clean up after yourself

`DELETE <status URL>` tells the server it can discard the export. Servers hold
these files at real cost, and some cap how many exports you may have
outstanding. Skipping the delete is how you end up unable to start the next one.

It is also the correct way to cancel an export you no longer want, rather than
abandoning it and hoping.

## 8. Smaller things worth knowing

- **`requiresAccessToken`** in the manifest tells you whether to send your
  bearer token when fetching the output files. Some servers hand out
  pre-signed URLs that will reject an `Authorization` header.
- **`deleted`** is populated when you pass `_since`: it lists resources
  deleted after that timestamp, as transaction bundles. If you are building an
  incremental pipeline and not processing it, your warehouse keeps records the
  source has removed.
- **`Prefer: respond-async,separate-export-status`** is an optional second
  value some servers support. Worth knowing it exists before you see it.
- **The kick-off may return an `OperationOutcome`** alongside the 202, carrying
  warnings. It is easy to discard a 202 body without looking.

## A checklist

Before a bulk export client goes near production:

- [ ] Parses `Retry-After` in both forms, on 202 and 429
- [ ] Refreshes the access token mid-export
- [ ] Downloads and reports `error[]`
- [ ] Buffers NDJSON across chunk boundaries
- [ ] Always sends `_type`
- [ ] Persists the status URL and downloaded files, and resumes
- [ ] Writes files atomically
- [ ] Sends `DELETE` when finished
- [ ] Honours `requiresAccessToken`
- [ ] Processes `deleted[]` when using `_since`

## The library

I put all of this into [bulkfhir](https://github.com/aravinda-lakamapurmath/bulkfhir),
a small Python client that does nothing but the export half of the spec:
kick-off, polling, manifest, streaming NDJSON download, resume, and SMART
Backend Services auth. MIT licensed.

```python
from bulkfhir import BulkExportClient, LocalSink, JsonFileStore

with BulkExportClient(base, auth=auth) as client:
    job, files = client.export(
        LocalSink("./data"),
        store=JsonFileStore("./job.json"),
        group_id="my-cohort",
        types=["Patient", "Condition", "Observation"],
    )
```

Kill it halfway and run it again. That was the whole point.

## References

- [Bulk Data Access IG](https://hl7.org/fhir/uv/bulkdata/)
- [SMART Backend Services](https://hl7.org/fhir/smart-app-launch/backend-services.html)
