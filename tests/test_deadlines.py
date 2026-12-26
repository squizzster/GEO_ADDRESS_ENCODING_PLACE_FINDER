"""Exercise both search deadlines without provider calls or real API keys."""

import io
import json
import threading
import time
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

from place_search import SearchError, providers, search
from tests.test_search import MOCK_KEYS


class Deadlines(unittest.TestCase):
    def setUp(self):
        self.release = threading.Event()
        self.workers = set()
        self.delays = {}
        self.replies = {
            "GET": {"items": [{"id": "here", "title": "North"}]},
            "POST": {"places": [{"id": "google", "displayName": {"text": "South"}}]},
        }

    def respond(self, request, timeout):
        self.workers.add(threading.current_thread())
        text = (
            json.loads(request.data)["textQuery"]
            if request.data
            else parse_qs(urlparse(request.full_url).query)["q"][0]
        )
        delay = self.delays.get((request.method, text), 0)
        if delay is None:
            # Simulate a DNS or socket operation that ignores its timeout.
            self.release.wait(3)
            raise TimeoutError("private")
        time.sleep(delay)
        return io.BytesIO(json.dumps(self.replies[request.method]).encode())

    def run_lookup(self, query="place"):
        with patch.object(providers, "urlopen", side_effect=self.respond) as http:
            self.http = http
            start = time.monotonic()
            try:
                return search(query, credentials=MOCK_KEYS, explain=True)
            finally:
                self.elapsed = time.monotonic() - start
                self.release.set()
                for worker in self.workers.copy():
                    worker.join(timeout=1)

    def test_both_fast_do_not_wait_and_keep_google_first(self):
        self.delays["POST", "PLACE"] = 0.03
        result = self.run_lookup()
        self.assertLess(self.elapsed, 0.5)
        self.assertEqual([r["id"] for r in result["before_merge"]], ["google", "here"])
        self.assertFalse(result["warnings"])

    def test_partial_at_600ms_with_no_late_retries(self):
        self.delays["POST", "PLACE"] = None
        self.delays["GET", "PLACE"] = 0.2
        result = self.run_lookup()
        self.assertGreaterEqual(self.elapsed, 0.59)
        self.assertLess(self.elapsed, 0.78)
        self.assertEqual([r["id"] for r in result["locations"]], ["here"])
        self.assertFalse(result["requests"][1]["returned"])
        self.assertIn("google", result["warnings"][0])
        self.assertEqual(self.http.call_count, 2)

    def test_hard_timeout_includes_both_workers_and_all_retries(self):
        self.delays = {("POST", "PLACE"): None, ("GET", "PLACE"): None}
        with self.assertRaises(SearchError) as ctx:
            self.run_lookup()
        self.assertGreaterEqual(self.elapsed, 0.99)
        self.assertLess(self.elapsed, 1.35)
        self.assertEqual(str(ctx.exception).count("request timed out"), 2)
        self.assertEqual(self.http.call_count, 2)

    @patch.object(providers, "PARTIAL_AFTER_MS", 50)
    def test_late_first_match_returns_without_waiting_for_second(self):
        self.delays = {("POST", "PLACE"): 0.13, ("GET", "PLACE"): None}
        result = self.run_lookup()
        self.assertLess(self.elapsed, 0.5)
        self.assertEqual([r["id"] for r in result["locations"]], ["google"])
        self.assertFalse(result["requests"][0]["returned"])

    @patch.object(providers, "PARTIAL_AFTER_MS", 50)
    def test_no_early_cutoff_for_empty_or_malformed_rows(self):
        self.delays["POST", "PLACE"] = 0.13
        for rows in ([], [{"id": "bad", "position": "invalid"}], [{"id": "id-only"}]):
            with self.subTest(rows=rows):
                self.replies["GET"] = {"items": rows}
                result = self.run_lookup()
                self.assertEqual([r["id"] for r in result["locations"]], ["google"])
                self.assertEqual(len(result["warnings"]), int(bool(rows)))

    @patch.object(providers, "PARTIAL_AFTER_MS", 50)
    def test_batch_preserves_late_first_match_for_unrelated_query(self):
        self.delays = {
            ("POST", "A, MK"): 0.11,
            ("GET", "B, MK"): None,
            ("POST", "B, MK"): 0.18,
        }
        result = self.run_lookup({"a": {"text": "a, MK"}, "b": {"text": "b, MK"}})
        self.assertEqual(
            [r["returned"] for r in result["requests"]], [True, False, False, True]
        )
        self.assertLess(self.elapsed, 0.5)
