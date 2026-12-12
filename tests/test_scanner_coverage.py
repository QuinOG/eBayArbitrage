"""
Search coverage and gaming minimums: query groups, paging, partial coverage, several listings per
category and model, current models versus stale ones, and the deal gates that depend on them.
No real eBay calls: search_listings and the HTTP layer are mocked.
"""

import csv
import os
import re
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock

import config
import deal_decision
import ebay_api
import market_comps
import prices
import scanner
from tests.test_deal_decision import GPU, NOW, WORKING, market

SEARCHES = {s["name"]: s for s in config.SEARCHES}
COMPONENT_SEARCHES = ("GPU", "CPU", "Motherboard", "RAM")
PART_SEARCH = {"gpu": "GPU", "cpu": "CPU", "mobo": "Motherboard", "ram": "RAM"}
MIN_SPEC = {"cpu": scanner.cpu_meets_min_spec, "gpu": scanner.gpu_meets_min_spec,
            "mobo": scanner.mobo_meets_min_spec, "ram": scanner.ram_meets_min_spec}


def tokens(text):
    return {t for t in re.split(r"[^a-z0-9]+", text.lower()) if t}


def matched_by_search(part, model):
    """True when the search for this part would return a title naming the model."""
    search = SEARCHES[PART_SEARCH[part]]
    families = search.get("families") or []
    if not families and not search.get("q"):
        return True  # whole-category sweep
    return any(tokens(f) <= tokens(model) for f in families)


def listing(item_id, title, price=100.0):
    return {"item_id": item_id, "title": title, "price": price, "shipping": 0.0, "condition": "Used",
            "condition_id": "3000", "buying_options": ["FIXED_PRICE"]}


class QueryGroupTest(unittest.TestCase):
    def test_families_packed_under_the_limit_without_losing_any(self):
        families = [f"term{i:02d}" for i in range(40)]
        groups = scanner.query_groups({"families": families}, max_chars=40)
        self.assertGreater(len(groups), 1)
        self.assertTrue(all(len(g) <= 40 for g in groups), groups)
        unpacked = [t for g in groups for t in g.strip("()").split(",")]
        self.assertEqual(unpacked, families)

    def test_single_family_and_plain_q(self):
        self.assertEqual(scanner.query_groups({"families": ["ddr5"]}), ["ddr5"])
        self.assertEqual(scanner.query_groups({"q": "(a,b)"}), ["(a,b)"])
        self.assertEqual(scanner.query_groups({}), [None])

    def test_configured_searches_fit_the_query_limit(self):
        for search in config.SEARCHES + config.FAST_LANE_SEARCHES:
            for q in scanner.query_groups(search):
                self.assertLessEqual(len(q or ""), config.SEARCH_QUERY_MAX_CHARS, (search["name"], q))

    def test_component_searches_page_their_window_without_price_caps(self):
        for name in COMPONENT_SEARCHES:
            search = SEARCHES[name]
            with self.subTest(search=name):
                self.assertTrue(search.get("paginate"))
                self.assertIsNone(search.get("max_price"))
                self.assertIsNone(search.get("limit"))
                self.assertNotIn("max_pages", search)  # uses SCAN_MAX_PAGES_PER_QUERY

    def test_every_modern_model_in_local_price_data_is_searched(self):
        # Fails when a new family shows up in prices.csv that the search words would miss.
        missing = sorted(key for key in prices.PRICES
                         if key[0] in MIN_SPEC and MIN_SPEC[key[0]](key[1])[0] and not matched_by_search(*key))
        self.assertEqual(missing, [])


class CurrentVersusStaleModelTest(unittest.TestCase):
    CURRENT = [
        ("gpu", "RTX 5070 Ti"), ("gpu", "RTX 5060 8GB"), ("gpu", "RTX 4080 SUPER"), ("gpu", "RX 9070 XT"),
        ("gpu", "RX 7900 GRE"), ("gpu", "Arc B580"),
        ("cpu", "Core Ultra 7 265K"), ("cpu", "Ryzen 7 9800X3D"), ("cpu", "Core i5-14600KF"),
        ("mobo", "ASUS X870E-E GAMING WIFI"), ("mobo", "MSI B850 TOMAHAWK"), ("mobo", "Gigabyte Z890 AORUS ELITE"),
        ("ram", "DDR5 Desktop 64GB (2x32GB) 6000"),
    ]
    BUDGET = [
        ("cpu", "Core i3-12100F"), ("cpu", "Ryzen 5 5500"), ("cpu", "Core i5-10400F"),
        ("gpu", "RX 6600"), ("gpu", "RTX 3050 6GB"), ("gpu", "Arc B570"), ("gpu", "GTX 1660 SUPER"),
        ("mobo", "ASRock A520M-HDV"), ("mobo", "MSI H610M-E"), ("mobo", "ASUS B450M-A"),
        ("ram", "DDR4 Desktop 16GB (2x8GB) 3200"),
    ]
    STALE = [
        ("cpu", "Core i3-3220"), ("cpu", "Core i3-3240"), ("cpu", "Core i5-3470"), ("cpu", "Core i7-4790K"),
        ("cpu", "Core i3-10100"), ("cpu", "Ryzen 3 3200G"), ("cpu", "FX-8350"), ("cpu", "Pentium G4560"),
        ("gpu", "GTX 960"), ("gpu", "RX 580 8GB"), ("gpu", "GT 1030 2GB"), ("gpu", "RX 6500 XT 4GB"),
        ("mobo", "ASUS PRIME A320M-K"), ("mobo", "Gigabyte H110M-S2H"), ("mobo", "ASUS Z97-A"),
        ("mobo", "ASRock X99 Extreme4"),
        ("ram", "DDR3 Desktop 16GB (2x8GB) 1600"), ("ram", "DDR4 Desktop 4GB (1x4GB) 2400"),
        ("ram", "DDR4 Desktop 8GB (1x8GB) 3200"),
        ("ram", "DDR4 Laptop 16GB (2x8GB) 3200"), ("ram", "DDR4 Server 32GB (1x32GB)"),
    ]

    def test_current_and_budget_models_pass_and_are_searched(self):
        for part, model in self.CURRENT + self.BUDGET:
            with self.subTest(model=model):
                ok, reason = MIN_SPEC[part](model)
                self.assertTrue(ok, reason)
                self.assertTrue(matched_by_search(part, model))

    def test_stale_and_incompatible_models_fail_even_when_cheap(self):
        for part, model in self.STALE:
            with self.subTest(model=model):
                ok, reason = MIN_SPEC[part](model)
                self.assertFalse(ok)
                self.assertTrue(reason)

    def test_newer_series_than_the_config_pass_without_a_code_change(self):
        self.assertTrue(scanner.gpu_meets_min_spec("RTX 6070")[0])
        self.assertFalse(scanner.gpu_meets_min_spec("RTX 6030")[0])
        self.assertTrue(scanner.gpu_meets_min_spec("Arc C770")[0])

    def test_minimums_follow_config(self):
        spec = {**config.GAMING_MIN_SPEC, "ryzen_min_number": 3600,
                "intel_cpu_floors": {12: "i5-12400"}, "ram_min_total_gb": 32,
                "obsolete_board_chipsets": [*config.GAMING_MIN_SPEC["obsolete_board_chipsets"], "B450"]}
        with mock.patch.object(config, "GAMING_MIN_SPEC", spec):
            self.assertFalse(scanner.cpu_meets_min_spec("Ryzen 5 2600")[0])
            self.assertTrue(scanner.cpu_meets_min_spec("Ryzen 5 3600")[0])
            self.assertFalse(scanner.cpu_meets_min_spec("Core i3-12100F")[0])
            self.assertFalse(scanner.cpu_meets_min_spec("Core i7-8700")[0])
            self.assertFalse(scanner.ram_meets_min_spec("DDR4 Desktop 16GB (2x8GB) 3200")[0])
            self.assertFalse(scanner.mobo_meets_min_spec("MSI B450 TOMAHAWK")[0])


class UnsupportedVariantTest(unittest.TestCase):
    def test_variant_words_fail_min_spec(self):
        cases = [
            ("Intel Core i9-13900K ES QS 24 core LGA1700", {"name": "CPU", "parts": ["cpu"], "required": ["cpu"]}),
            ("Intel i7-12700K Engineering Sample", {"name": "CPU", "parts": ["cpu"], "required": ["cpu"]}),
            ("MSI RTX 3060 Mining Edition no video outputs", GPU),
            ("NVIDIA RTX 3070 Laptop GPU MXM module 8GB", GPU),
            ("Sapphire RX 580 8GB Mac Edition", GPU),
            ("Samsung 32GB DDR4 3200 ECC Registered RDIMM", {"name": "RAM", "parts": ["ram"], "required": ["ram"]}),
        ]
        for title, search in cases:
            with self.subTest(title=title):
                result = scanner.score_listing(listing("1", title), search)
                self.assertFalse(result["meets_min_spec"])
                self.assertTrue(result["min_spec_note"].startswith(("Unsupported variant", "Below", "Not desktop")),
                                result["min_spec_note"])

    def test_plain_gaming_titles_are_not_variants(self):
        for title in ("EVGA RTX 3060 12GB XC Gaming", "AMD Ryzen 5 5600X 6-core Processor",
                      "G.Skill Ripjaws V 16GB (2x8GB) DDR4 3200 Desktop Memory", "ASUS TUF B550-PLUS WIFI II"):
            self.assertEqual(scanner.unsupported_variant({"title": title}, [{"part": "gpu"}, {"part": "ram"}]), "")

    def test_deal_decision_names_the_variant_and_the_old_platform(self):
        with mock.patch.object(config, "SALES_TAX_RATE", 0.0):
            es = scanner.score_listing({**listing("1", "Intel Core i9-13900K ES QS", 50.0),
                                        "description": WORKING}, {"name": "CPU", "parts": ["cpu"], "required": ["cpu"]})
            d = deal_decision.decide(es, {"name": "CPU", "parts": ["cpu"]}, now=NOW, snapshot_fn=market(40000))
            self.assertIn("unsupported_variant", d["reasons"])
            old = scanner.score_listing({**listing("2", "Intel Core i3-3220 3.3GHz LGA1155", 3.0),
                                         "description": WORKING}, {"name": "CPU", "parts": ["cpu"], "required": ["cpu"]})
            d = deal_decision.decide(old, {"name": "CPU", "parts": ["cpu"]}, now=NOW, snapshot_fn=market(2000))
            self.assertIn("below_min_spec", d["reasons"])
            self.assertFalse(d["eligible"])
            modern = scanner.score_listing({**listing("3", "Intel Core i3-12100F 4-Core LGA1700", 50.0),
                                            "description": WORKING}, {"name": "CPU", "parts": ["cpu"], "required": ["cpu"]})
            d = deal_decision.decide(modern, {"name": "CPU", "parts": ["cpu"]}, now=NOW, snapshot_fn=market(7000))
            self.assertTrue(d["eligible"], d["reasons"])


class PagingTest(unittest.TestCase):
    def page(self, ids, total, more):
        resp = mock.MagicMock(status_code=200)
        created = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat().replace("+00:00", "Z")
        body = {"total": total, "itemSummaries": [
            {"itemId": f"v1|{i}|0", "legacyItemId": str(i), "title": f"RTX 3060 12GB #{i}",
             "price": {"value": "200.00", "currency": "USD"}, "itemCreationDate": created,
             "buyingOptions": ["FIXED_PRICE"], "conditionId": "3000"} for i in ids]}
        if more:
            body["next"] = "https://api.ebay.com/next"
        resp.json.return_value = body
        return resp

    def run_search(self, pages, **kw):
        with mock.patch("ebay_api.api_headers", return_value={}), \
                mock.patch("ebay_api.request_with_retry", side_effect=pages) as req:
            report = {}
            found = ebay_api.search_listings("27386", paginate=True, report=report, limit=3, **kw)
        return found, report, req

    def test_walks_every_page_of_the_window(self):
        pages = [self.page([1, 2, 3], 7, True), self.page([4, 5, 6], 7, True), self.page([7], 7, False)]
        found, report, req = self.run_search(pages)
        self.assertEqual(len(found), 7)
        self.assertEqual([c.kwargs["params"]["offset"] for c in req.call_args_list], [0, 3, 6])
        self.assertTrue(report["complete"])
        self.assertEqual(report["stop_reason"], "")

    def test_page_limit_is_partial_not_an_error(self):
        pages = [self.page([1, 2, 3], 9, True), self.page([4, 5, 6], 9, True)]
        found, report, req = self.run_search(pages, max_pages=2)
        self.assertEqual(len(found), 6)
        self.assertEqual(req.call_count, 2)
        self.assertFalse(report["complete"])
        self.assertEqual(report["stop_reason"], "page_limit")
        self.assertIn("page limit", report["coverage_note"])
        self.assertEqual(report["warnings"], [])

    def test_daily_budget_reserve_stops_paging(self):
        pages = [self.page([1, 2, 3], 9, True)]
        with mock.patch("ebay_api.budget_exhausted", return_value=True):
            found, report, _ = self.run_search(pages, budget_reserve=200)
        self.assertEqual(len(found), 3)
        self.assertEqual(report["stop_reason"], "daily_budget")
        self.assertFalse(report["complete"])


class RunSearchTest(unittest.TestCase):
    SEARCH = {"name": "GPU", "category_id": "27386", "families": ["rtx", "rx", "arc"], "paginate": True,
              "age_hours": 4, "parts": ["gpu"], "required": ["gpu"]}

    def fake(self, by_q, fail=()):
        def search_listings(category_id, **kw):
            q = kw.get("q")
            if q in fail:
                raise RuntimeError("503 from eBay")
            kw["report"].update(pages=1, fetched=len(by_q.get(q, [])), total=len(by_q.get(q, [])), complete=True,
                                stop_reason="", warnings=[])
            return [dict(item) for item in by_q.get(q, [])]
        return search_listings

    def test_groups_merge_and_dedupe_by_item(self):
        with mock.patch.object(config, "SEARCH_QUERY_MAX_CHARS", 6):
            groups = scanner.query_groups(self.SEARCH)
            self.assertEqual(groups, ["rtx", "rx", "arc"])
            by_q = {"rtx": [listing("1", "RTX 3060 12GB"), listing("2", "RTX 3060 12GB")],
                    "rx": [listing("2", "RTX 3060 12GB"), listing("3", "RX 7800 XT")],
                    "arc": [listing("4", "Arc B580")]}
            report = {}
            found, errors = scanner.run_search(self.SEARCH, report, self.fake(by_q), {"pages": 10})
        self.assertEqual([x["item_id"] for x in found], ["1", "2", "3", "4"])
        self.assertEqual(errors, [])
        self.assertEqual(report["coverage"], "complete")
        self.assertEqual((report["query_count"], report["pages"], report["listings"]), (3, 3, 4))

    def test_one_failed_group_is_partial_and_keeps_the_rest(self):
        with mock.patch.object(config, "SEARCH_QUERY_MAX_CHARS", 6):
            report = {}
            found, errors = scanner.run_search(self.SEARCH, report, self.fake({"rtx": [listing("1", "RTX 4070")]},
                                                                              fail=("rx",)), {"pages": 10})
        self.assertEqual([x["item_id"] for x in found], ["1"])
        self.assertEqual(report["coverage"], "partial")
        self.assertFalse(report["complete"])
        self.assertEqual(len(errors), 1)
        self.assertIn("(rx)", errors[0])

    def test_every_group_failing_returns_none(self):
        report = {}
        found, errors = scanner.run_search({**self.SEARCH, "families": ["rtx"]}, report,
                                           self.fake({}, fail=("rtx",)), {"pages": 10})
        self.assertIsNone(found)
        self.assertEqual(report["coverage"], "failed")
        self.assertTrue(errors)

    def test_scan_page_budget_skips_later_groups_as_partial(self):
        with mock.patch.object(config, "SEARCH_QUERY_MAX_CHARS", 6):
            report = {}
            budget = {"pages": 1}
            found, errors = scanner.run_search(self.SEARCH, report, self.fake({"rtx": [listing("1", "RTX 4070")]}),
                                               budget)
        self.assertEqual(len(found), 1)
        self.assertEqual(errors, [])
        self.assertEqual(report["coverage"], "partial")
        self.assertEqual([q.get("stop_reason") for q in report["queries"]], ["", "scan_page_budget", "scan_page_budget"])
        self.assertTrue(report["coverage_notes"])

    def test_paged_search_gets_page_cap_and_budget_reserve(self):
        seen = {}

        def search_listings(category_id, **kw):
            seen.update(kw)
            kw["report"].update(pages=1, complete=True)
            return []
        scanner.run_search(SEARCHES["CPU"], {}, search_listings, {"pages": 3})
        self.assertEqual(seen["max_pages"], 3)  # the scan budget is lower than SCAN_MAX_PAGES_PER_QUERY
        self.assertEqual(seen["budget_reserve"], config.SCAN_BUDGET_RESERVE)
        self.assertEqual(seen["q"], "(ryzen,i3,i5,i7,i9,core ultra)")


class ScanAllCoverageTest(unittest.TestCase):
    @mock.patch("ebay_api.save_details_cache")
    @mock.patch("ebay_api.get_details", return_value={})
    @mock.patch("ebay_api.budget_exhausted", return_value=True)  # no detail fetches
    @mock.patch("ebay_api.search_listings")
    def test_several_listings_per_category_and_model_all_survive(self, search, _budget, _details, _save):
        by_category = {
            "27386": [listing("g1", "EVGA RTX 3060 12GB XC"), listing("g2", "MSI RTX 3060 12GB Ventus"),
                      listing("g3", "Sapphire RX 7800 XT 16GB Pulse"), listing("g4", "ASUS GTX 960 2GB")],
            "164": [listing("c1", "AMD Ryzen 5 5600X"), listing("c2", "AMD Ryzen 5 5600X"),
                    listing("c3", "Intel Core i3-3220")],
            "1244": [listing("m1", "MSI B550 TOMAHAWK"), listing("m2", "ASUS PRIME B650M-A"),
                     listing("m3", "ASUS PRIME A320M-K")],
            "170083": [listing("r1", "Corsair Vengeance 16GB (2x8GB) DDR4 3200"),
                       listing("r2", "G.Skill Trident Z5 32GB (2x16GB) DDR5 6000"),
                       listing("r3", "Kingston 8GB (2x4GB) DDR3 1600")],
        }

        def fake(category_id, **kw):
            kw["report"].update(pages=1, fetched=len(by_category[category_id]), complete=True, stop_reason="",
                                warnings=[])
            return [dict(x) for x in by_category[category_id]]
        search.side_effect = fake
        searches = [SEARCHES[n] for n in COMPONENT_SEARCHES]
        reports = []
        with mock.patch.object(config, "ACTIVE_BIN_ENABLED", False):
            rows, errors = scanner.scan_all(reports=reports, searches=searches)
        self.assertEqual(errors, [])
        self.assertEqual(len(rows), 13)  # no one-per-category or one-per-model cut
        by_id = {r["item_id"]: r for r in rows}
        for item_id in ("g1", "g2", "g3", "c1", "c2", "m1", "m2", "r1", "r2"):
            self.assertTrue(by_id[item_id]["meets_min_spec"], (item_id, by_id[item_id]["min_spec_note"]))
        for item_id in ("g4", "c3", "m3", "r3"):
            self.assertFalse(by_id[item_id]["meets_min_spec"], item_id)
        gpu_report = next(r for r in reports if r["name"] == "GPU")
        self.assertEqual(gpu_report["coverage"], "complete")
        self.assertEqual(gpu_report["listings_by_model"]["RTX 3060 12GB"], 2)
        self.assertEqual(gpu_report["below_min_spec"], 1)
        mobo_call = next(c for c in search.call_args_list if c.args[0] == "1244")
        self.assertNotIn("q", mobo_call.kwargs)  # whole-category sweep

    @mock.patch("ebay_api.save_details_cache")
    @mock.patch("ebay_api.get_details", return_value={})
    @mock.patch("ebay_api.budget_exhausted", return_value=True)
    @mock.patch("ebay_api.search_listings")
    def test_partial_coverage_is_reported_not_hidden(self, search, _budget, _details, _save):
        def fake(category_id, **kw):
            kw["report"].update(pages=kw["max_pages"], complete=False, stop_reason="page_limit", warnings=[],
                                coverage_note="Stopped after 10 page(s), the page limit for this search.")
            return [listing("g1", "RTX 4070 SUPER 12GB")]
        search.side_effect = fake
        reports = []
        with mock.patch.object(config, "ACTIVE_BIN_ENABLED", False):
            rows, errors = scanner.scan_all(reports=reports, searches=[SEARCHES["GPU"]])
        self.assertEqual(len(rows), 1)
        self.assertEqual(errors, [])  # a page cap is partial coverage, not a failed search
        self.assertIs(reports[0]["complete"], False)
        self.assertEqual(reports[0]["coverage"], "partial")
        self.assertEqual(reports[0]["stop_reason"], "page_limit")
        self.assertTrue(reports[0]["coverage_notes"])


class SalesCleanTrialImportTest(unittest.TestCase):
    def test_trial_import_writes_only_the_given_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "gpu_sales_clean.csv")
            dest = os.path.join(tmp, "trial_comps.csv")
            with open(src, "w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=["sold_date", "brand", "model", "price", "shipping", "total",
                                                  "format", "status", "title"])
                w.writeheader()
                w.writerow({"sold_date": "2026-12-10", "price": "250", "shipping": "0", "format": "buy_it_now",
                            "status": "ok", "title": "EVGA RTX 3060 12GB XC Gaming"})
                w.writerow({"sold_date": "2026-12-09", "price": "240", "shipping": "0", "format": "best_offer",
                            "status": "ok", "title": "MSI RTX 3060 12GB Ventus"})
                w.writerow({"sold_date": "2026-12-08", "price": "90", "shipping": "0", "format": "auction",
                            "status": "ok", "title": "RTX 3060 12GB for parts not working"})
            with mock.patch.object(market_comps, "write_comps", wraps=market_comps.write_comps) as write:
                report = market_comps.import_sales_clean("gpu", src, path=dest, today=date(2026, 12, 12))
            self.assertEqual(report["added"], 1)
            self.assertEqual(set(report["rejected"]), {"transaction price unknown (accepted offer or unknown format)",
                                                       "damaged, untested, bundle or lot"})
            self.assertEqual(write.call_args.args[1], dest)
            self.assertNotEqual(os.path.abspath(dest), os.path.abspath(market_comps.COMPS_FILE))
            snap = market_comps.snapshot("gpu", "RTX 3060 12GB", now=NOW, path=dest)
            self.assertEqual(snap["sample_count"], 1)
            self.assertIn("comps_insufficient", snap["reasons"])  # one sale never makes a market

    def test_ddr3_comps_name_the_real_reason(self):
        self.assertIn("too old", market_comps.exact_variant_problem("ram", "DDR3 Desktop 16GB (2x8GB) 1600"))


if __name__ == "__main__":
    unittest.main()
