import io
import unittest
from types import SimpleNamespace
from unittest import mock

import check_categories
import ebay_api


class IngestionContractsTest(unittest.TestCase):
    def test_unknown_or_invalid_prices_cannot_become_free_listings(self):
        for price in [None, {}, {"value": "NaN"}, {"value": "Infinity"}, {"value": "-1"},
                      {"value": "100", "currency": "GBP"}]:
            with self.subTest(price=price), self.assertRaises(ValueError):
                ebay_api.parse_item({"title": "RTX 3090 Ti", "price": price})
        self.assertEqual(ebay_api.parse_item({"title": "x", "price": {"value": "0", "currency": "USD"}})["price"], 0)

    def test_invalid_shipping_does_not_lower_acquisition_cost(self):
        for value in ("-15", "NaN", "Infinity", "unknown"):
            with self.subTest(value=value):
                self.assertIsNone(ebay_api.get_shipping({"shippingOptions": [{"shippingCost": {"value": value}}]}))

    @mock.patch("ebay_api.api_headers", return_value={})
    @mock.patch("ebay_api.request_with_retry")
    def test_bad_listing_does_not_discard_valid_page_or_invent_price(self, request, headers):
        request.return_value = SimpleNamespace(status_code=200, json=lambda: {"total": 2, "itemSummaries": [
            {"itemId": "v1|1|0", "title": "Unpriced GPU"},
            {"itemId": "v1|2|0", "title": "Valid GPU", "price": {"value": "100"}}]})
        report = {}
        rows = ebay_api.search_listings("131511", age_hours=720, paginate=True, report=report)
        self.assertEqual([row["item_id"] for row in rows], ["2"])
        self.assertEqual(report["invalid_listings"], 1)

    @mock.patch("ebay_api.api_headers", return_value={})
    @mock.patch("ebay_api.request_with_retry")
    def test_page_of_invalid_prices_does_not_hide_later_valid_listings(self, request, headers):
        bodies = [{"total": 201, "next": "next", "itemSummaries": [{"itemId": "v1|1|0", "title": "Unpriced"}]},
                  {"total": 201, "itemSummaries": [{"itemId": "v1|2|0", "price": {"value": "100"}}]}]
        request.side_effect = [SimpleNamespace(status_code=200, json=lambda body=body: body) for body in bodies]
        rows = ebay_api.search_listings("131511", age_hours=720, paginate=True)
        self.assertEqual([row["item_id"] for row in rows], ["2"])


class TaxonomyDiagnosticTest(unittest.TestCase):
    def test_category_path_and_leaf_diagnostic_without_live_calls(self):
        node = {"category": {"categoryName": "CPU", "categoryId": "164"}, "leafCategoryTreeNode": True,
                "categoryTreeNodeAncestors": [{"categoryName": "Parts"}, {"categoryName": "Computers"}]}
        class Response:
            status_code = 200
            def __init__(self, body): self.body = body
            def json(self): return self.body
            def raise_for_status(self): pass
        replies = [Response({"categoryTreeId": "0"}), Response({"categorySubtreeNode": node}),
                   Response({"categorySuggestions": [{"category": node["category"]}]})]
        with mock.patch("check_categories.api_headers", return_value={}), mock.patch(
            "check_categories.request_with_retry", side_effect=replies) as request, mock.patch.object(
            check_categories.config, "SEARCHES", [{"name": "CPU", "category_id": "164"}]), mock.patch.dict(
            check_categories.SUGGESTION_QUERIES, {"CPU": "cpu"}, clear=True), mock.patch("sys.stdout", new_callable=io.StringIO) as output:
            check_categories.main()
        self.assertIn("Computers > Parts > CPU", output.getvalue())
        self.assertIn("(leaf)", output.getvalue())
        self.assertEqual(request.call_count, 3)
