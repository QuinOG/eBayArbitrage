"""Route contract: /scanner serves the assembly page, /scanner/advanced keeps the original deal feed."""
import unittest
from unittest import mock

import app

ASSEMBLY_SCRIPT = b"/static/assembly.js"


class ScannerRouteTests(unittest.TestCase):
    def setUp(self):
        self.client = app.app.test_client()
        patches = [mock.patch("app.cached_scan"), mock.patch("app.get_cached_only")]
        self.scan, self.cached_only = [p.start() for p in patches]
        for p in patches:
            self.addCleanup(p.stop)

    def get(self, path):
        response = self.client.get(path)
        self.addCleanup(response.close)
        return response

    def test_scanner_serves_assembly_page(self):
        response = self.get("/scanner")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.mimetype.startswith("text/html"))
        self.assertIn(ASSEMBLY_SCRIPT, response.data)

    def test_scanner_and_assembly_serve_the_same_file(self):
        self.assertEqual(self.get("/scanner").data, self.get("/assembly").data)

    def test_advanced_serves_original_scanner_template(self):
        response = self.get("/scanner/advanced")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Deal scanner | PC Deal Desk", response.text)
        self.assertIn("Scanning eBay", response.text)
        self.assertIn("/static/main.js", response.text)
        self.assertNotIn(ASSEMBLY_SCRIPT, response.data)

    def test_other_pages_unchanged(self):
        for path, text in [("/", "Deal desk"), ("/evaluate", "Evaluate a listing"), ("/inventory", "<html")]:
            response = self.get(path)
            self.assertEqual(response.status_code, 200, path)
            self.assertIn(text, response.text)
            self.assertNotIn(ASSEMBLY_SCRIPT, response.data)

    def test_page_loads_never_scan(self):
        for path in ["/scanner", "/scanner/advanced", "/assembly"]:
            self.get(path)
        self.scan.assert_not_called()
        self.cached_only.assert_not_called()


if __name__ == "__main__":
    unittest.main()
