"""Request planning is separate from transport so traces never contain keys."""

from __future__ import annotations

import json
import os
import re
import string
import time
from collections.abc import Callable
from dataclasses import dataclass
from http.client import HTTPException
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Event, Thread
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

HERE = "https://discover.search.hereapi.com/v1/discover"
GOOGLE = "https://places.googleapis.com/v1/places:searchText"
FIELDS = (
    "id",
    "addressComponents",
    "displayName",
    "location",
    "types",
)
EXTRA_FIELDS = ("formattedAddress", "plusCode")
KEYS = {"here": "ADDRESS_SYS_HERE_MAPS_API_KEY", "google": "ADDRESS_SYS_PLACES_API_KEY"}
REFERER = "ADDRESS_SYS_GOOGLE_REFERER"
BIAS_LAT = "ADDRESS_SYS_BIAS_LAT"
BIAS_LNG = "ADDRESS_SYS_BIAS_LNG"
DEFAULT_BIAS = {"lat": 52.042071, "lon": -0.758202}
PARTIAL_AFTER_MS = 600
TIMEOUT_MS = 1000


def search_bias(bias: dict | None) -> dict:
    if not bias or bias.get("lat") is None or bias.get("lon") is None:
        return DEFAULT_BIAS.copy()
    lat, lon = float(bias["lat"]), float(bias["lon"])
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError("Invalid latitude or longitude")
    return {"lat": lat, "lon": lon}


def configured_bias(config: dict) -> dict:
    """Resolve the live search centre independently of the provider credentials."""
    # Library callers can supply API credentials separately from the environment.
    lat = os.environ.get(BIAS_LAT, config.get(BIAS_LAT))
    lon = os.environ.get(BIAS_LNG, config.get(BIAS_LNG))
    if lat in (None, "") and lon in (None, ""):
        return DEFAULT_BIAS.copy()
    if lat in (None, "") or lon in (None, ""):
        raise ValueError(f"Set {BIAS_LAT} and {BIAS_LNG} together")
    try:
        return search_bias({"lat": lat, "lon": lon})
    except (TypeError, ValueError, OverflowError):
        raise ValueError(
            f"Expected {BIAS_LAT} between -90 and 90 and {BIAS_LNG} between -180 and 180"
        ) from None


def compress(text: str) -> str:
    """gBooking::compress_value, used only to check for an existing MK query."""
    value = (
        text.upper()
        .replace("N/A", "")
        .translate(str.maketrans("", "", string.punctuation + "\n\r"))
    )
    for _ in range(2):
        for suffix in ("UK", "UNITED KINGDOM", "ENGLAND"):
            value = value.removesuffix(suffix)
    value = re.sub("^[A-Z][A-Z] ", "", value)
    return re.sub(r"\s+", "", value)


def variants(query: str | dict | None):
    if query is None:
        return
    if isinstance(query, str):
        yield query, False
        return
    if not isinstance(query, dict):
        raise TypeError("Expected text or a map of {key: {text: ...}}")
    extra = []
    for item in query.values():
        if not isinstance(item, dict) or not isinstance(item.get("text"), str):
            raise TypeError("Each batch entry needs a text string")
        text = item["text"]
        yield text, False
        candidate = re.sub(r"^(\d+)\s*,", r"\1", text)
        if "," not in candidate:
            candidate += ", MK"
            if query.get(compress(candidate)) is None:
                extra.append(candidate)
    for candidate in extra:
        yield candidate, True


@dataclass(frozen=True)
class SearchRequest:
    provider: str
    query: str
    augmented: bool
    url: str
    method: str
    params: dict
    headers: dict
    reference: str = "cmd_line"
    attempts: int = 3
    timeout: float = TIMEOUT_MS / 1000


def plan(
    query,
    bias=None,
    limit=2,
    providers=("here", "google"),
    *,
    google_region="uk",
    google_metadata=False,
) -> list[SearchRequest]:
    if not re.fullmatch(r"[a-zA-Z]{2}", google_region):
        raise ValueError("The Google region must be a two-letter code")
    bias = search_bias(bias)
    limit = 2 if limit is None or isinstance(query, dict) else limit
    at = f"{bias['lat']:.15g},{bias['lon']:.15g}"
    fields = FIELDS + EXTRA_FIELDS if google_metadata else FIELDS
    mask = ",".join("places." + field for field in sorted(fields))
    requests = []
    for text, augmented in variants(query):
        if "here" in providers:
            requests.append(
                SearchRequest(
                    "here",
                    text,
                    augmented,
                    HERE,
                    "GET",
                    {"at": at, "limit": limit, "q": text.upper()},
                    {},
                )
            )
        if "google" in providers and len(text) >= 2:
            center = {"latitude": bias["lat"], "longitude": bias["lon"]}
            payload = {
                "textQuery": text.upper(),
                "languageCode": "en-GB",
                "regionCode": google_region,
                "locationBias": {"circle": {"center": center, "radius": 5000}},
                "pageSize": limit,
            }
            requests.append(
                SearchRequest(
                    "google",
                    text,
                    augmented,
                    GOOGLE,
                    "POST",
                    payload,
                    {"X-Goog-FieldMask": mask},
                )
            )
    return requests


def settings(path: Path | None = None) -> dict:
    """Read only known settings. Environment wins. Never execute a file."""
    known = {*KEYS.values(), REFERER, BIAS_LAT, BIAS_LNG}
    data = {}
    if path and path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            name, sep, value = line.removeprefix("export ").partition("=")
            name, value = name.strip(), value.strip()
            if sep and name in known:
                if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
                    value = value[1:-1]
                data[name] = value
    for name in known:
        if name in os.environ:
            data[name] = os.environ[name]
    return data


class SearchError(Exception):
    """Safe to print. Never include raw responses, URLs or request headers."""


def _fetch(
    req: SearchRequest, credentials: dict, deadline: float, cancelled: Event
) -> dict:
    headers = {"Content-Type": "application/json", **req.headers}
    key = credentials[KEYS[req.provider]]
    url, body = req.url, None
    if req.provider == "here":
        url += "?" + urlencode(
            sorted({**req.params, "apiKey": key}.items()), quote_via=quote
        )
    else:
        headers["X-Goog-Api-Key"] = key
        if credentials.get(REFERER):
            value = credentials[REFERER]
            # Original gBooking stores only the suffix. Accept a complete URL too.
            headers["Referer"] = (
                value
                if value.startswith(("https://", "http://"))
                else "https://api.g-booking.com/" + value
            )
        body = json.dumps(req.params).encode("utf-8")
    error = "request timed out"
    for _ in range(req.attempts):
        remaining = deadline - time.monotonic()
        if remaining <= 0 or cancelled.is_set():
            break
        try:
            request = Request(url, data=body, headers=headers, method=req.method)
            with urlopen(request, timeout=min(req.timeout, remaining)) as response:
                if cancelled.is_set() or time.monotonic() >= deadline:
                    break
                payload = json.load(response)
            expected = "items" if req.provider == "here" else "places"
            if not isinstance(payload, dict) or not isinstance(
                payload.get(expected, []), list
            ):
                raise SearchError("unexpected provider response")
            if "error" in payload:
                raise SearchError("provider returned an error")
            return payload
        except HTTPError as exc:
            error = f"HTTP {exc.code}"
            exc.close()
            if 400 <= exc.code < 500 and exc.code not in (408, 429):
                break
        except TimeoutError:
            error = "request timed out"
        except (OSError, HTTPException):
            error = "network or TLS error"
        except (ValueError, UnicodeError):
            error = "invalid request settings or malformed response"
            break
    raise SearchError(error)


def execute(
    requests: list[SearchRequest],
    credentials: dict,
    has_matches: Callable[[int, dict], bool],
) -> tuple[dict, list[str]]:
    """Wait up to 600 ms for both providers, or 1 s for the first usable result."""
    if not requests:
        return {}, []
    start = time.monotonic()
    partial = start + PARTIAL_AFTER_MS / 1000
    deadline = start + TIMEOUT_MS / 1000
    jobs, finished = SimpleQueue(), SimpleQueue()
    cancelled = [Event() for _ in requests]
    # In a batch, a useful reply for one text must not cut another text short.
    cutoffs = {req.query: deadline for req in requests}
    for i, req in enumerate(requests):
        if not credentials.get(KEYS[req.provider]):
            raise SearchError(f"Missing {KEYS[req.provider]}")
        jobs.put(i)

    def worker():
        while True:
            try:
                i = jobs.get_nowait()
            except Empty:
                return
            if cancelled[i].is_set() or time.monotonic() >= deadline:
                continue
            try:
                value = _fetch(requests[i], credentials, deadline, cancelled[i])
            except Exception as exc:  # noqa: BLE001 - forward worker exceptions to the caller
                value = exc
            finished.put((i, time.monotonic(), value))

    # A ThreadPoolExecutor joins blocked DNS/socket calls even at CLI shutdown.
    # Daemon workers never mutate returned results. Expired work cannot retry.
    pending = set(range(len(requests)))
    outcomes = {}
    try:
        for _ in range(min(8, len(requests))):
            Thread(target=worker, daemon=True).start()
        while pending:
            end = min(cutoffs[requests[i].query] for i in pending)
            try:
                i, arrived, value = finished.get(timeout=max(0, end - time.monotonic()))
            except Empty:
                for i in tuple(pending):
                    if cutoffs[requests[i].query] <= end:
                        cancelled[i].set()
                        pending.remove(i)
                continue
            if i not in pending:
                continue
            pending.remove(i)
            query = requests[i].query
            if arrived > cutoffs[query]:
                continue
            outcomes[i] = value
            if pending and isinstance(value, dict) and has_matches(i, value):
                # If this is already past 600 ms, accept it and stop waiting now.
                cutoffs[query] = partial
    finally:
        for event in cancelled:
            event.set()

    responses, warnings = {}, []
    for i, req in enumerate(requests):
        value = outcomes.get(i)
        if value is None:
            if cutoffs[req.query] == partial:
                warnings.append(
                    f"{req.provider} request {i} still pending at partial return"
                )
                continue
            error = "request timed out"
        elif isinstance(value, SearchError):
            error = str(value)
        elif isinstance(value, Exception):
            raise value
        else:
            responses[i] = value
            continue
        warnings.append(f"{req.provider} request {i} failed ({error})")
    if not responses:
        raise SearchError(" / ".join(warnings))
    return responses, warnings
