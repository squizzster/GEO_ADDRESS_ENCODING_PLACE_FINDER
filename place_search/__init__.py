"""Standalone place search. Python 3.9+, standard library only."""

from __future__ import annotations

import json
from pathlib import Path

from .locations import normalize
from .matching import merge
from .providers import (
    KEYS,
    PARTIAL_AFTER_MS,
    TIMEOUT_MS,
    SearchError,
    configured_bias,
    execute,
    plan,
    search_bias,
    settings,
)

__all__ = ["SearchError", "replay", "search"]


def _finish(requests, responses, bias, explain, warnings):
    # Keep provider evidence separate from the public address fields.
    sources = {}
    normalized = normalize(requests, responses, bias, warnings, sources=sources)
    trace = [] if explain else None
    locations = merge(normalized, trace=trace, sources=sources)
    result = {"locations": locations, "warnings": warnings}
    if explain:
        result.update(
            bias=bias,
            requests=[
                {
                    "index": i,
                    "provider": r.provider,
                    "query": r.query,
                    "parameters": r.params,
                    "augmented": r.augmented,
                    "returned": i in responses or str(i) in responses,
                }
                for i, r in enumerate(requests)
            ],
            before_merge=normalized,
            decisions=trace,
        )
    return result


def search(
    query: str | dict,
    *,
    bias: dict | None = None,
    limit: int | None = 2,
    provider: str = "auto",
    google_region: str = "uk",
    google_metadata: bool = False,
    credentials: dict | None = None,
    explain: bool = False,
    dry_run: bool = False,
) -> dict:
    """Look up a single query or a batch of {key: {text: str}} entries."""
    if provider not in ("auto", "both", *KEYS):
        raise ValueError("Unknown provider")
    credentials = settings() if credentials is None else credentials
    if not isinstance(credentials, dict):
        raise TypeError("Expected a dictionary of provider settings")
    bias = configured_bias(credentials) if bias is None else search_bias(bias)
    providers = list(KEYS) if provider in ("auto", "both") else [provider]
    missing = [name for name in providers if not credentials.get(KEYS[name])]
    if (
        not dry_run
        and missing
        and (provider != "auto" or len(missing) == len(providers))
    ):
        raise SearchError(
            "Missing provider settings: " + ", ".join(KEYS[name] for name in missing)
        )
    active = [name for name in providers if name not in missing]
    if dry_run and (provider != "auto" or not active):
        active = providers
    requests = plan(
        query,
        bias,
        limit,
        active,
        google_region=google_region,
        google_metadata=google_metadata,
    )
    if dry_run:
        return {
            "dry_run": True,
            "partial_after_ms": PARTIAL_AFTER_MS,
            "timeout_ms": TIMEOUT_MS,
            "warnings": [f"{name} is not configured" for name in missing],
            "planned_calls": {
                name: sum(r.provider == name for r in requests) for name in KEYS
            },
            "requests": [
                {
                    "provider": r.provider,
                    "parameters": r.params,
                    "headers": r.headers,
                    "augmented": r.augmented,
                    "max_attempts": r.attempts,
                }
                for r in requests
            ],
        }
    if not requests and isinstance(query, str):
        raise SearchError(
            "Google requires two characters. Use HERE for shorter queries."
        )

    def has_matches(index, payload):
        # Empty and malformed replies must not shorten the other provider's wait.
        # The final pass emits warnings once and processes Google before HERE.
        return bool(normalize(requests, {index: payload}, bias, []))

    responses, warnings = execute(requests, credentials, has_matches)
    if missing:
        warnings.append("Only " + active[0] + " is configured")
    return _finish(requests, responses, bias, explain, warnings)


def replay(path: str | Path | dict, *, explain: bool = False) -> dict:
    """Replay input and raw provider bodies only. Never load keys or open a connection."""
    try:
        fixture = (
            path
            if isinstance(path, dict)
            else json.loads(Path(path).read_text(encoding="utf-8"))
        )
    except RecursionError:
        raise ValueError("Replay JSON is nested too deeply") from None
    if not isinstance(fixture, dict) or not isinstance(fixture.get("input"), dict):
        raise TypeError("Replay requires an input object")
    args = fixture["input"]
    if not isinstance(args.get("query"), (str, dict)):
        raise TypeError("Replay requires input.query as text or a batch object")
    bias = search_bias(args.get("search_bias"))
    requests = plan(
        args["query"],
        bias,
        args.get("result_limit"),
        google_region=args.get("google_region", "uk"),
    )
    raw = fixture.get("responses_by_request_index")
    if not isinstance(raw, dict):
        raise TypeError("Replay requires a responses_by_request_index object")
    responses = {}
    for key, payload in raw.items():
        # Accept JSON string keys and in-memory integer keys, without aliases
        # like 0 and "00" that would process the same request twice.
        if not str(key).isascii() or not str(key).isdecimal():
            raise ValueError("Responses must be keyed by zero-based request index")
        index = int(key)
        if index >= len(requests) or str(index) != str(key) or index in responses:
            raise ValueError("Invalid or duplicate response index")
        responses[index] = payload
    return _finish(requests, responses, bias, explain, [])
