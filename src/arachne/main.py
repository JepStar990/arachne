"""The arachne CLI — offload spiderforge raw pages to a durable landing zone.

Subcommands follow the spiderforge idiom: argparse subparsers, each wired to
a ``cmd_*`` function. Phase 1 ships the skeleton; the command bodies land in
Phase 2 (outbox/uploader) and Phase 3 (recovery tooling).
"""

from __future__ import annotations

import argparse
import sys

from arachne import __version__


def _fail(message: str) -> None:
    print(f"error: {message}", file=sys.stderr)
    raise SystemExit(1)


def cmd_version(_: argparse.Namespace) -> None:
    print(__version__)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="arachne", description="Durable raw data landing zone for spiderforge"
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.metavar = "command"

    p_version = sub.add_parser("version", help="print the arachne version")
    p_version.set_defaults(func=cmd_version)

    # Phase 2 fills these in:
    for name, help_text in [
        ("upload", "run the outbox uploader loop"),
        ("backfill", "enqueue historical raw_pages into the outbox"),
        ("reconcile", "full anti-join and blob-vs-outbox reconciliation"),
        ("stats", "outbox backlog, throughput and failure statistics"),
        ("check-auth", "acquire an Azure token and ping storage"),
        ("migrate", "apply arachne migrations to the spiderforge database"),
        ("backup-db", "pg_dump the control plane into the control container"),
        ("compact-manifests", "close active manifests into compacted block blobs"),
        ("prune", "delete locally retained raw_pages whose archive copy is COMMITTED"),
    ]:
        sub.add_parser(name, help=help_text)

    return parser


def cli() -> None:
    parser = build_parser()
    args = parser.parse_args()
    func = getattr(args, "func", None)
    if func is None:
        parser.print_help()
        raise SystemExit(1)
    func(args)


if __name__ == "__main__":
    cli()
