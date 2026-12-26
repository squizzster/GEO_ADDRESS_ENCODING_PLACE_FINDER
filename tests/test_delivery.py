"""Offline checks for the single per-result letter delivery hint."""

import unittest

from tests.test_pickup import google, here, lookup


class DeliveryHint(unittest.TestCase):
    def test_premise_tag_alone_does_not_disqualify_a_house(self):
        address = {
            "street_number": "27",
            "route": "High Street",
            "postal_code": "MK6 2AA",
        }
        for kinds in (["premise", "street_address"], ["street_address"], []):
            with self.subTest(kinds=kinds):
                place = google("27 High Street", kinds, **address)
                (row,) = lookup([place])["locations"]
                self.assertIs(row["DELIVERY_IS_POSSIBLE"], True)

    def test_standalone_named_house_and_farm(self):
        for place in (
            google(
                "The Gatehouse",
                ["premise", "street_address"],
                premise="The Gatehouse",
                postal_code="MK6 2AA",
            ),
            google(
                "Oak Farm",
                ["farm", "establishment"],
                premise="Oak Farm",
                postal_code="MK6 2AA",
            ),
        ):
            with self.subTest(place=place["id"]):
                self.assertIs(
                    lookup([place])["locations"][0]["DELIVERY_IS_POSSIBLE"], True
                )

    def test_incomplete_postcode_is_not_enough_for_a_letter(self):
        for code in (None, "MK6", "MK6 2", "prefix MK6 2AA"):
            with self.subTest(code=code):
                item = here(
                    "27 High Street",
                    "houseNumber",
                    houseNumberType="PA",
                    address={
                        "houseNumber": 27,
                        "street": "High Street",
                        "postalCode": code,
                    },
                )
                (row,) = lookup(items=[item])["locations"]
                self.assertIs(row["DELIVERY_IS_POSSIBLE"], False)
                self.assertEqual(row["_pick_up_accuracy"], "ACCURATE")

    def test_completion_rechecks_a_retained_house(self):
        place = google(
            "27 High Street",
            ["premise", "street_address"],
            street_number="27",
            route="High Street",
            postal_code="MK6 2",
            postal_town="Example Town",
            country="United Kingdom",
        )
        item = here(
            "27 High Street",
            "houseNumber",
            address={
                "label": "27 High Street",
                "street": "High Street",
                "houseNumber": 27,
                "city": "Example Town",
                "countryName": "United Kingdom",
                "postalCode": "MK6 2AA",
            },
        )
        data = lookup([place], [item])
        self.assertIs(data["before_merge"][0]["DELIVERY_IS_POSSIBLE"], False)
        (row,) = data["locations"]
        self.assertEqual(row["post_code"], "MK6 2AA")
        self.assertIs(row["DELIVERY_IS_POSSIBLE"], True)

    def test_a_bare_subpremise_needs_more_than_one_warning_sign(self):
        for number, subtype, other, expected in (
            ("21", "interpolated", "21", False),
            ("21", "interpolated", "23", True),
            ("21", "PA", "21", True),
            ("21B", "interpolated", "21B", True),
        ):
            with self.subTest(number=number, subtype=subtype, other=other):
                place = google(
                    f"{number} High Street",
                    ["subpremise", "street_address"],
                    route="High Street",
                    street_number=number,
                    postal_code="MK6 2AA",
                )
                item = here(
                    f"{other} High Street",
                    "houseNumber",
                    houseNumberType=subtype,
                    address={
                        "houseNumber": other,
                        "street": "High Street",
                        "postalCode": "MK6 2AA",
                    },
                )
                result = lookup([place], [item])
                self.assertIs(result["before_merge"][0]["DELIVERY_IS_POSSIBLE"], True)
                self.assertIs(result["locations"][0]["DELIVERY_IS_POSSIBLE"], expected)

    def test_requested_flat_must_appear_on_the_envelope(self):
        for unit, expected in (("1", False), ("2", True)):
            place = google(
                f"{unit}, 19 High Street",
                ["subpremise", "street_address"],
                street_number="19",
                route="High Street",
                subpremise=unit,
                postal_code="MK6 2AA",
            )
            (row,) = lookup([place], query=f"Flat {unit}, 19 High Street")["locations"]
            self.assertIs(row["_address"].startswith(f"{unit}, "), expected)
            self.assertIs(row["DELIVERY_IS_POSSIBLE"], expected)

    def test_areas_streets_postcodes_and_landmarks(self):
        for name, kind in (
            ("Milton Keynes", "locality"),
            ("MK6 2", "postal_code_prefix"),
            ("MK6 2DE", "postal_code"),
            ("Perran Avenue", "route"),
            ("Peace Pagoda", "tourist_attraction"),
        ):
            with self.subTest(name=name):
                item = google(name, [kind], postal_code="MK6 2AA")
                for query in (name, "Flat 3, 10 High Street"):
                    (row,) = lookup([item], query=query)["locations"]
                    self.assertIs(row["DELIVERY_IS_POSSIBLE"], False)

    def test_unit_needed_only_if_requested_at_a_named_farm(self):
        place = google(
            "Oak Farm",
            ["farm", "establishment"],
            premise="Oak Farm",
            subpremise="Unit 2",
            postal_code="MK6 2AA",
        )
        for query, expected in (("Oak Farm", True), ("Unit 2, Oak Farm", False)):
            (row,) = lookup([place], query=query)["locations"]
            self.assertIs(row["DELIVERY_IS_POSSIBLE"], expected)

    def test_numbered_addresses_including_letters(self):
        for number in (27, "21B", "15A", "0", None):
            with self.subTest(number=number):
                place = google(
                    f"{number} Perran Avenue",
                    ["street_address"],
                    route="Perran Avenue",
                    street_number=number,
                    postal_code="MK6 2AA",
                )
                (row,) = lookup([place])["locations"]
                self.assertIs(row["DELIVERY_IS_POSSIBLE"], number not in ("0", None))

    def test_same_pin_does_not_transfer_a_tenants_hint_to_the_building(self):
        address = {
            "premise": "Example House",
            "street_number": "300",
            "route": "South Row",
            "postal_code": "MK9 2AA",
        }
        building = google("Example House", ["premise", "street_address"], **address)
        tenant = google(
            "Example Solicitors",
            ["lawyer", "establishment"],
            premise="Example House",
            postal_code="MK9 2AA",
        )
        office = google("Office 111", ["subpremise"], subpremise="111", **address)
        result = lookup([building, tenant, office])
        self.assertEqual(
            [r["DELIVERY_IS_POSSIBLE"] for r in result["before_merge"]],
            [False, True, True],
        )
        (row,) = result["locations"]
        self.assertEqual(row["_count"], 3)
        self.assertIs(row["DELIVERY_IS_POSSIBLE"], False)

    def test_flat_and_block_are_different_even_at_a_known_pickup_point(self):
        address = {
            "building": "Example Court",
            "street": "High Street",
            "houseNumber": "10",
            "postalCode": "MK6 2AA",
        }
        for unit in (None, "Flat 3"):
            with self.subTest(unit=unit):
                item = here(
                    "Example Court",
                    "houseNumber",
                    houseNumberType="PA",
                    address={**address, "unit": unit},
                )
                (row,) = lookup(items=[item])["locations"]
                self.assertEqual(row["_pick_up_accuracy"], "ACCURATE")
                self.assertIs(row["DELIVERY_IS_POSSIBLE"], bool(unit))

    def test_each_returned_result_has_its_own_boolean(self):
        address = {
            "street_number": "10",
            "route": "Upper George Street",
            "postal_code": "LU1 2AA",
        }
        block = google(
            "Example Court", ["apartment_building", "establishment"], **address
        )
        flat = google("Flat 3", ["subpremise"], 52.01, subpremise="3", **address)
        company = here(
            "Example Ltd",
            "place",
            52.02,
            address={"building": "Example House", "postalCode": "LU1 2AA"},
        )
        unit_only = google(
            "Flat 3 alone", ["subpremise"], 52.03, subpremise="3", postal_code="LU1 2AA"
        )
        rows = lookup([block, flat, unit_only], [company])["locations"]
        self.assertEqual(
            [r["DELIVERY_IS_POSSIBLE"] for r in rows], [False, True, False, True]
        )
        self.assertTrue(all(type(r["DELIVERY_IS_POSSIBLE"]) is bool for r in rows))
