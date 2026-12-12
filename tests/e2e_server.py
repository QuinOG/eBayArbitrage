"""Loopback server for the Playwright suite.

Runs the real Flask app, extractors and calculations against a fake eBay HTTP server.
Nothing here reads .env credentials, calls api.ebay.com, or writes inside the repository.

    python tests/e2e_server.py            # app on 127.0.0.1:5012 (E2E_PORT overrides)
"""

import html
import json
import os
import sys
import tempfile
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURES = os.path.join(ROOT, "tests", "fixtures")
sys.path.insert(0, ROOT)

# Fake credentials win over .env because load_dotenv() never overrides existing variables.
os.environ["EBAY_CLIENT_ID"] = "e2e-client"
os.environ["EBAY_CLIENT_SECRET"] = "e2e-secret"
os.environ["PYTHON_DOTENV_DISABLED"] = "1"
os.environ.pop("FLASK_DEBUG", None)

# Synthetic resale values. Changes to the production CSV must not change test outcomes.
PRICE_OVERRIDES = {
    ("cpu", "Ryzen 7 5800X3D"): 300.0,
    ("mobo", "ASUS X570-E GAMING"): 200.0,
    ("ram", "DDR4 Desktop 64GB (2x32GB) 3600"): 100.0,
    ("gpu", "RTX 3090 Ti"): 1500.0,
    ("gpu", "RTX 3060 12GB"): 250.0,
    ("cpu", "Ryzen 5 3600"): 70.0,
    ("mobo", "MSI B450 TOMAHAWK MAX"): 80.0,
    ("ram", "DDR4 Desktop 16GB (2x8GB) 3200"): 40.0,
}

with open(os.path.join(FIXTURES, "history_combo.json"), encoding="utf-8") as f:
    COMBO = json.load(f)

GPU_ITEM = {
    "item_id": "226000000001",
    "title": "MSI GeForce RTX 3060 Ventus 2X 12GB GDDR6 Graphics Card",
    "price": 220.0,
    "shipping": None,  # eBay sometimes returns no shipping cost
    "condition": "Used",
    "description": ["Pulled from a working PC. 12GB GDDR6. Tested in Unigine Heaven, no artifacts."],
    "specifics": ["Chipset/GPU Model: NVIDIA GeForce RTX 3060", "Memory Size: 12 GB"],
    "listing_url": "https://www.ebay.com/itm/226000000001",
}

CALLS = []  # (method, path, query) seen by the fake eBay, for the call-log endpoint
CALLS_LOCK = threading.Lock()


def item_json(item, created):
    """A fixture listing in the Browse API's item shape."""
    body = {
        "itemId": f"v1|{item['item_id']}|0",
        "legacyItemId": item["item_id"],
        "title": item["title"],
        "price": {"value": f"{item['price']:.2f}", "currency": "USD"},
        "condition": item["condition"],
        "itemWebUrl": item["listing_url"],
        "itemCreationDate": created,
        "localizedAspects": [{"name": line.split(": ", 1)[0], "value": line.split(": ", 1)[1]}
                             for line in item["specifics"]],
        "description": "".join(f"<p>{html.escape(line)}</p>" for line in item["description"]),
    }
    if item["shipping"] is not None:
        body["shippingOptions"] = [{"shippingCost": {"value": f"{item['shipping']:.2f}", "currency": "USD"}}]
    return body


class FakeEbay(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, status, body):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        url = urlsplit(self.path)
        with CALLS_LOCK:
            CALLS.append(("POST", url.path, ""))
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if url.path == "/identity/v1/oauth2/token" and self.headers.get("Authorization", "").startswith("Basic "):
            return self.send(200, {"access_token": "e2e-token", "expires_in": 7200})
        return self.send(401, {"errors": [{"message": "bad token request"}]})

    def do_GET(self):
        url = urlsplit(self.path)
        query = parse_qs(url.query)
        with CALLS_LOCK:
            CALLS.append(("GET", url.path, url.query))
        if self.headers.get("Authorization") != "Bearer e2e-token":
            return self.send(401, {"errors": [{"message": "missing token"}]})
        created = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(timespec="milliseconds")
        created = created.replace("+00:00", "Z")
        if url.path == "/buy/browse/v1/item_summary/search":
            category = query.get("category_ids", [""])[0]
            items = {"131511": [COMBO], "27386": [GPU_ITEM]}.get(category, [])
            summaries = [item_json(i, created) for i in items]
            for s in summaries:  # search results carry no description or aspects
                s.pop("description"), s.pop("localizedAspects")
            return self.send(200, {"total": len(summaries), "itemSummaries": summaries})
        if url.path == "/buy/browse/v1/item/get_item_by_legacy_id":
            wanted = query.get("legacy_item_id", [""])[0]
            for item in (COMBO, GPU_ITEM):
                if item["item_id"] == wanted:
                    return self.send(200, item_json(item, created))
            return self.send(404, {"errors": [{"errorId": 11001, "message": "not found"}]})
        return self.send(404, {"errors": [{"message": "unknown path"}]})


def main():
    fake = ThreadingHTTPServer(("127.0.0.1", 0), FakeEbay)
    threading.Thread(target=fake.serve_forever, daemon=True).start()
    fake_base = f"http://127.0.0.1:{fake.server_address[1]}"

    import requests

    import ebay_api
    import prices

    ebay_api.TOKEN_URL = fake_base + "/identity/v1/oauth2/token"
    ebay_api.BROWSE_URL = fake_base + "/buy/browse/v1/item_summary/search"
    ebay_api.ITEM_URL = fake_base + "/buy/browse/v1/item/get_item_by_legacy_id"
    ebay_api.TOKEN_CACHE.update(token=None, expires_at=None)
    scratch = tempfile.mkdtemp(prefix="deal-desk-e2e-")
    ebay_api.DETAILS_CACHE_FILE = os.path.join(scratch, "details_cache.json")
    ebay_api.DETAILS_CACHE.clear()

    real_request = requests.request

    def loopback_only(method, url, **kwargs):
        if not url.startswith(fake_base + "/"):
            raise AssertionError(f"E2E server blocked a non-fixture request to {url}")
        return real_request(method, url, **kwargs)

    requests.request = loopback_only
    prices.PRICES.clear()
    for key, value in PRICE_OVERRIDES.items():
        prices.PRICES[key] = {"value": value, "sales": 10, "confidence": "high", "kind": "exact"}

    import app as app_module
    import inventory

    # Inventory pages read and write the shelf; keep them off data/inventory.json.
    inventory.INVENTORY_FILE = os.path.join(scratch, "inventory.json")
    inventory.BUILDS_FILE = os.path.join(scratch, "builds.json")

    flask_app = app_module.app

    @flask_app.route("/__e2e/ebay-calls")
    def ebay_calls():
        with CALLS_LOCK:
            return {"calls": [list(c) for c in CALLS], "fake_base": fake_base}

    import logging
    from werkzeug.serving import make_server

    logging.getLogger("werkzeug").setLevel(logging.ERROR)  # keep request lines out of the test report

    port = int(os.environ.get("E2E_PORT", "5012"))
    server = make_server("127.0.0.1", port, flask_app, threaded=True)
    print(f"E2E app on http://127.0.0.1:{port}, fake eBay on {fake_base}, scratch {scratch}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
