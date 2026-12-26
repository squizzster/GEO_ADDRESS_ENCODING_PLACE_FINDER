"""Pickup hints for independent and consolidated results using offline replies."""

import unittest

from place_search import replay


def google(name, kinds, lat=52.0, **components):
    return {
        "id": "google-" + name,
        "displayName": {"text": name},
        "types": kinds,
        "location": {"latitude": lat, "longitude": 0},
        "addressComponents": [
            {"types": [kind], "longText": value} for kind, value in components.items()
        ],
    }


def here(name, kind, lat=52.0, **details):
    return {
        "id": "here-" + name,
        "title": name,
        "resultType": kind,
        "position": {"lat": lat, "lng": 0},
        **details,
    }


def lookup(places=(), items=(), query="example"):
    return replay(
        {
            "input": {"query": query},
            "responses_by_request_index": {
                "0": {"items": list(items)},
                "1": {"places": list(places)},
            },
        },
        explain=True,
    )


def hints(rows):
    return [r["_pick_up_accuracy"] for r in rows]


class PickupHints(unittest.TestCase):
    def test_mixed_results_are_classified_per_entry(self):
        data = lookup(
            [
                google("General Hospital", ["hospital"], 52.01),
                google("Town Taxi Rank", ["point_of_interest", "taxi_stand"], 52.02),
            ],
            [here("MK6 2", "locality", address={"postalCode": "MK6 2"})],
            query="MK6 2",
        )
        for key in ("before_merge", "locations"):
            self.assertEqual(hints(data[key]), ["SPECIFIC", "ACCURATE", "GENERAL"])

    def test_geographic_results_and_postcodes_stay_general(self):
        for name, google_type, here_type in (
            ("Oxford Street", "route", "street"),
            ("MK6", "postal_code_prefix", "locality"),
            ("MK6 2", "postal_code_prefix", "locality"),
            ("MK6 2DE", "postal_code", "postalCodePoint"),
            ("Willen", "neighborhood", "locality"),
            ("Milton Keynes", "locality", "locality"),
            ("County", "administrative_area_level_2", "administrativeArea"),
            ("Unknown", "unknown", "unknown"),
        ):
            with self.subTest(name=name):
                data = lookup(
                    [google(name, [google_type])],
                    [here(name, here_type)],
                    query=name,
                )
                self.assertEqual(hints(data["before_merge"]), ["GENERAL", "GENERAL"])
                self.assertEqual(hints(data["locations"]), ["GENERAL"])

    def test_unmerged_landmarks_and_numbered_venues(self):
        data = lookup(
            [
                google(
                    "Milton Keynes Peace Pagoda",
                    ["tourist_attraction", "place_of_worship", "point_of_interest"],
                    postal_code="MK15 0BA",
                ),
                google(
                    "Shop", ["store"], 52.02, route="Example Road", street_number="2"
                ),
            ],
            [
                here(
                    "Peace Pagoda",
                    "place",
                    52.0015,
                    categories=[{"name": "Pagoda"}],
                    access=[{"lat": 52.001, "lng": 0}],
                )
            ],
        )
        self.assertEqual(hints(data["locations"]), ["SPECIFIC"] * 3)

    def test_here_categories_use_the_primary_category(self):
        for categories, expected in (
            ([{"name": "Taxi Stand"}], "ACCURATE"),
            ([{"id": "400-4100-0047"}], "ACCURATE"),
            ([{"id": "400-4100-0051"}], "ACCURATE"),
            ([{"id": "900-9400-0400"}], "GENERAL"),
            (
                [{"name": "Taxi Stand"}, {"name": "Airport", "primary": True}],
                "SPECIFIC",
            ),
        ):
            with self.subTest(categories=categories):
                item = here("Terminal", "place", categories=categories)
                self.assertEqual(hints(lookup(items=[item])["locations"]), [expected])

    def test_point_addresses_and_estimates(self):
        for subtype, expected in (
            ("PA", "ACCURATE"),
            ("MPA", "ACCURATE"),
            ("interpolated", "SPECIFIC"),
            (None, "SPECIFIC"),
            (["bad"], "SPECIFIC"),
        ):
            with self.subTest(subtype=subtype):
                item = here(
                    "10 Example Road",
                    "houseNumber",
                    address={"street": "Example Road", "houseNumber": 10},
                    houseNumberType=subtype,
                )
                result = lookup(items=[item])["locations"]
                self.assertEqual(hints(result), [expected])
                self.assertNotIn("houseNumberType", result[0])
                del item["position"]["lat"]
                self.assertEqual(hints(lookup(items=[item])["locations"]), ["GENERAL"])

    def test_confirmation_requires_agreement_on_address_and_position(self):
        first = google(
            "10 Example Road",
            ["street_address"],
            street_number="10",
            route="Example Road",
            postal_code="MK6 2DE",
        )
        self.assertEqual(hints(lookup([first])["locations"]), ["SPECIFIC"])
        for lat, road, number, code, expected in (
            (52.0001, "Example Rd", 10, "MK6 2", "ACCURATE"),
            (52.0016, "Example Road", 10, "MK6 2DE", "SPECIFIC"),
            (52.0001, "Other Road", 10, "MK6 2DE", "SPECIFIC"),
            (52.0001, "Example Road", 11, "MK6 2DE", "SPECIFIC"),
            (52.0001, "Example Road", 10, "MK6 2DF", "SPECIFIC"),
        ):
            with self.subTest(lat=lat, road=road, number=number, code=code):
                label = f"{number} {road}, {code}"
                item = here(
                    label,
                    "houseNumber",
                    lat,
                    houseNumberType="PA",
                    address={
                        "label": label,
                        "street": road,
                        "houseNumber": number,
                        "postalCode": code,
                    },
                )
                data = lookup([first], [item])
                self.assertEqual(hints(data["before_merge"]), ["SPECIFIC", "ACCURATE"])
                self.assertEqual(hints(data["locations"]), [expected])
                self.assertEqual(data["locations"][0]["lat"], 52.0)

    def test_disagreement_downgrades_a_pickup_point(self):
        first = google("Station Taxi Rank", ["taxi_stand"])
        for metres, expected in ((49.99, "ACCURATE"), (50.01, "SPECIFIC")):
            with self.subTest(metres=metres):
                second = here(
                    "Station Taxi Rank",
                    "place",
                    52 + metres / 111206.097,
                    categories=[{"name": "Taxi Stand"}],
                )
                data = lookup([first], [second])
                self.assertEqual(hints(data["before_merge"]), ["ACCURATE", "ACCURATE"])
                self.assertEqual(hints(data["locations"]), [expected])

    def test_untyped_results_need_more_than_a_title_or_coordinates(self):
        for components, expected in (
            ({}, "GENERAL"),
            ({"route": "Example Road", "street_number": "0"}, "GENERAL"),
            ({"route": "Example Road", "street_number": "10A"}, "SPECIFIC"),
        ):
            with self.subTest(components=components):
                item = google("Example", [], **components)
                self.assertEqual(hints(lookup([item])["locations"]), [expected])

    def test_nearby_address_cannot_upgrade_an_unrelated_destination(self):
        nearby = here(
            "10 Example Road",
            "houseNumber",
            houseNumberType="PA",
            address={"street": "Example Road", "houseNumber": "10"},
        )
        for kind, expected in (("route", "GENERAL"), ("train_station", "SPECIFIC")):
            with self.subTest(kind=kind):
                data = lookup([google("Example", [kind])], [nearby])
                self.assertEqual(hints(data["locations"]), [expected])

    def test_postcode_completion_does_not_change_the_street_pin(self):
        street = google(
            "Example Road",
            ["route"],
            route="Example Road",
            postal_code="MK6",
            postal_town="Example Town",
            country="United Kingdom",
        )
        label = "1 Example Road, MK6 2DE"
        address = here(
            label,
            "houseNumber",
            52.0001,
            houseNumberType="PA",
            address={
                "label": label,
                "street": "Example Road",
                "houseNumber": "1",
                "postalCode": "MK6 2DE",
                "city": "Example Town",
                "countryName": "United Kingdom",
            },
        )
        data = lookup([street], [address])
        self.assertEqual(hints(data["before_merge"]), ["GENERAL", "ACCURATE"])
        self.assertEqual(data["locations"][0]["post_street_no"], "1")
        self.assertEqual(hints(data["locations"]), ["SPECIFIC"])
