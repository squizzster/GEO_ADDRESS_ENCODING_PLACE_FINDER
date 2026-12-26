"""Convert Google and HERE results to a common address format before merging."""

from __future__ import annotations

import math
import re

ABBREVIATIONS = {
    "St": "Street",
    "Rd": "Road",
    "Dr": "Drive",
    "Ct": "Court",
    "Ln": "Lane",
    "Ave": "Avenue",
    "Blvd": "Boulevard",
    "Pl": "Place",
    "Ter": "Terrace",
    "Cir": "Circle",
    "Wy": "Way",
    "Hwy": "Highway",
    "Fwy": "Freeway",
    "Aly": "Alley",
    "Cres": "Crescent",
    "Trl": "Trail",
    "Pth": "Path",
    "Wk": "Walk",
    "Lp": "Loop",
    "Cl": "Close",
    "Esp": "Esplanade",
    "Mw": "Mews",
    "Rue": "Rue",
    "Stra": "Stravenue",
    "Qy": "Quay",
    "Byw": "Byway",
    "Pmd": "Promenade",
    "Pkwy": "Parkway",
    "Arc": "Arcade",
    "Prd": "Parade",
    "Crr": "Corridor",
    "Cds": "Cul-de-Sac",
    "Acc": "Access Road",
}
FACILITIES = {
    "train_station": "Train Station",
    "Railway Station": "Train Station",
    "bus_station": "Bus Station",
    "Bus Station": "Bus Station",
    "Airport": "Airport",
    "Hotel": "Hotel",
}
# Ordered suffix tests, deliberately without a start anchor or a strip().
_OUTWARD = r"([A-Z]{1,2})([0-9]{1,2})([A-Z]?)"
_POSTCODES = [
    re.compile(_OUTWARD + tail + "$", re.IGNORECASE | re.ASCII)
    for tail in ("", r" ?([0-9])", r" ?([0-9])([A-Z]{2})")
]


def unrounded_distance_m(a: dict, b: dict) -> float:
    """Return unrounded metres, or 1,000,000 if either position is incomplete."""
    coords = (a.get("lat"), a.get("lon"), b.get("lat"), b.get("lon"))
    if None in coords:
        return 1_000_000
    lat1, lon1, lat2, lon2 = (math.radians(float(x)) for x in coords)
    h = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    )
    return 6371.64 * (2 * math.atan2(math.sqrt(h), math.sqrt(abs(1 - h)))) * 1000


def distance_m(a: dict, b: dict) -> int:
    """Keep the original whole-metre distances for matching and display."""
    return int(unrounded_distance_m(a, b))


def postcode(value: str | None) -> dict:
    if value:
        for score, pattern in enumerate(_POSTCODES, 1):
            match = pattern.search(str(value))
            if match:
                first, second, *rest = match.groups()
                return {
                    "score": score,
                    "part_1": first,
                    "part_2": second,
                    "part_3": "".join(rest),
                }
    return {"score": 0, "part_1": None, "part_2": None, "part_3": None}


def postcode_components(loc: dict) -> tuple[str, ...] | None:
    """Check the entire supplied code before transferring it to another result."""
    value = loc.get("post_code")
    if value is None or value == "":
        return ()
    score = loc["_post_code"]["score"]
    if not score:
        return None
    # A suffix can score for display, but only a complete field can be copied.
    # Separate district and sector so MK6 cannot be extended to MK60.
    match = _POSTCODES[score - 1].fullmatch(str(value).upper())
    return match.groups() if match else None


def expand(text: str | None) -> str | None:
    if text is not None:
        for abbreviation, name in ABBREVIATIONS.items():
            text = re.sub(r"\b" + re.escape(abbreviation) + r"\.?\b", name, text)
    return text


def google(place: dict) -> dict:
    components = {}
    for component in place.get("addressComponents") or []:
        kinds = component.get("types") or []
        if kinds:
            components[kinds[0]] = component.get("longText")
    position = place.get("location") or {}
    kinds = place.get("types")
    loc = {
        "id": place["id"],
        "lat": position.get("latitude"),
        "lon": position.get("longitude"),
        "Z_original_add": expand(place.get("formattedAddress")),
        "post_country": components.get("country"),
        "post_street_no": components.get("street_number"),
        "types": kinds,
        "type": kinds[0] if kinds else None,
    }
    title = (place.get("displayName") or {}).get("text")
    if title is not None:
        loc["post_title"] = expand(title)
    plus = (place.get("plusCode") or {}).get("globalCode")
    if plus is not None:
        loc["plus_code"] = plus
    # Later defined components override earlier fallbacks, even when empty.
    for source, key in (
        ("postal_code_prefix", "post_code"),
        ("postal_code", "post_code"),
        ("postal_town", "post_town"),
        ("premise", "post_district"),
        ("locality", "post_district"),
        ("route", "post_route"),
        ("administrative_area_level_1", "post_admin_1"),
        ("administrative_area_level_2", "post_admin_2"),
    ):
        if components.get(source) is not None:
            loc[key] = components[source]
    town, county = loc.get("post_town"), loc.get("post_admin_2")
    if county is not None and town is not None:
        if town == county:
            loc["post_admin_2"] = None
        elif loc.get("post_district") is None:
            loc.update(post_district=town, post_town=county, post_admin_2=None)
    number, road = loc.get("post_street_no"), loc.get("post_route")
    if road is not None and (
        loc.get("post_title") == road
        or (number is not None and loc.get("post_title") == f"{number} {road}")
    ):
        loc["post_title"] = None
    if loc.get("post_district") is not None and loc["post_district"] == loc.get(
        "post_town"
    ):
        loc["post_district"] = None
    return loc


def here(place: dict) -> dict:
    address = place.get("address") or {}
    position = place.get("position") or {}
    title, district = place.get("title"), address.get("district")
    if title == address.get("label"):
        title = None
    if title == district:
        district = None
    town = address.get("city")
    if town is None:
        town = district
    categories = [cat.get("name") for cat in place.get("categories") or []]
    result_type = place.get("resultType")
    kind = categories[0] if categories and categories[0] is not None else result_type
    loc = {
        "id": place["id"],
        "lat": position.get("lat"),
        "lon": position.get("lng"),
        "Z_original_add": address.get("label"),
        "post_title": title,
        "post_code": address.get("postalCode"),
        "post_town": town,
        "post_street_no": address.get("houseNumber"),
        "post_admin_1": address.get("state"),
        "post_admin_2": address.get("county"),
        "post_route": address.get("street"),
        "post_country": address.get("countryName"),
        "plus_code": None,
        "type": kind,
        "types": categories + [result_type],
    }
    if district is not None and district != town:
        loc["post_district"] = district
        code = loc["post_code"]
        # HERE can repeat a postcode district such as MK6 in the district field.
        if code is not None and code.startswith(district):
            loc["post_district"] = None
    return loc


def _join(items, separator=", "):
    # Omit zero placeholders and empty components from display addresses.
    return separator.join(str(item) for item in items if item and item != "0")


def addresses(loc: dict) -> None:
    title, town, district = (
        loc.get(k) for k in ("post_title", "post_town", "post_district")
    )
    if title is not None and title in (town, district):
        title = loc["post_title"] = None
    facility = FACILITIES.get(loc.get("type"))
    if facility:
        loc["type"] = facility.lower().replace(" ", "_")
        if title is None:
            name = district if district is not None else town
            if name is not None:
                title = f"{name} {facility}"
        elif not re.search(r"\b" + facility + r"\b", title, re.IGNORECASE):
            title += " " + facility
    if title is not None:
        title = loc["post_title"] = re.sub(r"\s{2,}", " ", title)
    render_addresses(loc)


def render_addresses(loc: dict) -> None:
    """Rebuild the three display strings without changing place identity."""
    title, town, district = (
        loc.get(k) for k in ("post_title", "post_town", "post_district")
    )
    street = _join([loc.get("post_street_no"), loc.get("post_route")], " ")
    street = re.sub(r"\s{2,}", " ", street)
    code = loc.get("post_code")
    parts = [
        v
        for v in (title, street, district, town, code, loc.get("post_country"))
        if v is not None and v != ""
    ]
    long = _join(parts)
    for _ in range(2):
        long = re.sub(r"([^,]+),\s+\1", r"\1", long)
    loc["_address"] = long
    loc["_address_no_title"] = _join(parts[1:] if title is not None else parts)
    short = (
        [title, code]
        if title is not None
        else [street, district if district is not None else town, code]
    )
    loc["_short_address"] = _join(short)


def _validate_location(loc: dict) -> None:
    """Reject a malformed candidate without losing valid neighbours."""
    for key, bound in (("lat", 90), ("lon", 180)):
        value = loc[key]
        if value is not None:
            if isinstance(value, bool) or not -bound <= float(value) <= bound:
                raise ValueError("Invalid coordinates")
            loc[key] = float(value)
    kinds = loc.get("types")
    if kinds is not None and (
        not isinstance(kinds, list)
        or any(kind is not None and not isinstance(kind, str) for kind in kinds)
    ):
        raise ValueError("Invalid place types")
    for key, value in loc.items():
        if value is None or key in ("id", "lat", "lon", "types"):
            continue
        if key == "post_street_no" and type(value) is int:
            continue
        if not isinstance(value, str):
            raise TypeError("Invalid address component")


# Use the result's own tags. A venue can have a route and a postal code in
# its address components. Some responses omit the broad POI tags.
_GOOGLE_DESTINATIONS = {
    "airport",
    "bakery",
    "bank",
    "bar",
    "bus_station",
    "bus_stop",
    "cafe",
    "church",
    "establishment",
    "gas_station",
    "hospital",
    "hotel",
    "intersection",
    "landmark",
    "lodging",
    "mosque",
    "museum",
    "natural_feature",
    "park",
    "parking",
    "pharmacy",
    "place_of_worship",
    "point_of_interest",
    "premise",
    "pub",
    "restaurant",
    "school",
    "shopping_mall",
    "stadium",
    "store",
    "street_address",
    "subpremise",
    "subway_station",
    "supermarket",
    "taxi_service",
    "tourist_attraction",
    "train_station",
    "transit_station",
    "transit_stop",
    "university",
}


def street_number(loc: dict) -> str:
    """Compare numeric and text house numbers, excluding display placeholders."""
    number = str(loc.get("post_street_no") or "").strip().casefold()
    return "" if number == "0" else number


_UNIT_WORD = r"(?:flat|apartment|apt|suite|office|unit|room)\.?\s+#?"
_REQUESTED_UNIT = re.compile(
    rf"(?:^|,)\s*{_UNIT_WORD}([a-z]*\d[\w/-]*|[a-z])(?=\s|,|$)", re.IGNORECASE
)


def delivery_is_possible(loc: dict, place: dict, *, estimated: bool = False) -> bool:
    """Does this result give a plausible UK letter address? No personal name required."""
    if not _POSTCODES[-1].fullmatch((loc.get("post_code") or "").strip()):
        return False

    road = (loc.get("post_route") or "").strip()
    number = street_number(loc)
    numbered = bool(road and number)
    kinds = {
        kind.casefold().replace(" ", "_") for kind in loc.get("types") or () if kind
    }
    if loc["_source"][0] == "google_maps":
        parts = {
            kind: part.get("longText")
            for part in place.get("addressComponents") or []
            for kind in part.get("types") or []
            if kind in ("premise", "subpremise", "room")
        }
        building = parts.get("premise")
        unit = parts.get("subpremise") or parts.get("room")
    else:
        address = place.get("address") or {}
        building = address.get("building")
        unit = address.get("unit") or address.get("room")

    building = building.strip().casefold() if isinstance(building, str) else ""
    title = (loc.get("post_title") or "").strip().casefold()
    # A requested flat must survive in the line used on the envelope.
    # A bare "1" must not match the house number "19" or a postcode.
    requested = _REQUESTED_UNIT.search(loc["_search_string"][0].lstrip("*"))
    if requested:
        wanted = requested[1].casefold()
        # Accept both "Flat 2 ..." and Google's separate leading "2, ...".
        labels = {m[1].casefold() for m in _REQUESTED_UNIT.finditer(loc["_address"])}
        fields = {s.strip().casefold() for s in loc["_address"].split(",")}
        if wanted not in labels | fields:
            return False
    has_unit = type(unit) is int or (isinstance(unit, str) and unit.strip())
    if (numbered or building) and has_unit:
        return True
    if kinds & {
        "apartment_building",
        "apartment_complex",
        "apartments",
        "condominium_complex",
        "housing_complex",
        "office_building",
        "landmark",
        "landmark-attraction",
        "tourist_attraction",
        "place_of_worship",
        "pagoda",
        "park",
        "intersection",
        "train_station",
        "bus_station",
        "taxi_stand",
    }:
        return False

    # A named tenant can receive a parcel at a shared building. The building
    # on its own does not identify which tenant should receive it.
    if title and kinds & {"farm", "farming"}:
        return True
    if (
        title
        and title != building
        and kinds & {"establishment", "place", "lawyer", "store", "corporate_office"}
    ):
        return bool(building or road)

    # A premise tag by itself is common on ordinary terraced houses. An
    # extra building name at a numbered address can describe a whole block.
    if numbered:
        if building and building != f"{number} {road.casefold()}":
            return False
        # Some flats use their street number as the entire postal address.
        # Require a second signal before rejecting a bare numeric subpremise.
        return not (estimated and "subpremise" in kinds and number.isdecimal())
    return bool(building or (title and "premise" in kinds))


def _here_pickup_place(place: dict) -> str:
    categories = place.get("categories") or []
    if not categories:
        return "SPECIFIC"
    primary = next((c for c in categories if c.get("primary")), categories[0])
    code = primary.get("id")
    # HERE taxi stands and rideshare pickup zones, including localised labels.
    if code in ("400-4100-0047", "400-4100-0051") or primary.get("name") in (
        "Taxi Stand",
        "Taxi Rank",
        "Rideshare Pickup",
    ):
        return "ACCURATE"
    # A settlement, administrative region, postal area or street can itself
    # appear as a place. A named intersection remains a specific destination.
    if isinstance(code, str) and code.startswith(("900-9100-", "900-9400-")):
        return "SPECIFIC" if code == "900-9400-0402" else "GENERAL"
    return "SPECIFIC"


def _pick_up_accuracy(provider: str, place: dict, loc: dict) -> str:
    """Classify this result while the raw provider evidence is available."""
    if loc["lat"] is None or loc["lon"] is None:
        return "GENERAL"
    if provider == "here":
        kind = place.get("resultType")
        if kind == "houseNumber" and street_number(loc):
            if place.get("houseNumberType") in ("PA", "MPA"):
                return "ACCURATE"
            return "SPECIFIC"
        if kind == "place":
            return _here_pickup_place(place)
        if kind == "intersection":
            return "SPECIFIC"
        if kind:
            return "GENERAL"
    else:
        kinds = set(loc.get("types") or ())
        if "taxi_stand" in kinds:
            return "ACCURATE"
        if kinds & _GOOGLE_DESTINATIONS:
            return "SPECIFIC"
        if kinds:
            return "GENERAL"

    # An untyped result needs more than a title, postcode or map pin.
    return "SPECIFIC" if street_number(loc) and loc.get("post_route") else "GENERAL"


def normalize(
    requests,
    responses: dict,
    bias: dict,
    warnings: list | None = None,
    *,
    sources: dict | None = None,
) -> list[dict]:
    """Response keys are zero-based request indices. Process Google before HERE."""
    rows = []
    for provider, field, parser, source in (
        ("google", "places", google, "google_maps"),
        ("here", "items", here, "here_maps"),
    ):
        for index in sorted(responses, key=int):
            req = requests[int(index)]
            if req.provider != provider:
                continue
            payload = responses[index]
            if not isinstance(payload, dict) or not isinstance(
                payload.get(field, []), list
            ):
                raise TypeError(
                    f"Invalid {provider} response {index}. Expected an object with a '{field}' list"
                )
            position = 0
            for source_index, place in enumerate(payload.get(field, []), 1):
                if isinstance(place, dict) and place.get("id") is None:
                    continue
                try:
                    if (
                        not isinstance(place, dict)
                        or type(place["id"]) not in (int, str)
                        or not str(place["id"]).strip()
                    ):
                        raise TypeError("Invalid provider row")
                    loc = parser(place)
                    _validate_location(loc)
                    metres = distance_m(bias, loc)
                    loc.update(
                        _position=position + 1,
                        _source=[source],
                        _search_ref=[req.reference],
                        _search_string=[("*" if req.augmented else "") + req.query],
                        km_from_bias=metres / 1000 if metres else 0,
                        _post_code=postcode(loc.get("post_code")),
                    )
                    addresses(loc)
                    loc["_pick_up_accuracy"] = _pick_up_accuracy(provider, place, loc)
                    loc["DELIVERY_IS_POSSIBLE"] = delivery_is_possible(loc, place)
                    if not loc["_address"].strip() and (
                        loc["lat"] is None or loc["lon"] is None
                    ):
                        raise ValueError("No address or position")
                except (
                    ValueError,
                    TypeError,
                    AttributeError,
                    KeyError,
                    IndexError,
                    OverflowError,
                    RecursionError,
                ):
                    if warnings is None:
                        raise
                    warnings.append(
                        f"{req.provider} request {index} skipped malformed row {source_index}"
                    )
                    continue
                position += 1
                if sources is not None:
                    sources.setdefault(str(loc["id"]), place)
                rows.append(loc)
    return rows
