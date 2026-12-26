#!/usr/bin/env python3
"""Search HERE and Google Places and return consolidated addresses as JSON."""

import argparse
import json
import sys
from pathlib import Path
from zipfile import ZipFile

from place_search import SearchError, replay, search
from place_search.providers import settings

ROOT = Path(__file__).resolve().parent
ARCHIVE = ROOT.is_file()
CONFIG = (ROOT.parent if ARCHIVE else ROOT) / ".env"


def example():
    path = "trace/place-search-example.json"
    if ARCHIVE:
        with ZipFile(ROOT) as bundle:
            return json.loads(bundle.read(path))
    return ROOT / path


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "query",
        nargs="*",
        help="Free text (default: '27 perran ' including the final space)",
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--demo",
        action="store_true",
        help="Run the built-in example without keys or network",
    )
    group.add_argument(
        "--replay", type=Path, metavar="FILE", help="Use a saved example offline"
    )
    group.add_argument(
        "--batch",
        type=Path,
        metavar="FILE",
        help="Read a JSON map of queries and add MK variants",
    )
    parser.add_argument(
        "--bias",
        type=float,
        nargs=2,
        metavar=("LAT", "LON"),
        help="Override ADDRESS_SYS_BIAS_LAT and ADDRESS_SYS_BIAS_LNG (default Milton Keynes)",
    )
    parser.add_argument(
        "--limit", type=int, help="Per provider for one query (default 2)"
    )
    parser.add_argument(
        "--google-region",
        metavar="CODE",
        help="Override the original uk region code, e.g. GB",
    )
    parser.add_argument(
        "--google-metadata",
        action="store_true",
        help="Also request the original Google formatted address and plus code",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show planned calls and fields without contacting either provider",
    )
    parser.add_argument(
        "--provider",
        choices=("auto", "both", "google", "here"),
        default="auto",
        help="Auto uses all configured providers",
    )
    parser.add_argument(
        "--explain",
        action="store_true",
        help="Include requests, normalized rows and merge decisions",
    )
    args = parser.parse_args(argv)
    if args.query and (args.demo or args.replay or args.batch):
        parser.error("Choose one of a query, --batch, --demo or --replay")
    if (args.demo or args.replay) and (
        args.bias
        or args.dry_run
        or args.google_metadata
        or args.limit is not None
        or args.provider != "auto"
        or args.google_region is not None
    ):
        parser.error("Replay uses the saved query, bias, limit and provider order")
    if args.batch and args.limit is not None:
        parser.error("The batch path uses a fixed limit of two per provider")
    try:
        if args.demo or args.replay:
            result = replay(
                example() if args.demo else args.replay,
                explain=args.explain,
            )
        else:
            query = " ".join(args.query) if args.query else "27 perran "
            if args.batch:
                query = json.loads(args.batch.read_text(encoding="utf-8"))
                if not isinstance(query, dict):
                    parser.error("Expected a JSON object for --batch")
            bias = dict(zip(("lat", "lon"), args.bias)) if args.bias else None
            result = search(
                query,
                bias=bias,
                limit=args.limit,
                provider=args.provider,
                google_metadata=args.google_metadata,
                dry_run=args.dry_run,
                google_region=args.google_region
                if args.google_region is not None
                else "uk",
                credentials=settings(CONFIG),
                explain=args.explain,
            )
        for warning in result["warnings"]:
            print(f"Warning: {warning}", file=sys.stderr)
        print(
            json.dumps(
                result if args.explain or args.dry_run else result["locations"],
                indent=2,
                ensure_ascii=False,
            )
        )
        return 0
    except (
        SearchError,
        OSError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
    ) as exc:
        print(f"Search failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
