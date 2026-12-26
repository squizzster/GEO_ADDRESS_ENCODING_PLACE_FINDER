"""Offline checks for request planning, search results and failure handling."""

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlparse

import place_search
from place_search import locations, matching, providers

TRACE = Path(__file__).resolve().parents[1] / "trace"
EXAMPLE = TRACE / "place-search-example.json"
CASE = json.loads(EXAMPLE.read_text(encoding="utf8"))
EXPECTED_LOCATIONS = CASE["expected_after_merge"]
PAIRS = json.loads((TRACE / "matcher-examples.json").read_text(encoding="utf8"))[
    "pairs"
]
MOCK_KEYS = {
    "ADDRESS_SYS_HERE_MAPS_API_KEY": "fake here",
    "ADDRESS_SYS_PLACES_API_KEY": "fake google",
    "ADDRESS_SYS_GOOGLE_REFERER": "https://example.invalid/restricted/",
}


def row(name, text, lat=52.0, code="MK6 1AA"):
    return {
        "id": name,
        "_address": text,
        "lat": lat,
        "lon": 0,
        "post_code": code,
        "_post_code": locations.postcode(code),
        "_short_address": text,
        "_source": [name],
        "_search_ref": ["cmd_line"],
        "_search_string": ["q"],
    }


class SearchExamples(unittest.TestCase):
    @patch("place_search.providers.urlopen")
    def test_example(self, http):
        data = place_search.replay(EXAMPLE, explain=True)
        http.assert_not_called()
        self.assertEqual(data["before_merge"], CASE["expected_before_merge"])
        self.assertEqual(data["locations"], EXPECTED_LOCATIONS)
        self.assertEqual(
            data["decisions"][-1]["reasons"], ["within_49m", "strong_text"]
        )

    def test_wire_inputs(self):
        requests = providers.plan(CASE["input"]["query"])
        self.assertEqual([asdict(r) for r in requests], CASE["expected_requests"])

    def test_five_field_response_preserves_decisions(self):
        fixture = json.loads(EXAMPLE.read_text(encoding="utf8"))
        places = fixture["responses_by_request_index"]["1"]["places"]
        places[0]["plusCode"] = {"globalCode": "test"}
        full = place_search.replay(fixture, explain=True)
        for place in places:
            for key in list(place):
                if key not in providers.FIELDS:
                    del place[key]
        minimal = place_search.replay(fixture, explain=True)
        self.assertEqual(full["decisions"], minimal["decisions"])
        for result in (full, minimal):
            for stage in ("locations", "before_merge"):
                for loc in result[stage]:
                    loc.pop("Z_original_add", None)
                    loc.pop("plus_code", None)
        self.assertEqual(full, minimal)
        extended = providers.plan("test", google_metadata=True)[1]
        self.assertEqual(
            extended.headers["X-Goog-FieldMask"],
            "places.addressComponents,places.displayName,places.formattedAddress,"
            "places.id,places.location,places.plusCode,places.types",
        )

    def test_matcher(self):
        for i, p in enumerate(PAIRS):
            with self.subTest(pair=i):
                a, b = matching.clean(p["existing"]), matching.clean(p["candidate"])
                self.assertEqual([a, b], p["cleaned"])
                two, eight = matching.metrics(a, b, 2), matching.metrics(a, b, 8)
                for width, actual in (("2", two), ("8", eight)):
                    for key, val in actual.items():
                        self.assertAlmostEqual(val, p["metrics"][width][key], places=13)
                score = matching.primary(two)
                second = matching.secondary(two, eight)
                self.assertAlmostEqual(score, p["primary"], places=13)
                self.assertEqual(score > 0.845, p["very_close"])
                self.assertAlmostEqual(second, p["secondary"], places=13)
                self.assertEqual(format(second, ".3f"), p["secondary_3dp"])

    def test_builtin_postcodes(self):
        for outward, inward in (
            ("M1", "1AA"),
            ("M60", "1NW"),
            ("CR2", "6XH"),
            ("DN55", "1PT"),
            ("W1A", "1HQ"),
            ("EC1A", "1BB"),
        ):
            for score, code in enumerate(
                [outward, outward + " " + inward[0], outward + " " + inward], 1
            ):
                self.assertEqual(locations.postcode(code)["score"], score, code)

    def test_postcode_suffix_order(self):
        for code, expected in [
            ("mk6", (1, "mk", "6", "")),
            ("MK61", (1, "MK", "61", "")),
            ("MK6 1", (2, "MK", "6", "1")),
            ("MK61AA", (3, "MK", "6", "1AA")),
            ("EC1A1", (1, "A", "1", "")),
            ("town EC1A 1BB", (3, "EC", "1", "A1BB")),
            ("MK6 1AA ", (0, None, None, None)),
            (None, (0, None, None, None)),
        ]:
            self.assertEqual(tuple(locations.postcode(code).values()), expected, code)

    def test_query_rules(self):
        self.assertEqual(providers.plan(None), [])
        for value in ("", "1"):
            self.assertEqual([r.provider for r in providers.plan(value)], ["here"])
        self.assertEqual(len(providers.plan("a ")), 2)
        self.assertEqual(
            providers.plan("Ab", {"lat": 5})[0].params["at"], "52.042071,-0.758202"
        )
        self.assertEqual(
            providers.plan("Ab", {"lat": 0, "lon": 1}, 0)[0].params,
            {"at": "0,1", "q": "AB", "limit": 0},
        )
        self.assertEqual(providers.compress("St. James, UK"), "JAMES")
        self.assertEqual(providers.compress("N/A 12 - Hill, MK"), "12HILLMK")

    def test_batch_variants(self):
        batch = {"key": {"text": "27, perran", "score": 45}}
        req = providers.plan(batch)
        self.assertEqual(
            [(x.query, x.augmented) for x in req],
            [("27, perran", False)] * 2 + [("27 perran, MK", True)] * 2,
        )
        row = locations.normalize(
            req,
            {3: {"places": [{}, {"id": "only", "displayName": {"text": "Station"}}]}},
            providers.DEFAULT_BIAS,
        )[0]
        self.assertEqual(row["_position"], 1)
        self.assertEqual(row["km_from_bias"], 1000)
        self.assertEqual(row["_search_string"], ["*27 perran, MK"])
        self.assertEqual(row["_search_ref"], ["cmd_line"])
        batch["27PERRANMK"] = {"text": "27 perran, MK"}
        self.assertEqual(len(providers.plan(batch)), 4)
        self.assertFalse(any(r.augmented for r in providers.plan(batch)))

    def test_google_component_order(self):
        data = {
            "id": "test",
            "addressComponents": [
                {"types": [key, "locality"], "longText": value}
                for key, value in [
                    ("postal_town", "Town"),
                    ("administrative_area_level_2", "County"),
                    ("postal_code_prefix", "MK6"),
                    ("postal_code", "MK6 1AA"),
                    ("postal_code", "MK6 1ZZ"),
                ]
            ],
        }
        loc = locations.google(data)
        self.assertEqual(
            (
                loc["post_district"],
                loc["post_town"],
                loc["post_admin_2"],
                loc["post_code"],
            ),
            ("Town", "County", None, "MK6 1ZZ"),
        )
        self.assertEqual(
            locations.expand("St. Johns St, Rd rd"), "Street. Johns Street, Road rd"
        )

    def test_here_facility_and_case(self):
        loc = locations.here(
            {
                "id": "H",
                "title": "Label",
                "address": {
                    "label": "Label",
                    "district": "MK6",
                    "postalCode": "MK6 1AA",
                    "city": "Town",
                },
                "categories": [{"name": "Railway Station"}],
                "resultType": "place",
            }
        )
        locations.addresses(loc)
        self.assertIsNone(loc["post_district"])
        self.assertEqual(loc["types"], ["Railway Station", "place"])
        self.assertEqual(loc["type"], "train_station")
        self.assertEqual(loc["_short_address"], "Town Train Station, MK6 1AA")
        for kind, expected in (("hotel", "Inn"), ("Hotel", "Inn Hotel")):
            hotel = {"post_title": "Inn", "type": kind}
            locations.addresses(hotel)
            self.assertEqual(hotel["post_title"], expected)

    def test_district_prefix_is_literal(self):
        for district in ("MK.", "MK[", "M(K6)"):
            location = locations.here(
                {
                    "id": "H",
                    "address": {
                        "district": district,
                        "city": "Town",
                        "postalCode": "MK6 1AA",
                    },
                }
            )
            self.assertEqual(location["post_district"], district)

    def test_address_cleanup(self):
        loc = {
            "post_title": "Park",
            "post_route": "Parkway",
            "post_district": "Central",
            "post_town": "Town",
            "post_code": "MK6",
        }
        locations.addresses(loc)
        self.assertEqual(loc["_address"], "Parkway, Central, Town, MK6")
        self.assertEqual(loc["_short_address"], "Park, MK6")
        self.assertEqual(loc["_address_no_title"], "Parkway, Central, Town, MK6")


class Merging(unittest.TestCase):
    def test_thresholds(self):
        a, b = row("a", "A"), row("b", "B")
        with (
            patch("place_search.matching.primary", return_value=0.845),
            patch("place_search.matching.secondary", return_value=0.7496),
        ):
            with patch("place_search.matching.distance_m", return_value=149):
                check = matching.compare(a, b)
                self.assertEqual(check["secondary_3dp"], 0.75)
                self.assertEqual(check["reasons"], ["full_postcode_and_overlap"])
                b["post_code"] = "mk6 1aa"
                self.assertFalse(matching.compare(a, b)["merge"])
            b["post_code"] = "MK6 1AA"
            with patch("place_search.matching.distance_m", return_value=150):
                self.assertFalse(matching.compare(a, b)["merge"])
        for d, expected in ((49.99, True), (50.01, False)):
            b["lat"] = 52 + d / 111206.097
            self.assertEqual(matching.compare(a, b)["merge"], expected)

    def test_prefix_only_one_way(self):
        a, b = row("a", "Main Road"), row("b", "Main", 51)
        self.assertTrue(matching.compare(a, b)["merge"])
        self.assertFalse(matching.compare(b, a)["merge"])
        self.assertFalse(matching.compare(a, row("c", "", 51))["merge"])
        self.assertFalse(matching.compare(row("a", ""), row("c", "", 51))["merge"])

    def test_first_wins(self):
        rows = [row("a", "A"), row("b", "B", 52.00081), row("c", "C", 52.000435)]
        self.assertEqual([x["_count"] for x in matching.merge(rows)], [2, 1])

    def test_repeated_ids_and_distance_only_match(self):
        a, b, c = row("a", "A", code="MK6"), row("b", "B"), row("c", "C", code="MK6 1")
        kept = matching.merge([a, b, b, a, c])[0]
        self.assertEqual(kept["_count"], 5)
        self.assertEqual(kept["_source"], ["a", "b", "c"])
        self.assertEqual(kept["_other_addr"], ["B", "C"])
        self.assertEqual(kept["_address"], "A")
        self.assertEqual(kept["post_code"], "MK6")


@patch.dict(os.environ, {}, clear=True)
class BiasSettings(unittest.TestCase):
    def test_environment_sets_both_providers_and_distances(self):
        os.environ.update(ADDRESS_SYS_BIAS_LAT="51.5", ADDRESS_SYS_BIAS_LNG="-0.125")
        # Exercise a library call with independently supplied credentials.
        response = {"items": [{"id": "here", "position": {"lat": 51.5, "lng": -0.125}}]}
        with patch("place_search.execute", return_value=({0: response, 1: {}}, [])):
            result = place_search.search("station", credentials=MOCK_KEYS, explain=True)
        self.assertEqual(result["bias"], {"lat": 51.5, "lon": -0.125})
        self.assertEqual(result["locations"][0]["km_from_bias"], 0)
        here, google = result["requests"]
        self.assertEqual(here["parameters"]["at"], "51.5,-0.125")
        self.assertEqual(
            google["parameters"]["locationBias"]["circle"]["center"],
            {"latitude": 51.5, "longitude": -0.125},
        )

    def test_preview_and_batch_use_configured_pair_including_zero(self):
        os.environ.update(ADDRESS_SYS_BIAS_LAT="0", ADDRESS_SYS_BIAS_LNG="0")
        plan = place_search.search({"a": {"text": "station"}}, dry_run=True)
        self.assertEqual(len(plan["requests"]), 4)
        for request in plan["requests"]:
            params = request["parameters"]
            if request["provider"] == "here":
                self.assertEqual(params["at"], "0,0")
            else:
                self.assertEqual(
                    params["locationBias"]["circle"]["center"],
                    {"latitude": 0, "longitude": 0},
                )

    def test_file_environment_and_explicit_precedence(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / ".env"
            path.write_text(
                "ADDRESS_SYS_BIAS_LAT=40\nADDRESS_SYS_BIAS_LNG=-3\n", encoding="utf-8"
            )

            def centre(**kwargs):
                preview = place_search.search(
                    "test", dry_run=True, credentials=providers.settings(path), **kwargs
                )
                return preview["requests"][0]["parameters"]["at"]

            self.assertEqual(centre(), "40,-3")
            os.environ.update(ADDRESS_SYS_BIAS_LAT="-1", ADDRESS_SYS_BIAS_LNG="2")
            self.assertEqual(centre(), "-1,2")
            self.assertEqual(centre(bias={"lat": 0, "lon": -180}), "0,-180")

    @patch("place_search.execute")
    def test_bad_pair_fails_before_network_and_explicit_bias_overrides(self, execute):
        for lat, lng in (
            ("51", None),
            (None, "0"),
            ("NaN", "0"),
            ("91", "0"),
            ("0", "-181"),
            ("bad", "1"),
            ("0", "inf"),
        ):
            with self.subTest(lat=lat, lng=lng):
                os.environ.clear()
                if lat is not None:
                    os.environ["ADDRESS_SYS_BIAS_LAT"] = lat
                if lng is not None:
                    os.environ["ADDRESS_SYS_BIAS_LNG"] = lng
                with self.assertRaisesRegex(ValueError, "ADDRESS_SYS_BIAS"):
                    place_search.search("station", credentials=MOCK_KEYS)
                preview = place_search.search(
                    "station", bias={"lat": 3, "lon": 4}, dry_run=True
                )
                self.assertEqual(preview["requests"][0]["parameters"]["at"], "3,4")
        execute.assert_not_called()

    def test_unconfigured_default_and_fixed_replay(self):
        preview = place_search.search("station", dry_run=True)
        self.assertEqual(
            preview["requests"][0]["parameters"]["at"], "52.042071,-0.758202"
        )
        os.environ.update(ADDRESS_SYS_BIAS_LAT="1", ADDRESS_SYS_BIAS_LNG="2")
        self.assertEqual(
            place_search.replay(EXAMPLE, explain=True)["bias"], providers.DEFAULT_BIAS
        )


class Transport(unittest.TestCase):
    @patch("place_search.providers.urlopen")
    def test_dry_run(self, http):
        result = place_search.search(
            {"k": {"text": "test"}}, credentials=MOCK_KEYS, dry_run=True
        )
        http.assert_not_called()
        self.assertEqual(result["planned_calls"], {"here": 2, "google": 2})
        self.assertEqual(result["partial_after_ms"], 600)
        self.assertEqual(result["timeout_ms"], 1000)
        self.assertEqual(
            len(result["requests"][1]["headers"]["X-Goog-FieldMask"].split(",")), 5
        )
        for secret in MOCK_KEYS.values():
            self.assertNotIn(secret, json.dumps(result))

    @patch.dict(os.environ, {}, clear=True)
    @patch("place_search.providers.urlopen")
    def test_both(self, http):
        def respond(req, timeout):
            self.assertGreater(timeout, 0)
            self.assertLessEqual(timeout, 1)
            url = urlparse(req.full_url)
            if req.method == "GET":
                self.assertEqual(parse_qs(url.query)["apiKey"], ["fake here"])
                return io.BytesIO(
                    json.dumps(CASE["responses_by_request_index"]["0"]).encode()
                )
            self.assertEqual(req.get_header("X-goog-api-key"), "fake google")
            self.assertEqual(
                req.get_header("Referer"), MOCK_KEYS["ADDRESS_SYS_GOOGLE_REFERER"]
            )
            payload = json.loads(req.data)
            self.assertEqual(payload["pageSize"], 2)
            self.assertNotIn("maxResultCount", payload)
            self.assertEqual(payload["regionCode"], "uk")
            return io.BytesIO(
                json.dumps(CASE["responses_by_request_index"]["1"]).encode()
            )

        http.side_effect = respond
        result = place_search.search("27 perran ", credentials=MOCK_KEYS, explain=True)
        self.assertEqual(result["locations"], EXPECTED_LOCATIONS)
        self.assertEqual(http.call_count, 2)
        for value in MOCK_KEYS.values():
            self.assertNotIn(value, json.dumps(result))

    @patch("place_search.providers.urlopen")
    def test_referer_suffix_and_region_override(self, http):
        http.return_value = io.BytesIO(b"{}")
        keys = {
            **MOCK_KEYS,
            "ADDRESS_SYS_GOOGLE_REFERER": "example-suffix",
            "ADDRESS_SYS_GOOGLE_REFERER_BASE": "https://example.invalid/app/",
        }
        result = place_search.search(
            "station",
            provider="google",
            google_region="GB",
            credentials=keys,
            explain=True,
        )
        request = http.call_args.args[0]
        self.assertEqual(
            request.get_header("Referer"), "https://example.invalid/app/example-suffix"
        )
        self.assertEqual(json.loads(request.data)["regionCode"], "GB")
        self.assertNotIn("example-suffix", json.dumps(result))
        self.assertNotIn("example.invalid", json.dumps(result))

    @patch("place_search.providers.urlopen")
    def test_incomplete_referer_is_isolated(self, http):
        keys = {**MOCK_KEYS, "ADDRESS_SYS_GOOGLE_REFERER": "private-suffix"}
        http.return_value = io.BytesIO(b'{"items":[{"id":"H","title":"Shop"}]}')
        result = place_search.search("shop", credentials=keys)
        http.assert_called_once()
        self.assertEqual(result["locations"][0]["id"], "H")
        self.assertIn("ADDRESS_SYS_GOOGLE_REFERER_BASE", result["warnings"][0])
        self.assertNotIn("private-suffix", json.dumps(result))

    @patch("place_search.providers.urlopen")
    def test_partial_and_retry(self, http):
        def respond(req, timeout):
            if req.method == "GET":
                raise HTTPError(req.full_url, 503, "fake here", {}, io.BytesIO())
            return io.BytesIO(b'{"places":[{"id":"p","displayName":{"text":"Shop"}}]}')

        http.side_effect = respond
        result = place_search.search("place", credentials=MOCK_KEYS)
        self.assertEqual(http.call_count, 4)
        self.assertEqual(result["locations"][0]["id"], "p")
        self.assertEqual(result["warnings"], ["here request 0 failed (HTTP 503)"])

    @patch("place_search.providers.urlopen")
    def test_credentials_and_errors(self, http):
        with self.assertRaises(place_search.SearchError):
            place_search.search("place", credentials={})
        http.assert_not_called()
        http.side_effect = HTTPError(
            "https://example.invalid/secret", 403, "secret", {}, io.BytesIO()
        )
        with self.assertRaises(place_search.SearchError) as ctx:
            place_search.search("place", provider="here", credentials=MOCK_KEYS)
        self.assertEqual(str(ctx.exception), "here request 0 failed (HTTP 403)")
        self.assertEqual(http.call_count, 1)

    @patch.dict(os.environ, {"ADDRESS_SYS_HERE_MAPS_API_KEY": "env"}, clear=True)
    def test_settings(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / ".env"
            path.write_text(
                "ADDRESS_SYS_HERE_MAPS_API_KEY=file\nADDRESS_SYS_PLACES_API_KEY='abc'\nIGNORE=123\n",
                encoding="utf-8",
            )
            self.assertEqual(
                providers.settings(path),
                {
                    "ADDRESS_SYS_HERE_MAPS_API_KEY": "env",
                    "ADDRESS_SYS_PLACES_API_KEY": "abc",
                },
            )


@patch("place_search.providers.urlopen")
class Redundancy(unittest.TestCase):
    def test_transport_exception_cannot_discard_good_results(self, http):
        def respond(req, timeout):
            if req.method == "GET":
                raise RuntimeError("private request details")
            return io.BytesIO(
                b'{"places":[{"id":"ok","displayName":{"text":"Station"}}]}'
            )

        http.side_effect = respond
        result = place_search.search("station", credentials=MOCK_KEYS)
        self.assertEqual(result["locations"][0]["id"], "ok")
        self.assertIn("here request 0 failed", result["warnings"][0])
        self.assertNotIn("private", json.dumps(result))
        http.side_effect = RuntimeError("private request details")
        with self.assertRaises(place_search.SearchError) as ctx:
            place_search.search("station", credentials=MOCK_KEYS)
        self.assertNotIn("private", str(ctx.exception))

    def test_bad_rows_do_not_hide_valid_neighbours(self, http):
        here = {
            "items": [
                {
                    "id": "bad_lat",
                    "title": "Invalid",
                    "position": {"lat": 92, "lng": 0},
                },
                {
                    "id": "bad_lon",
                    "title": "Invalid",
                    "position": {"lng": float("inf")},
                },
                {"id": "bad_code", "address": {"postalCode": ["MK6"]}},
                {"id": "  ", "title": "Blank ID"},
                {"id": True, "title": "Boolean ID"},
                {"id": "empty"},
                {"id": "h", "title": "Station"},
            ],
            "places": 3,
        }
        google = {
            "places": [
                {"id": "bad_types", "types": "not a list"},
                {"id": "g", "displayName": {"text": "Museum"}},
            ],
            "items": [{"id": "wrong", "title": "Unexpected"}],
        }
        http.side_effect = lambda req, timeout: io.BytesIO(
            json.dumps(here if req.method == "GET" else google).encode()
        )
        result = place_search.search("test", credentials=MOCK_KEYS, explain=True)
        self.assertEqual([r["id"] for r in result["locations"]], ["g", "h"])
        self.assertEqual([r["_count"] for r in result["locations"]], [1, 1])
        self.assertEqual(len(result["warnings"]), 7)
        json.dumps(result, allow_nan=False)

    @patch("place_search.providers.Thread.start", side_effect=RuntimeError("busy"))
    def test_worker_unavailable(self, _start, http):
        with self.assertRaisesRegex(place_search.SearchError, "start a search worker"):
            place_search.search("station", credentials=MOCK_KEYS)
        http.assert_not_called()

    def test_each_provider_can_fail(self, http):
        for failed in ("google", "here"):
            for failure in (
                "403",
                "timeout",
                "invalid_json",
                "bad_array",
                "bad_row",
                "empty",
            ):
                with self.subTest(provider=failed, failure=failure):

                    def respond(req, timeout, failed=failed, failure=failure):
                        provider = "google" if req.method == "POST" else "here"
                        key = "places" if provider == "google" else "items"
                        if provider != failed:
                            good = (
                                {"title": "Shop"}
                                if provider == "here"
                                else {"displayName": {"text": "Shop"}}
                            )
                            return io.BytesIO(
                                json.dumps({key: [{"id": provider, **good}]}).encode()
                            )
                        if failure == "403":
                            raise HTTPError(
                                req.full_url, 403, "private", {}, io.BytesIO()
                            )
                        if failure == "timeout":
                            raise TimeoutError("private")
                        if failure == "invalid_json":
                            return io.BytesIO(b"invalid")
                        broken = {
                            "bad_array": "private",
                            "bad_row": [
                                {"id": "bad", "position": "oops", "location": "oops"}
                            ],
                            "empty": [],
                        }
                        return io.BytesIO(json.dumps({key: broken[failure]}).encode())

                    http.reset_mock()
                    http.side_effect = respond
                    result = place_search.search("place", credentials=MOCK_KEYS)
                    self.assertEqual(http.call_count, 4 if failure == "timeout" else 2)
                    self.assertEqual(len(result["locations"]), 1)
                    self.assertEqual(
                        result["locations"][0]["id"],
                        "google" if failed == "here" else "here",
                    )
                    self.assertEqual(
                        len(result["warnings"]), 0 if failure == "empty" else 1
                    )
                    self.assertNotIn("private", json.dumps(result))

    def test_both_offline(self, http):
        http.side_effect = TimeoutError()
        with self.assertRaises(place_search.SearchError) as ctx:
            place_search.search("place", credentials=MOCK_KEYS)
        self.assertIn("google", str(ctx.exception))
        self.assertIn("here", str(ctx.exception))
        self.assertEqual(http.call_count, 6)

    def test_both_empty(self, http):
        http.side_effect = lambda *a, **kw: io.BytesIO(b"{}")
        result = place_search.search("place", credentials=MOCK_KEYS)
        self.assertEqual(result, {"locations": [], "warnings": []})

    def test_auto_with_one_key(self, http):
        http.return_value = io.BytesIO(b'{"items":[{"id":"H","title":"Shop"}]}')
        result = place_search.search(
            "place", credentials={"ADDRESS_SYS_HERE_MAPS_API_KEY": "fake"}
        )
        self.assertEqual(http.call_count, 1)
        self.assertEqual(result["locations"][0]["id"], "H")
        self.assertEqual(result["warnings"], ["Only here is configured"])


class InvalidInput(unittest.TestCase):
    def test_cli_handles_restricted_output_and_deep_json(self):
        fixture = {
            "input": {"query": "test"},
            "responses_by_request_index": {
                "0": {"items": [{"id": "h", "title": "Café"}]}
            },
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "replay.json"
            command = [
                sys.executable,
                str(TRACE.parent / "find_a_place.py"),
                "--replay",
                str(path),
            ]
            path.write_text(json.dumps(fixture), encoding="utf-8")
            result = subprocess.run(
                command,
                env={**os.environ, "PYTHONIOENCODING": "ascii"},
                capture_output=True,
                check=True,
            )
            self.assertEqual(
                json.loads(result.stdout.decode("ascii"))[0]["post_title"], "Café"
            )
            path.write_text("[" * 2000 + "]" * 2000, encoding="utf-8")
            error = subprocess.run(command, capture_output=True, check=False)
            self.assertEqual(error.returncode, 1)
            # JSON depth limits vary. A parser that accepts this nested list
            # still rejects it as a replay because the root must be an object.
            self.assertIn(
                error.stderr.strip(),
                (
                    b"Search failed: Replay JSON is nested too deeply",
                    b"Search failed: Replay requires an input object",
                ),
            )
            self.assertNotIn(b"Traceback", error.stderr)

    @patch("place_search.json.loads", side_effect=RecursionError)
    def test_replay_reports_json_depth_error(self, loads):
        with self.assertRaisesRegex(ValueError, "nested too deeply"):
            place_search.replay(EXAMPLE)
        loads.assert_called_once()

    @patch("place_search.providers.urlopen")
    def test_bad_replay_is_rejected_before_search(self, http):
        for data in (
            {},
            {"input": {}},
            {"input": {"query": "test"}, "responses_by_request_index": []},
            {"input": {"query": "test", "search_bias": {"lat": 10**400, "lon": 0}}},
            *(
                {"input": {"query": "test"}, "responses_by_request_index": responses}
                for responses in (
                    {"00": {}},
                    {"0": {}, 0: {}},
                    {"2": {}},
                    {"0": 1},
                    {"1": {"places": "invalid"}},
                )
            ),
        ):
            with self.subTest(data=data), self.assertRaises((TypeError, ValueError)):
                place_search.replay(data)
        http.assert_not_called()

    @patch("place_search.providers.urlopen")
    def test_invalid_limit_never_reaches_provider(self, http):
        for value in (-1, 2.5, True):
            with self.subTest(limit=value), self.assertRaises(ValueError):
                place_search.search("test", limit=value, credentials=MOCK_KEYS)
        http.assert_not_called()
