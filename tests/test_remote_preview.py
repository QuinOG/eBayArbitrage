import base64
import unittest

from werkzeug.test import Client
from werkzeug.wrappers import Response

from serve_remote import PrivatePreview


class RemotePreviewTest(unittest.TestCase):
    def setUp(self):
        self.calls = []

        def application(environ, start_response):
            self.calls.append(environ["PATH_INFO"])
            return Response("private content", headers={"Cache-Control": "public, max-age=3600"})(environ, start_response)

        self.client = Client(PrivatePreview(application, "tester", "a-long-test-password"), Response)

    def auth(self, username="tester", password="a-long-test-password"):
        encoded = base64.b64encode(f"{username}:{password}".encode()).decode()
        return {"Authorization": "Basic " + encoded}

    def test_every_route_is_protected_before_app_runs(self):
        for path in ["/", "/scanner", "/scanner/advanced", "/static/desk.js", "/api/deals", "/api/desk/analyze"]:
            response = self.client.get(path)
            self.assertEqual(response.status_code, 401)
            self.assertIn("Basic", response.headers["WWW-Authenticate"])
            self.assertEqual(response.headers["Cache-Control"], "private, no-store")
        self.assertEqual(self.calls, [])

    def test_bad_credentials_and_malformed_headers_fail_closed(self):
        for headers in [self.auth(password="wrong"), self.auth(username="other"),
                        {"Authorization": "Basic !!!"}, {"Authorization": "Bearer token"}]:
            response = self.client.get("/", headers=headers)
            self.assertEqual(response.status_code, 401)
        self.assertEqual(self.calls, [])

    def test_authenticated_page_and_api_reach_app_without_public_caching(self):
        for path in ["/", "/api/deals"]:
            response = self.client.get(path, headers=self.auth())
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.text, "private content")
            self.assertEqual(response.headers.getlist("Cache-Control"), ["private, no-store"])
        self.assertEqual(self.calls, ["/", "/api/deals"])

    def test_cross_site_browser_cannot_trigger_authenticated_api(self):
        response = self.client.get("/api/deals", headers={**self.auth(), "Sec-Fetch-Site": "cross-site"})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.calls, [])

    def test_credentials_cannot_be_empty(self):
        for user, password in [("", "password"), ("tester", ""), (None, "password"), ("a:b", "password")]:
            with self.assertRaises(ValueError):
                PrivatePreview(None, user, password)
