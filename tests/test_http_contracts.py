"""HTTP money, trust boundaries, error recovery and shared-scan contracts."""
from concurrent.futures import ThreadPoolExecutor
import threading
import unittest
from unittest import mock

import app


class HttpContractsTest(unittest.TestCase):
    def setUp(self):
        self.client = app.app.test_client()
        patch = mock.patch.dict(app.SCAN_CACHE, at=0, result=None, clear=True)
        patch.start()
        self.addCleanup(patch.stop)

    def test_money_rejects_booleans_in_both_intake_routes(self):
        for route in ("/api/evaluate", "/api/desk/analyze"):
            for field in ("price", "shipping"):
                response = self.client.post(route, json={"title": "RTX 3060 12GB", "price": 100, field: True})
                with self.subTest(route=route, field=field):
                    self.assertEqual(response.status_code, 400)
                    self.assertIn("error", response.get_json())

    def test_manual_desk_unknown_shipping_remains_unknown(self):
        for shipping in (None, "", 0):
            response = self.client.post("/api/desk/analyze", json={"kind": "gpu", "title": "RTX 3060 12GB", "price": 100, "shipping": shipping})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.get_json()["shipping_unknown"], shipping in (None, ""))

    def test_evaluate_has_the_same_text_boundaries_as_desk(self):
        for extra in ({"title": "x" * 501}, {"description": "x" * 30001},
                      {"specifics": ["x" * 1001]}, {"specifics": [None]}, {"specifics": ["x"] * 201}):
            with self.subTest(extra=str(extra)[:70]):
                response = self.client.post("/api/evaluate", json={"title": "RTX 3060 12GB", "price": 100, **extra})
                self.assertEqual(response.status_code, 400)

    def test_api_does_not_return_dependency_secrets(self):
        with mock.patch("app.get_item", side_effect=RuntimeError("synthetic-secret-DO-NOT-RETURN")), mock.patch.object(app.app.logger, "exception"):
            for route in ("/api/evaluate", "/api/desk/analyze"):
                response = self.client.post(route, json={"link": "123456789012"})
                self.assertEqual(response.status_code, 502)
                self.assertNotIn("synthetic-secret", response.text)

    def test_two_concurrent_browser_requests_share_one_scan(self):
        entered, release = threading.Event(), threading.Event()
        def scan(reports):
            entered.set()
            if not release.wait(3):
                raise AssertionError("Test failed to release scan")
            return [], []
        def request():
            with app.app.test_client() as client:
                return client.get("/api/deals").get_json()
        with mock.patch("app.scan_all", side_effect=scan) as scanner, ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(request)
            try:
                self.assertTrue(entered.wait(3))
                second = pool.submit(request)
            finally:
                release.set()
            a, b = first.result(timeout=3), second.result(timeout=3)
        self.assertEqual(scanner.call_count, 1)
        self.assertEqual(a["scanned_at"], b["scanned_at"])

    def test_cache_expiry_boundary_refreshes(self):
        with mock.patch("app.scan_all", return_value=([], [])) as scan, mock.patch("app.time.time", return_value=1000):
            self.client.get("/api/deals")
            with mock.patch("app.time.time", return_value=1000 + app.config.SCAN_CACHE_SECONDS - .01):
                self.client.get("/api/deals")
            self.assertEqual(scan.call_count, 1)
            with mock.patch("app.time.time", return_value=1000 + app.config.SCAN_CACHE_SECONDS):
                self.client.get("/api/deals")
            self.assertEqual(scan.call_count, 2)
