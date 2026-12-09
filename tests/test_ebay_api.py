import os
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest import mock

import requests

import ebay_api


class RetryTest(unittest.TestCase):
    def setUp(self):
        request_patch = mock.patch("ebay_api.requests.request")
        sleep_patch = mock.patch("ebay_api.time.sleep")
        self.request = request_patch.start()
        self.sleep = sleep_patch.start()
        self.addCleanup(request_patch.stop)
        self.addCleanup(sleep_patch.stop)

    def test_returns_last_503_without_sleeping_after_it(self):
        responses = [SimpleNamespace(status_code=503, headers={}) for _ in range(3)]
        self.request.side_effect = responses

        self.assertIs(ebay_api.request_with_retry("GET", ebay_api.BROWSE_URL), responses[-1])
        self.assertEqual(self.request.call_count, 3)
        self.assertEqual(self.sleep.call_args_list, [mock.call(3), mock.call(6)])

    def test_search_retries_401_with_fresh_token(self):
        unauthorized = SimpleNamespace(status_code=401, headers={})
        ok = SimpleNamespace(status_code=200, headers={}, json=lambda: {"itemSummaries": []})
        self.request.side_effect = [unauthorized, ok]

        with mock.patch.dict(ebay_api.TOKEN_CACHE, token="t1"), mock.patch(
            "ebay_api.get_ebay_oauth_token", side_effect=["t1", "t2"]
        ):
            self.assertEqual(ebay_api.search_listings("164"), [])
            self.assertIsNone(ebay_api.TOKEN_CACHE["token"])

        self.assertEqual(self.request.call_count, 2)
        self.assertEqual(self.request.call_args_list[1].kwargs["headers"]["Authorization"], "Bearer t2")

    def test_honors_retry_after_on_429(self):
        self.check_retry_after("2", 2)

    def test_caps_retry_after_on_429(self):
        self.check_retry_after("600", 10)

    def check_retry_after(self, header, expected_wait):
        limited = SimpleNamespace(status_code=429, headers={"Retry-After": header})
        ok = SimpleNamespace(status_code=200, headers={})
        self.request.side_effect = [limited, ok]

        self.assertIs(ebay_api.request_with_retry("GET", ebay_api.BROWSE_URL), ok)
        self.sleep.assert_called_once_with(expected_wait)

    def test_retries_server_errors(self):
        for status in (500, 502, 504):
            with self.subTest(status=status):
                ok = SimpleNamespace(status_code=200, headers={})
                self.request.side_effect = [SimpleNamespace(status_code=status, headers={}), ok]

                self.assertIs(ebay_api.request_with_retry("GET", ebay_api.BROWSE_URL), ok)

    def test_returns_404_immediately(self):
        missing = SimpleNamespace(status_code=404, headers={})
        self.request.side_effect = [missing]

        self.assertIs(ebay_api.request_with_retry("GET", ebay_api.BROWSE_URL), missing)
        self.request.assert_called_once()
        self.sleep.assert_not_called()

    def test_raises_after_three_connection_errors(self):
        self.request.side_effect = [requests.ConnectionError("offline") for _ in range(3)]

        with self.assertRaisesRegex(Exception, "No response from .* after 3 attempts"):
            ebay_api.request_with_retry("GET", ebay_api.BROWSE_URL)

        self.assertEqual(self.request.call_count, 3)
        self.assertEqual(self.sleep.call_args_list, [mock.call(3), mock.call(6)])


class CacheTest(unittest.TestCase):
    def test_search_does_not_cache_results(self):
        ok = SimpleNamespace(status_code=200, headers={}, json=lambda: {"itemSummaries": []})
        with mock.patch("ebay_api.requests.request", return_value=ok) as request, mock.patch(
            "ebay_api.get_ebay_oauth_token", return_value="t"
        ):
            ebay_api.search_listings("164")
            ebay_api.search_listings("164")

        self.assertEqual(request.call_count, 2)

    def test_save_details_cache_drops_stale_entries(self):
        now = time.time()
        entries = {
            "fresh": (now, {"specifics": [], "description": []}),
            "stale": (0, {"specifics": [], "description": []}),
        }
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(
            ebay_api, "DETAILS_CACHE_FILE", os.path.join(tmp, "details_cache.json")
        ), mock.patch.dict(ebay_api.DETAILS_CACHE, entries, clear=True):
            ebay_api.save_details_cache()
            self.assertEqual(set(ebay_api.DETAILS_CACHE), {"fresh"})


class PaginationTest(unittest.TestCase):
    def item(self, item_id, age_days=1):
        return {"legacyItemId": item_id, "itemId": f"v1|{item_id}|0", "title": "Combo",
                "itemCreationDate": (datetime.now(timezone.utc) - timedelta(days=age_days)).isoformat(),
                "price": {"value": "100"}}

    def response(self, items, next_page=False, total=3):
        body = {"itemSummaries": items, "total": total}
        if next_page:
            body["next"] = "https://api.ebay.com/next"
        return SimpleNamespace(status_code=200, json=lambda: body)

    @mock.patch("ebay_api.api_headers", return_value={})
    @mock.patch("ebay_api.request_with_retry")
    def test_all_pages_deduplicate_and_enforce_month(self, request, headers):
        request.side_effect = [self.response([self.item("1"), self.item("2")], True),
                               self.response([self.item("2"), self.item("3", 31)])]
        report = {}
        rows = ebay_api.search_listings("131511", age_hours=720, paginate=True, report=report)
        self.assertEqual([row["item_id"] for row in rows], ["1", "2"])
        self.assertEqual([call.kwargs["params"]["offset"] for call in request.call_args_list], [0, 200])
        self.assertTrue(report["complete"])
        self.assertEqual(report["pages"], 2)
        self.assertIn("itemStartDate:[", request.call_args.kwargs["params"]["filter"])
        self.assertNotIn("..", request.call_args.kwargs["params"]["filter"])

    @mock.patch("ebay_api.api_headers", return_value={})
    @mock.patch("ebay_api.request_with_retry")
    def test_later_failure_keeps_results_and_marks_incomplete(self, request, headers):
        request.side_effect = [self.response([self.item("1")], True), requests.ConnectionError("offline")]
        report = {}
        rows = ebay_api.search_listings("131511", age_hours=720, paginate=True, report=report)
        self.assertEqual(len(rows), 1)
        self.assertFalse(report["complete"])
        self.assertIn("offset 200", report["warnings"][0])

    @mock.patch("ebay_api.api_headers", return_value={})
    @mock.patch("ebay_api.request_with_retry")
    def test_search_cap_is_visible(self, request, headers):
        with mock.patch.object(ebay_api.config, "COMBO_PAGE_SIZE", 200):
            request.side_effect = [self.response([self.item(str(i))], True, 10001) for i in range(50)]
            report = {}
            rows = ebay_api.search_listings("131511", age_hours=720, paginate=True, report=report)
        self.assertEqual(request.call_count, 50)
        self.assertFalse(report["complete"])
        self.assertIn("10,000", report["warnings"][0])

    @mock.patch("ebay_api.api_headers", return_value={})
    @mock.patch("ebay_api.request_with_retry")
    def test_missing_dates_disclosed_and_repeated_page_stops(self, request, headers):
        item = self.item("1")
        item.pop("itemCreationDate")
        request.side_effect = [self.response([item], True), self.response([item], True)]
        report = {}
        rows = ebay_api.search_listings("131511", age_hours=720, paginate=True, report=report)
        self.assertEqual(len(rows), 1)
        self.assertEqual(report["date_unknown"], 1)
        self.assertFalse(report["complete"])
        self.assertIn("repeated", report["warnings"][0])

    @mock.patch("ebay_api.api_headers", return_value={})
    @mock.patch("ebay_api.request_with_retry")
    def test_missing_next_link_cannot_hide_truncated_results(self, request, headers):
        request.return_value = self.response([self.item("1")], total=10001)
        report = {}
        ebay_api.search_listings("131511", age_hours=720, paginate=True, report=report)
        self.assertFalse(report["complete"])
        self.assertIn("reported total", report["warnings"][0])
