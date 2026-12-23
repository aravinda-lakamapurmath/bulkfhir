"""Command line interface: ``bulkfhir export ...``."""

from __future__ import annotations

import argparse
import sys

from .auth import BackendServicesAuth, NoAuth, StaticTokenAuth, discover_token_endpoint
from .client import BulkExportClient
from .errors import BulkFhirError, ExportTimeout
from .sinks import LocalSink
from .state import JsonFileStore


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="bulkfhir", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    export = sub.add_parser("export", help="run or resume a bulk export")
    export.add_argument("--base", required=True, help="FHIR base URL")
    export.add_argument("--out", required=True, help="directory for NDJSON output")
    group = export.add_mutually_exclusive_group()
    group.add_argument("--group", help="export one Group by id")
    group.add_argument("--patient", action="store_true", help="export all patients")
    export.add_argument("--type", dest="types", help="comma separated _type filter")
    export.add_argument("--since", help="_since timestamp, e.g. 2026-01-01T00:00:00Z")
    export.add_argument("--type-filter", dest="type_filter", help="_typeFilter expression")
    export.add_argument("--state", help="job state file, enables resume")
    export.add_argument("--token", help="a bearer token obtained elsewhere")
    export.add_argument("--client-id", help="SMART Backend Services client id")
    export.add_argument("--private-key", help="path to the signing key (PEM)")
    export.add_argument("--token-url", help="token endpoint; discovered when omitted")
    export.add_argument("--scope", default="system/*.read")
    export.add_argument("--algorithm", default="RS384")
    export.add_argument("--kid", help="key id for the JWT header")
    export.add_argument("--max-wait", type=float, help="seconds to wait before giving up")
    export.add_argument("--keep", action="store_true", help="do not DELETE the export when done")
    return parser


def _auth_from(args: argparse.Namespace, client: BulkExportClient):
    if args.token:
        return StaticTokenAuth(args.token)
    if args.client_id and args.private_key:
        token_url = args.token_url or discover_token_endpoint(args.base, client._client)
        with open(args.private_key, "rb") as fh:
            key = fh.read()
        return BackendServicesAuth(
            token_url=token_url,
            client_id=args.client_id,
            private_key=key,
            scope=args.scope,
            algorithm=args.algorithm,
            kid=args.kid,
        )
    return NoAuth()


def _run_export(args: argparse.Namespace) -> int:
    with BulkExportClient(args.base) as client:
        client.auth = _auth_from(args, client)
        store = JsonFileStore(args.state) if args.state else None
        sink = LocalSink(args.out)

        job = store.load() if store else None
        if job is None:
            job = client.start_export(
                group_id=args.group,
                patient=args.patient,
                types=args.types.split(",") if args.types else None,
                since=args.since,
                type_filter=args.type_filter,
            )
            print(f"export started: {job.status_url}", file=sys.stderr)
            if store:
                store.save(job)

        if job.manifest is None:
            def progress(state: str | None, wait: float) -> None:
                print(f"  building{f' ({state})' if state else ''}, next poll in {wait:.0f}s",
                      file=sys.stderr)

            try:
                client.wait_for_manifest(job, max_wait=args.max_wait, on_progress=progress)
            except ExportTimeout as exc:
                print(f"still running. resume with --state against {exc.status_url}",
                      file=sys.stderr)
                return 2
            if store:
                store.save(job)

        manifest = job.manifest
        assert manifest is not None
        print(
            f"manifest ready: {len(manifest.output)} output, {len(manifest.error)} error, "
            f"{len(manifest.deleted)} deleted (transactionTime {manifest.transaction_time})",
            file=sys.stderr,
        )
        if manifest.error:
            print("  the server reported errors; OperationOutcome files are included",
                  file=sys.stderr)

        written = client.download(job, sink, store=store)
        for path in written:
            print(path)
        if not args.keep:
            client.delete(job)
        if store:
            store.clear()
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "export":
            return _run_export(args)
    except BulkFhirError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
