"""Backend contracts: sold-page parsing, price-data provenance, the eBay boundary and the remote preview gate.

Every network, clock-sensitive and disk boundary is patched or pointed at a temporary directory.
No test reads or writes data/prices.csv, data/details_cache.json or data/raw/.
"""

import base64
import csv
import io
import json
import os
import tempfile
import time
import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest import mock

from werkzeug.test import Client
from werkzeug.wrappers import Response

import collect_sold
import config
import ebay_api
import prices
from data import sold_parser
from serve_remote import PrivatePreview

REAL_REVIEWS = dict(config.PRICE_REVIEWS)


def sale_block(date, title, price, shipping="Free delivery", condition="Pre-Owned", extra=()):
    lines = [f"Sold {date}", title, condition, price, *extra, shipping, "Located in United States", ""]
    return "\n".join(lines) + "\n"


class TempDir(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        out = mock.patch("sys.stdout", new_callable=io.StringIO)
        out.start()
        self.addCleanup(out.stop)

    def write(self, name, text):
        path = os.path.join(self.dir, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path


# ---------------------------------------------------------------- sold-page parsing

class ParseFileTest(TempDir):
    def test_reads_price_shipping_format_and_condition(self):
        page = (sale_block("Nov 20, 2026", "AMD Ryzen 5 3600 CPU‎ Opens in a new window or tab", "$1,050.00",
                           "+$12.50 delivery", extra=["or Best Offer"])
                + sale_block("Nov 19, 2026", "Intel Core i7-8700 – tested", "$60.00", extra=["3 bids"])
                + sale_block("Nov 18, 2026", "Intel Core i5-8500", "$30.00", "Free delivery", condition="Brand New",
                             extra=["Buy It Now"]))
        sales = sold_parser.parse_file(self.write("p.txt", page))

        self.assertEqual([(s["title"], s["price"], s["shipping"], s["format"], s["condition"]) for s in sales], [
            ("AMD Ryzen 5 3600 CPU", 1050.0, 12.5, "best_offer", "Pre-Owned"),
            ("Intel Core i7-8700 - tested", 60.0, 0.0, "auction", "Pre-Owned"),
            ("Intel Core i5-8500", 30.0, 0.0, "buy_it_now", "Brand New"),
        ])
        self.assertEqual(sales[0]["date"], datetime(2026, 11, 20))

    def test_gpu_spec_line_joins_title_and_condition_comes_after_it(self):
        page = "\n".join(["Sold Nov 20, 2026", "NVIDIA RTX 3060 Graphics Card", "EVGA · 12 GB",
                          "Pre-Owned", "$200.00", "Free delivery", ""])
        [sale] = sold_parser.parse_file(self.write("p.txt", page))
        self.assertEqual(sale["title"], "NVIDIA RTX 3060 Graphics Card [EVGA · 12 GB]")
        self.assertEqual(sale["condition"], "Pre-Owned")

    def test_variation_price_range_and_missing_price_are_skipped(self):
        page = (sale_block("Nov 20, 2026", "Intel Core i5 lot pick one", "$20.00 to $40.00")
                + "Sold Nov 19, 2026\nIntel Core i7-8700\nPre-Owned\nFree delivery\nLocated in United States\n"
                + sale_block("Nov 18, 2026", "Intel Core i5-8500", "$30.00"))
        sales = sold_parser.parse_file(self.write("p.txt", page))
        self.assertEqual([s["title"] for s in sales], ["Intel Core i5-8500"])

    def test_truncated_copy_keeps_complete_sales_instead_of_crashing(self):
        # A Ctrl+A copy can stop mid-listing. The complete sales above the cut still count.
        complete = sale_block("Nov 20, 2026", "Intel Core i5-8500", "$30.00")
        for tail in ["Sold Nov 19, 2026", "Sold Nov 19, 2026\nIntel Core i7-8700",
                     "Sold Nov 19, 2026\nNVIDIA RTX 3060\nEVGA · 12 GB"]:
            with self.subTest(tail=tail):
                sales = sold_parser.parse_file(self.write("p.txt", complete + tail))
                self.assertEqual([s["title"] for s in sales], ["Intel Core i5-8500"])

    def test_collector_saves_and_reads_a_truncated_copy(self):
        path = os.path.join(self.dir, "page.txt")
        text = sale_block("Nov 20, 2026", "Intel Core i5-8500", "$30.00") + "Sold Nov 19, 2026"
        sales = collect_sold.parse_text(text, path)
        self.assertEqual(len(sales), 1)
        with open(path, encoding="utf-8") as f:
            self.assertEqual(f.read(), text)


# ---------------------------------------------------------------- price-table provenance

class PriceTableTest(TempDir):
    def setUp(self):
        super().setUp()
        p = mock.patch.object(sold_parser, "DATA_DIR", self.dir)
        p.start()
        self.addCleanup(p.stop)

    def table(self, name):
        with open(os.path.join(self.dir, name), newline="", encoding="utf-8") as f:
            return {r["model"]: r for r in csv.DictReader(f)}

    def test_value_is_median_paid_including_shipping_from_clean_recent_sales(self):
        title = "Intel Core i7-8700 CPU"
        page = (sale_block("Nov 20, 2026", title, "$50.00", "+$10.00 delivery")      # 60
                + sale_block("Nov 19, 2026", title, "$70.00")                         # 70
                + sale_block("Nov 18, 2026", title, "$80.00")                         # 80
                + sale_block("Nov 17, 2026", title, "$500.00", extra=["or Best Offer"])  # asking price, left out
                + sale_block("Nov 16, 2026", title, "$1.00", condition="Brand New")   # not pre-owned
                + sale_block("Nov 15, 2026", title, "$2.00", shipping="")             # unknown shipping
                + sale_block("Jul 01, 2026", title, "$3.00"))                         # >90 days before newest
        path = self.write("p.txt", page)
        sold_parser.main([path, path], "cpu")  # the same page twice: duplicates count once

        row = self.table("cpu_price_table.csv")["Core i7-8700"]
        self.assertEqual(float(row["value"]), 70.0)
        self.assertEqual(int(row["sales"]), 3)  # the accepted offer's paid price is unknown, so it is not a sale here
        self.assertEqual(int(row["used_for_value"]), 3)
        self.assertEqual(row["flag"], "")
        with open(os.path.join(self.dir, "cpu_sales_clean.csv"), newline="", encoding="utf-8") as source:
            statuses = [r["status"] for r in csv.DictReader(source)]
        self.assertEqual(len(statuses), 7)
        self.assertIn("not pre-owned", statuses)
        self.assertIn("older than 90 days", statuses)

    def test_thin_data_never_uses_best_offer_asking_prices(self):
        title = "Intel Core i5-8500"
        page = (sale_block("Nov 20, 2026", title, "$30.00")
                + sale_block("Nov 19, 2026", title, "$50.00", extra=["or Best Offer"]))
        sold_parser.main([self.write("p.txt", page)], "cpu")
        row = self.table("cpu_price_table.csv")["Core i5-8500"]
        self.assertEqual((float(row["value"]), int(row["sales"]), row["flag"]), (30.0, 1, "low data"))

    def test_rebuilt_prices_csv_loads_and_prices_parts(self):
        page = "".join(sale_block(f"Nov {d}, 2026", "MSI B450 TOMAHAWK MAX ATX", f"${v}.00")
                       for d, v in [(20, 80), (19, 90), (18, 100)])
        sold_parser.main([self.write("p.txt", page)], "mobo")
        sold_parser.combine()

        loaded = prices.load_prices(os.path.join(self.dir, "prices.csv"))
        self.assertEqual(loaded[("mobo", "MSI B450 TOMAHAWK MAX")],
                         {"value": 90.0, "sales": 3, "confidence": "high", "kind": "exact"})
        self.assertEqual(loaded[("mobo", "B450")]["kind"], "fallback")
        with mock.patch.dict(prices.PRICES, loaded, clear=True):
            self.assertEqual(prices.lookup("mobo", "ASUS PRIME B450M-A")["priced_as"], "B450")

    def test_build_with_no_saved_pages_keeps_every_old_row(self):
        old = [["cpu", "Core i7-8700", "60.00", "10", "high", "exact"],
               ["ram", "DDR4 Desktop 16GB", "40.00", "6", "high", "fallback"]]
        with open(os.path.join(self.dir, "prices.csv"), "w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerows([sold_parser.PRICE_FIELDS, *old])
        # Only a stale table for one part, and no raw pages for any part.
        self.write("cpu_price_table.csv", "model,value,sales,flag\nCore i5-8500,30.00,12,\n")
        with mock.patch.object(collect_sold, "RAW_DIR", os.path.join(self.dir, "raw")), \
                self.assertRaises(SystemExit):
            collect_sold.build_prices(list(collect_sold.PARTS))
        with open(os.path.join(self.dir, "prices.csv"), newline="", encoding="utf-8") as f:
            self.assertEqual(list(csv.reader(f))[1:], old)
        self.assertFalse(os.path.exists(os.path.join(self.dir, "cpu_price_table.csv")))


# ---------------------------------------------------------------- price lookup

class LookupTest(unittest.TestCase):
    ROWS = {
        ("gpu", "RTX 3060 8GB"): {"value": 150.0, "sales": 9, "confidence": "high", "kind": "exact"},
        ("gpu", "RTX 3060 12GB"): {"value": 200.0, "sales": 9, "confidence": "high", "kind": "exact"},
        ("gpu", "RTX 3060 Ti 8GB"): {"value": 220.0, "sales": 9, "confidence": "high", "kind": "exact"},
        ("mobo", "MSI B450 TOMAHAWK MAX"): {"value": 80.0, "sales": 5, "confidence": "high", "kind": "exact"},
        ("mobo", "B450"): {"value": 75.0, "sales": 8, "confidence": "high", "kind": "fallback"},
        ("mobo", "Z270"): {"value": 60.0, "sales": 8, "confidence": "high", "kind": "fallback"},
        ("ram", "DDR4 Desktop 16GB"): {"value": 40.0, "sales": 6, "confidence": "high", "kind": "fallback"},
    }

    def setUp(self):
        for p in [mock.patch.dict(prices.PRICES, self.ROWS, clear=True),
                  mock.patch.object(config, "PRICE_REVIEWS", {})]:
            p.start()
            self.addCleanup(p.stop)

    def test_exact_then_fallback_then_none(self):
        self.assertEqual(prices.lookup("mobo", "MSI B450 TOMAHAWK MAX")["priced_as"], "MSI B450 TOMAHAWK MAX")
        self.assertEqual(prices.lookup("mobo", "Gigabyte Z270MX-GAMING 5")["priced_as"], "Z270")
        self.assertEqual(prices.lookup("ram", "DDR4 Desktop 16GB (2x8GB) 3600")["priced_as"], "DDR4 Desktop 16GB")
        self.assertIsNone(prices.lookup("cpu", "Core i7-8700"))
        self.assertIsNone(prices.lookup("gpu", "RTX 3060"))

    def test_unknown_vram_uses_cheapest_size_of_that_exact_card_at_low_confidence(self):
        got = prices.lookup("gpu", "RTX 3060 (VRAM unknown)")
        self.assertEqual((got["priced_as"], got["value"], got["confidence"], got["kind"]),
                         ("RTX 3060 8GB", 150.0, "low", "fallback"))

    def test_withheld_value_is_never_used_through_a_fallback(self):
        reviews = {("mobo", "B450"): "disputed", ("gpu", "RTX 3060 8GB"): "disputed"}
        with mock.patch.object(config, "PRICE_REVIEWS", reviews):
            self.assertIsNone(prices.lookup("mobo", "B450"))
            self.assertIsNone(prices.lookup("mobo", "ASUS PRIME B450M-A"))
            # The cheapest size is withheld, so the floor for an unknown-size card is unknown too.
            self.assertIsNone(prices.lookup("gpu", "RTX 3060 (VRAM unknown)"))
            self.assertIsNone(prices.lookup("gpu", "RTX 3060 8GB"))
            self.assertEqual(prices.lookup("gpu", "RTX 3060 12GB")["value"], 200.0)

    def test_configured_review_withholds_rtx_4090(self):
        with mock.patch.object(config, "PRICE_REVIEWS", REAL_REVIEWS), \
                mock.patch.dict(prices.PRICES, {("gpu", "RTX 4090"): {"value": 3062.19, "sales": 3,
                                                                      "confidence": "high", "kind": "exact"}}):
            self.assertIsNone(prices.lookup("gpu", "RTX 4090"))


# ---------------------------------------------------------------- eBay boundary

def response(status, body=None, text=None):
    text = text if text is not None else json.dumps(body or {})
    return SimpleNamespace(status_code=status, headers={}, text=text, json=lambda: json.loads(text))


class TokenTest(unittest.TestCase):
    def setUp(self):
        p = mock.patch.dict(ebay_api.TOKEN_CACHE, token=None, expires_at=None)
        p.start()
        self.addCleanup(p.stop)

    @mock.patch("ebay_api.request_with_retry")
    def test_missing_keys_fail_before_any_request(self, request):
        with mock.patch.dict(os.environ, {"EBAY_CLIENT_ID": "", "EBAY_CLIENT_SECRET": ""}):
            with self.assertRaisesRegex(Exception, "missing"):
                ebay_api.get_ebay_oauth_token()
        request.assert_not_called()

    @mock.patch("ebay_api.request_with_retry")
    def test_token_is_cached_until_shortly_before_expiry(self, request):
        request.return_value = response(200, {"access_token": "t1", "expires_in": 7200})
        with mock.patch.dict(os.environ, {"EBAY_CLIENT_ID": "id", "EBAY_CLIENT_SECRET": "secret"}):
            self.assertEqual(ebay_api.get_ebay_oauth_token(), "t1")
            self.assertEqual(ebay_api.get_ebay_oauth_token(), "t1")
        request.assert_called_once()
        auth = request.call_args.kwargs["headers"]["Authorization"]
        self.assertEqual(base64.b64decode(auth.split()[1]).decode(), "id:secret")
        remaining = (ebay_api.TOKEN_CACHE["expires_at"] - datetime.now(ebay_api.timezone.utc)).total_seconds()
        self.assertTrue(7000 < remaining <= 7140)

    @mock.patch("ebay_api.request_with_retry", return_value=response(401, {}))
    def test_rejected_keys_explain_which_keys(self, request):
        with mock.patch.dict(os.environ, {"EBAY_CLIENT_ID": "id", "EBAY_CLIENT_SECRET": "secret"}):
            with self.assertRaisesRegex(Exception, "Production App ID"):
                ebay_api.get_ebay_oauth_token()
        self.assertIsNone(ebay_api.TOKEN_CACHE["token"])


class GetItemTest(unittest.TestCase):
    ITEM = {"legacyItemId": "123456789012", "title": "Ryzen combo", "price": {"value": "150.00"},
            "shippingOptions": [{"shippingCost": {"value": "12.00"}}, {"shippingCost": {"value": "9.50"}}],
            "condition": "Used", "itemWebUrl": "https://www.ebay.com/itm/123456789012",
            "localizedAspects": [{"name": "Motherboard Brand", "value": "MSI"}, {"name": "Model", "value": "B450 TOMAHAWK"}],
            "description": "<p>Ryzen 5 3600</p><script>x()</script><div>16GB&nbsp;DDR4</div>"}

    def setUp(self):
        for p in [mock.patch("ebay_api.api_headers", return_value={}),
                  mock.patch("ebay_api.request_with_retry")]:
            self.request = p.start()
            self.addCleanup(p.stop)

    def test_accepts_links_and_bare_numbers(self):
        self.request.return_value = response(200, self.ITEM)
        for text in ["https://www.ebay.com/itm/123456789012?hash=abc", "https://www.ebay.com/itm/Some-Title/123456789012",
                     " 123456789012 "]:
            with self.subTest(text=text):
                item = ebay_api.get_item(text)
                self.assertEqual(self.request.call_args.kwargs["params"], {"legacy_item_id": "123456789012"})
        self.assertEqual((item["price"], item["shipping"]), (150.0, 9.5))
        self.assertEqual(item["specifics"][0], "MSI B450 TOMAHAWK")
        self.assertEqual(item["description"], ["Ryzen 5 3600", "16GB DDR4"])
        self.assertNotIn("created_dt", item)

    def test_bad_input_makes_no_request(self):
        for text in ["", "ryzen 5 3600", "https://www.ebay.com/sch/i.html?_nkw=123456789012", "12345"]:
            with self.subTest(text=text), self.assertRaises(ValueError):
                ebay_api.get_item(text)
        self.request.assert_not_called()

    def test_error_responses_become_clear_messages(self):
        cases = [(response(404, {}), ValueError, "ended"),
                 (response(400, {"errors": [{"errorId": 11006}]}), ValueError, "variations"),
                 (response(500, text="<html>down</html>"), Exception, "Browse API error 500")]
        for resp, error, message in cases:
            with self.subTest(status=resp.status_code):
                self.request.side_effect = [resp]
                with self.assertRaisesRegex(error, message):
                    ebay_api.get_item("123456789012")


class DetailsCacheTest(TempDir):
    def setUp(self):
        super().setUp()
        self.file = os.path.join(self.dir, "details_cache.json")
        for p in [mock.patch.object(ebay_api, "DETAILS_CACHE_FILE", self.file),
                  mock.patch.dict(ebay_api.DETAILS_CACHE, {}, clear=True)]:
            p.start()
            self.addCleanup(p.stop)

    DETAILS = {"specifics": ["Model: X"], "description": ["line"]}

    @mock.patch("ebay_api.get_item")
    def test_details_fetch_once_then_survive_restart(self, get_item):
        get_item.return_value = {**self.DETAILS, "title": "t"}
        self.assertEqual(ebay_api.get_details("1"), self.DETAILS)
        self.assertEqual(ebay_api.get_details("1"), self.DETAILS)
        get_item.assert_called_once()

        ebay_api.save_details_cache()
        ebay_api.DETAILS_CACHE.clear()
        ebay_api.DETAILS_CACHE.update(ebay_api.load_details_cache())
        self.assertEqual(ebay_api.get_details("1"), self.DETAILS)
        get_item.assert_called_once()

    @mock.patch("ebay_api.get_item", side_effect=[Exception("eBay down"), {"specifics": ["a"], "description": []}])
    def test_failed_fetch_is_empty_and_retried_next_time(self, get_item):
        self.assertEqual(ebay_api.get_details("1"), {"specifics": [], "description": []})
        self.assertNotIn("1", ebay_api.DETAILS_CACHE)
        self.assertEqual(ebay_api.get_details("1"), {"specifics": ["a"], "description": []})

    @mock.patch("ebay_api.get_item")
    def test_expired_entry_is_fetched_again(self, get_item):
        get_item.return_value = {"specifics": ["new"], "description": []}
        ebay_api.DETAILS_CACHE["1"] = (time.time() - 13 * 3600, self.DETAILS)
        self.assertEqual(ebay_api.get_details("1")["specifics"], ["new"])

    def test_wrong_shaped_cache_file_is_ignored_not_fatal(self):
        # This runs at import time, so a bad file must not stop app.py from starting.
        now = time.time()
        for content, expected in [("[]", {}), ("null", {}), ('{"1": 5}', {}), ('{"1": ["soon", {}]}', {}),
                                  (json.dumps({"good": [now, self.DETAILS], "bad": [now]}), {"good": [now, self.DETAILS]})]:
            with self.subTest(content=content):
                with open(self.file, "w", encoding="utf-8") as f:
                    f.write(content)
                self.assertEqual(ebay_api.load_details_cache(), expected)

    def test_failed_save_keeps_the_previous_cache_file(self):
        old = {"old": [time.time(), self.DETAILS]}
        with open(self.file, "w", encoding="utf-8") as f:
            json.dump(old, f)
        ebay_api.DETAILS_CACHE["new"] = (time.time(), self.DETAILS)

        def disk_full(obj, f, *args, **kwargs):
            f.write('{"new": [')
            raise OSError("disk full")

        with mock.patch("ebay_api.json.dump", side_effect=disk_full):
            ebay_api.save_details_cache()
        with open(self.file, encoding="utf-8") as f:
            self.assertEqual(json.load(f), old)
        self.assertEqual(os.listdir(self.dir), ["details_cache.json"])


# ---------------------------------------------------------------- remote preview gate

class RemoteGateTest(unittest.TestCase):
    def setUp(self):
        self.calls = []

        def application(environ, start_response):
            self.calls.append((environ["REQUEST_METHOD"], environ["PATH_INFO"]))
            return Response("ok")(environ, start_response)

        self.client = Client(PrivatePreview(application, "tester", "pw"), Response)
        self.auth = {"Authorization": "Basic " + base64.b64encode(b"tester:pw").decode()}

    def test_api_accepts_only_same_origin_or_direct_requests(self):
        for site in ["same-origin", "none", None]:
            headers = {**self.auth, **({"Sec-Fetch-Site": site} if site else {})}
            with self.subTest(site=site):
                self.assertEqual(self.client.post("/api/price", headers=headers).status_code, 200)
        # A sibling subdomain of a shared tunnel host is "same-site" but another origin.
        for site in ["cross-site", "same-site"]:
            with self.subTest(site=site):
                response = self.client.post("/api/desk/analyze", headers={**self.auth, "Sec-Fetch-Site": site})
                self.assertEqual(response.status_code, 403)
                self.assertEqual(response.headers["Cache-Control"], "private, no-store")
        self.assertEqual(self.calls, [("POST", "/api/price")] * 3)

    def test_unicode_credentials_compare_safely(self):
        client = Client(PrivatePreview(lambda e, s: Response("ok")(e, s), "tëster", "pässword"), Response)
        good = "Basic " + base64.b64encode("tëster:pässword".encode()).decode()
        self.assertEqual(client.get("/", headers={"Authorization": good}).status_code, 200)
        self.assertEqual(client.get("/", headers={"Authorization": "Basic " + base64.b64encode(b"t:p").decode()}).status_code, 401)


if __name__ == "__main__":
    unittest.main()
