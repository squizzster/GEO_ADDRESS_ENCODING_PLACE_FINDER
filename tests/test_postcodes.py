"""Offline postcode transfer checks, including confusingly similar addresses."""

import unittest
from copy import deepcopy
from unittest.mock import patch

from place_search import locations, matching


def place(key, code, *, road="Perran Avenue", number=None, title=None):
    row = {
        "id": key,
        "_position": 1,
        "_source": [key],
        "_search_string": ["perran"],
        "_search_ref": ["cmd_line"],
        "lat": 52.035,
        "lon": -0.745,
        "post_title": title,
        "post_street_no": number,
        "post_route": road,
        "post_district": "Fishermead",
        "post_town": "Milton Keynes",
        "post_country": "United Kingdom",
        "post_code": code,
        "_post_code": locations.postcode(code),
    }
    locations.addresses(row)
    return row


class PostcodeEnrichment(unittest.TestCase):
    def test_perran_sector_updates_all_views_without_changing_the_inputs(self):
        a, b = place("google", None), place("here", "MK6 2")
        del a["post_code"]  # Google can omit the key entirely.
        b["lat"] += 0.00004
        before = deepcopy([a, b])
        trace = []
        (result,) = matching.merge([a, b], trace=trace)
        self.assertEqual(before, [a, b])
        self.assertEqual(trace[-1]["metres"], 4)
        self.assertAlmostEqual(trace[-1]["postcode_similarity"], 0.935939, places=6)
        self.assertEqual(trace[-1]["postcode_action"], "updated")
        self.assertEqual(result["post_code"], "MK6 2")
        self.assertEqual(
            result["_post_code"],
            {"score": 2, "part_1": "MK", "part_2": "6", "part_3": "2"},
        )
        for field in ("_short_address", "_address_no_title", "_address"):
            self.assertEqual(result[field], b[field])
        self.assertEqual(result["_source"], ["google", "here"])
        self.assertEqual(result["_count"], 2)
        for field in ("id", "lat", "lon", "_position"):
            self.assertEqual(result[field], a[field])

    def test_inclusive_unrounded_threshold_is_separate_from_grouping(self):
        for similarity, allowed in [
            (0.89, False),
            (0.8999999, False),
            (0.90, True),
            (0.91, True),
        ]:
            with self.subTest(similarity=similarity):
                a, b = place("a", "MK6"), place("b", "MK6 2")
                trace = []
                with patch.object(matching, "primary", return_value=similarity):
                    (result,) = matching.merge([a, b], trace=trace)
                self.assertEqual(result["_count"], 2)
                self.assertIn("strong_text", trace[-1]["reasons"])
                self.assertEqual(
                    trace[-1]["postcode_action"],
                    "updated" if allowed else "below_threshold",
                )
                for field in (
                    "post_code",
                    "_post_code",
                    "_address",
                    "_short_address",
                    "_address_no_title",
                ):
                    self.assertEqual(result[field], (b if allowed else a)[field])

    def test_high_similarity_cannot_override_a_conflict(self):
        for original, candidate, reason in [
            (
                place("a", "MK6"),
                place("b", "MK6 2", road="Penryn Avenue"),
                "different_streets",
            ),
            (
                place("a", "MK6 2", number=1),
                place("b", "MK6 2DA", number="2"),
                "different_house_numbers",
            ),
            (place("a", "MK6 1"), place("b", "MK6 2DE"), "different_postcodes"),
        ]:
            with self.subTest(reason=reason):
                trace = []
                (result,) = matching.merge([original, candidate], trace=trace)
                self.assertGreaterEqual(trace[-1]["primary"], 0.90)
                self.assertEqual(trace[-1]["postcode_action"], reason)
                for field in (
                    "post_code",
                    "_post_code",
                    "post_street_no",
                    "_address",
                    "_address_no_title",
                    "_short_address",
                ):
                    self.assertEqual(result[field], original[field])

    def test_district_boundaries_and_unparseable_values(self):
        for old, new in [
            ("MK6", "MK60 2AA"),
            ("EC1A", "EC1B 1BB"),
            ("MK6", "MK7 2"),
            ("MK6", "prefix MK6 2DE"),
            ("unknown", "MK6 2DE"),
        ]:
            with (
                self.subTest(old=old, new=new),
                patch.object(matching, "primary", return_value=0.99),
            ):
                (result,) = matching.merge([place("a", old), place("b", new)])
                self.assertEqual(result["post_code"], old)

    def test_preserves_first_identity_and_normalizes_road_for_comparison_only(self):
        a = place("a", "mk6 2", number=27, title="Example Shop")
        b = place("b", "MK6 2DE", number="27", road="PERRAN AVE.", title="Example Shop")
        with patch.object(matching, "primary", return_value=0.90):
            (result,) = matching.merge([a, b])
        self.assertEqual(result["post_code"], "MK6 2DE")
        self.assertEqual(result["post_route"], "Perran Avenue")
        self.assertEqual(result["post_street_no"], 27)
        self.assertEqual(result["_short_address"], "Example Shop, MK6 2DE")
        self.assertNotIn("Example Shop", result["_address_no_title"])
        self.assertIn("27 Perran Avenue", result["_address"])

    def test_progressive_enrichment_never_downgrades_or_overwrites_full_postcode(self):
        codes = [None, "MK6", "MK6 2", "MK6 2DE", "MK6 2", "MK6 2DF"]
        rows = [place(str(i), code, number="27") for i, code in enumerate(codes)]
        trace = []
        (result,) = matching.merge(rows, trace=trace)
        self.assertEqual(result["_count"], len(codes))
        self.assertEqual(result["post_code"], "MK6 2DE")
        self.assertEqual(result["_post_code"]["score"], 3)
        self.assertEqual(result["_address"], rows[3]["_address"])
        self.assertEqual(
            [d["postcode_action"] for d in trace[1:]],
            ["updated"] * 3 + ["no_improvement"] * 2,
        )

    def test_rejected_donor_cannot_lend_its_similarity_to_a_later_candidate(self):
        a = place("a", None)
        b = place("b", "MK6 2", title="Different Place")
        c = place("c", "MK6 2DE", title="Different Place")
        c["lat"] += 0.003  # Only the original text grouping can match C.
        trace = []
        (result,) = matching.merge([a, b, c], trace=trace)
        self.assertEqual(result["_count"], 3)
        self.assertGreater(trace[-1]["primary"], 0.90)
        self.assertLess(trace[-1]["postcode_similarity"], 0.90)
        self.assertIsNone(result["post_code"])
        self.assertEqual(result["_address"], a["_address"])
