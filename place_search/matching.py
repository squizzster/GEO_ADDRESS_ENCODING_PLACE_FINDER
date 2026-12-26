"""Ordered duplicate matching and postcode enrichment."""

from __future__ import annotations

import math
import re
from copy import deepcopy

from .locations import (
    delivery_is_possible,
    distance_m,
    expand,
    postcode_components,
    render_addresses,
    street_number,
    unrounded_distance_m,
)

POSTCODE_MIN_SIMILARITY = 0.90
PICKUP_MAX_METRES = 50


def clean(text: str) -> str:
    # Delete punctuation instead of inserting boundaries. Keep repeated spaces.
    return re.sub(r"[^a-zA-Z0-9 ]", "", text).strip().upper()


def grams(text: str, width: int) -> set[str]:
    # Treat a lone "0" as a placeholder. A short input is one token.
    if text == "0":
        text = ""
    if len(text) < width:
        return {text}
    return {text[i : i + width] for i in range(len(text) - width + 1)}


def metrics(a: str, b: str, width: int) -> dict[str, float]:
    left, right = grams(a, width), grams(b, width)
    x, y, i = len(left), len(right), len(left & right)
    return {
        "Cosine": i / (math.sqrt(x) * math.sqrt(y)),
        "Dice": 2 * i / (x + y),
        "Jaccard": i / (x + y - i),
        "Overlap": i / min(x, y),
    }


def primary(two: dict) -> float:
    return (two["Cosine"] + two["Dice"] + two["Jaccard"]) / 3


def secondary(two: dict, eight: dict) -> float:
    # Intentional double weight. The score can be as high as 1.25.
    mean = sum((two[k] + eight[k]) / 2 for k in ("Cosine", "Dice", "Jaccard"))
    return (mean + (two["Overlap"] + eight["Overlap"])) / 4


def compare(existing: dict, candidate: dict) -> dict:
    """Explain this pair. Fields whose computation was skipped stay null."""
    d = distance_m(existing, candidate)
    left, right = existing["_address"], candidate["_address"]
    a, b = clean(left), clean(right)
    two = metrics(a, b, 2)
    first = primary(two)
    # Missing text and two empty token sets cannot establish place identity.
    prefix = bool(right.strip()) and left.startswith(right)
    full = existing["_post_code"]["score"] == 3
    same_code = (
        candidate.get("post_code") is not None
        and existing.get("post_code") == candidate["post_code"]
    )
    second = None
    if first <= 0.845 and full and same_code:
        second = float(format(secondary(two, metrics(a, b, 8)), ".3f"))
    reasons = []
    if prefix:
        reasons.append("address_prefix")
    if d <= 49:
        reasons.append("within_49m")
    if a and b and first > 0.845:
        reasons.append("strong_text")
    if second is not None and second >= 0.75 and d < 150:
        reasons.append("full_postcode_and_overlap")

    return {
        "existing": existing["id"],
        "candidate": candidate["id"],
        "metres": d,
        "primary": first,
        "secondary_3dp": second,
        "reasons": reasons,
        "merge": bool(reasons),
    }


def _road(value: str | None) -> str:
    # Compare whole names after resolving provider case, punctuation and abbreviations.
    expanded = expand(str(value or "").title())
    return " ".join(clean(expanded).split())


def _enrich_postcode(kept: dict, candidate: dict, similarity: float) -> str:
    """Copy only a strictly more precise postcode from a compatible duplicate."""
    if similarity < POSTCODE_MIN_SIMILARITY:
        return "below_threshold"
    road, other = _road(kept.get("post_route")), _road(candidate.get("post_route"))
    if road and other and road != other:
        return "different_streets"
    number = kept.get("post_street_no")
    incoming = candidate.get("post_street_no")
    if (
        number not in (None, "")
        and incoming not in (None, "")
        and str(number).strip().casefold() != str(incoming).strip().casefold()
    ):
        return "different_house_numbers"
    current = postcode_components(kept)
    proposed = postcode_components(candidate)
    if current is None or not proposed:
        return "invalid_postcode"
    if proposed[: len(current)] != current:
        return "different_postcodes"

    kept["post_code"] = candidate["post_code"]
    kept["_post_code"] = candidate["_post_code"].copy()
    # Only fill a missing number when both street names agree.
    if number in (None, "") and incoming not in (None, "") and road and road == other:
        kept["post_street_no"] = incoming
    render_addresses(kept)
    return "updated"


def _same_numbered_address(a: dict, b: dict) -> bool:
    number, road = street_number(a), _road(a.get("post_route"))
    if not number or not road:
        return False
    if number != street_number(b) or road != _road(b.get("post_route")):
        return False
    first, second = postcode_components(a), postcode_components(b)
    if first is None or second is None:
        return False
    shared = min(len(first), len(second))
    return first[:shared] == second[:shared]


def _merged_pickup(reference: dict, kept: dict, matches: list[dict]) -> str:
    """Keep the hint tied to the displayed destination and the first pin."""
    hint = reference["_pick_up_accuracy"]
    if hint == "GENERAL":
        # Postcode completion can also fill a missing house number, but the
        # retained coordinates still belong to the original street result.
        if (
            not street_number(reference)
            and street_number(kept)
            and kept["lat"] is not None
            and kept["lon"] is not None
        ):
            return "SPECIFIC"
        return hint

    # A nearby taxi rank or house cannot turn a venue into a pickup point.
    # Only a matching HERE point address can corroborate a Google address.
    if "street_address" in (reference.get("types") or ()) and any(
        other.get("_pick_up_accuracy") == "ACCURATE"
        and "houseNumber" in (other.get("types") or ())
        and _same_numbered_address(kept, other)
        for other in matches
    ):
        hint = "ACCURATE"
    if hint == "ACCURATE" and any(
        unrounded_distance_m(kept, other) > PICKUP_MAX_METRES
        for other in matches
        if other.get("lat") is not None and other.get("lon") is not None
    ):
        return "SPECIFIC"
    return hint


def merge(
    locations: list[dict], *, trace: list | None = None, sources: dict | None = None
) -> list[dict]:
    """Keep first-match grouping independent of the postcode shown to the caller."""
    groups = []
    seen = {}
    for row in locations:
        if not row or row.get("id") is None:
            continue
        key = str(row["id"])
        if key in seen:
            seen[key]["_count"] += 1
            if trace is not None:
                trace.append({"repeat_id": row["id"], "survivor": seen[key]["id"]})
            continue
        for reference, kept, matches in groups:
            decision = compare(reference, row)
            if trace is not None:
                trace.append(decision)
            if not decision["merge"]:
                continue
            matches.append(row)
            kept["_count"] += 1
            score = row["_post_code"]["score"]
            if score > kept["_post_code"]["score"]:
                # An earlier duplicate may have changed the comparison text.
                # A transfer must qualify against the actual displayed address.
                similarity = decision["primary"]
                if reference["_address"] != kept["_address"]:
                    similarity = primary(
                        metrics(clean(kept["_address"]), clean(row["_address"]), 2)
                    )
                decision["postcode_similarity"] = similarity
                decision["postcode_action"] = _enrich_postcode(kept, row, similarity)
            else:
                decision["postcode_action"] = "no_improvement"

            # Compare later candidates against the latest address whose postcode
            # is more precise than the first row's, independently of the display.
            if score > reference["_post_code"]["score"]:
                reference["_address"] = row["_address"]
            kept.setdefault("_other_addr", []).append(row["_address"])
            for field in ("_search_string", "_search_ref", "_source"):
                kept[field].extend(row[field])
            seen[key] = kept
            break
        else:
            item = deepcopy(row)
            item["_count"] = 1
            groups.append((row.copy(), item, []))
            seen[key] = item
            if trace is not None:
                trace.append({"kept": row["id"]})
    for reference, kept, matches in groups:
        if matches and "_pick_up_accuracy" in reference:
            kept["_pick_up_accuracy"] = _merged_pickup(reference, kept, matches)
        if matches and sources is not None:
            # Recheck the retained address after postcode completion. A nearby
            # result cannot supply a tenant or a flat to the retained address.
            estimated = any(
                other["_source"][0] == "here_maps"
                and sources[str(other["id"])].get("houseNumberType") == "interpolated"
                and _same_numbered_address(kept, other)
                for other in matches
            )
            kept["DELIVERY_IS_POSSIBLE"] = delivery_is_possible(
                kept, sources[str(kept["id"])], estimated=estimated
            )
    return [kept for _, kept, _ in groups]
