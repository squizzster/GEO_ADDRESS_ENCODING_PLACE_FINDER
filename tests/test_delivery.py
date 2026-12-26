"""Offline checks for the single per-result parcel hint."""

import unittest

from tests.test_pickup import google, here, lookup


class DeliveryHint(unittest.TestCase):
    def test_areas_streets_postcodes_and_landmarks(self):
        for name, kind in (
            ("Milton Keynes", "locality"),
            ("MK6 2", "postal_code_prefix"),
            ("MK6 2DE", "postal_code"),
            ("Perran Avenue", "route"),
            ("Peace Pagoda", "tourist_attraction"),
        ):
            with self.subTest(name=name):
                item = google(name, [kind])
                (row,) = lookup([item], query="Flat 3, 10 High Street")["locations"]
                self.assertIs(row["DELIVERY_IS_POSSIBLE"], False)

    def test_numbered_addresses_including_letters(self):
        for number in (27, "21B", "15A", "0", None):
            with self.subTest(number=number):
                place = google(
                    f"{number} Perran Avenue",
                    ["street_address"],
                    route="Perran Avenue",
                    street_number=number,
                )
                (row,) = lookup([place])["locations"]
                self.assertIs(row["DELIVERY_IS_POSSIBLE"], number not in ("0", None))

    def test_same_pin_does_not_transfer_a_tenants_hint_to_the_building(self):
        address = {
            "premise": "Example House",
            "street_number": "300",
            "route": "South Row",
        }
        building = google("Example House", ["premise", "street_address"], **address)
        tenant = google(
            "Example Solicitors", ["lawyer", "establishment"], premise="Example House"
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
        address = {"street_number": "10", "route": "Upper George Street"}
        block = google(
            "Example Court", ["apartment_building", "establishment"], **address
        )
        flat = google("Flat 3", ["subpremise"], 52.01, subpremise="3", **address)
        company = here(
            "Example Ltd", "place", 52.02, address={"building": "Example House"}
        )
        unit_only = google("Flat 3 alone", ["subpremise"], 52.03, subpremise="3")
        rows = lookup([block, flat, unit_only], [company])["locations"]
        self.assertEqual(
            [r["DELIVERY_IS_POSSIBLE"] for r in rows], [False, True, False, True]
        )
        self.assertTrue(all(type(r["DELIVERY_IS_POSSIBLE"]) is bool for r in rows))
