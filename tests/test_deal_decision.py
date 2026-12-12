import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import config
import deal_decision
import market_comps
import scanner

NOW = datetime(2026, 12, 12, 15, 0, tzinfo=timezone.utc)
GPU = {"name": "GPU", "category_id": "27386", "parts": ["gpu"], "required": ["gpu"]}
COMBO = {"name": "Combo", "category_id": "131511", "combo": True, "parts": ["cpu", "mobo", "ram", "gpu"],
         "required": ["cpu", "mobo"]}
_SNAPSHOT = market_comps.snapshot  # the real one, kept for tests that patch it
WORKING = ["Pulled from my gaming PC. Tested working, no artifacts or crashes."]


def comps(totals, newest_days_ago=1, step=2):
    today = NOW.date()
    return [{"sale_id": str(i), "sale_date": today - timedelta(days=newest_days_ago + i * step), "total_cents": t}
            for i, t in enumerate(totals)]


def market(median_cents, **kw):
    """A credible snapshot whose median is median_cents (8 tight sales around it)."""
    rows = comps([median_cents, median_cents, median_cents + 100, median_cents - 100,
                  median_cents + 200, median_cents - 200, median_cents + 300, median_cents - 300], **kw)
    return lambda part, model: _SNAPSHOT(part, model, now=NOW, comps=rows)


def scored(title="EVGA RTX 3060 12GB XC Gaming Graphics Card", price=160.0, shipping=0.0, search=GPU, **extra):
    listing = {"item_id": "111", "title": title, "price": price, "shipping": shipping, "condition": "Used",
               "condition_id": "3000", "buying_options": ["FIXED_PRICE"], "description": WORKING, **extra}
    return scanner.score_listing(listing, search)


class DecisionTestCase(unittest.TestCase):
    def setUp(self):
        for p in (mock.patch.object(config, "SALES_TAX_RATE", 0.0),
                  mock.patch.object(config, "DEAL_MIN_DISCOUNT_PCT", 10)):
            p.start()
            self.addCleanup(p.stop)

    def decide(self, listing, snapshot=None, search=GPU, **kw):
        return deal_decision.decide(listing, search, now=NOW, snapshot_fn=snapshot or market(20000), **kw)


class DiscountRuleTest(DecisionTestCase):
    def test_exact_ten_percent_boundary_in_cents(self):
        ok = self.decide(scored(price=180.00))
        self.assertTrue(ok["eligible"], ok["reasons"])
        self.assertEqual((ok["market_cents"], ok["delivered_cents"], ok["max_delivered_cents"]), (20000, 18000, 18000))
        self.assertEqual(ok["discount_pct"], 10.0)
        one_cent_over = self.decide(scored(price=180.01))
        self.assertFalse(one_cent_over["eligible"])
        self.assertEqual(one_cent_over["reasons"], ["discount_below_minimum"])

    def test_percent_rule_replaces_dollar_floor(self):
        # $36 against $40 qualifies at 10%. $475 against $500 is only 5%.
        cheap = self.decide(scored(price=36.0), market(4000))
        self.assertTrue(cheap["eligible"], cheap["reasons"])
        pricey = self.decide(scored(price=475.0), market(50000))
        self.assertEqual(pricey["reasons"], ["discount_below_minimum"])

    def test_shipping_erases_discount(self):
        d = self.decide(scored(price=170.0, shipping=15.0))
        self.assertEqual((d["delivered_cents"], d["reasons"]), (18500, ["discount_below_minimum"]))

    def test_unknown_shipping_is_never_free(self):
        d = self.decide(scored(price=100.0, shipping=None))
        self.assertIn("shipping_unknown", d["reasons"])
        self.assertIsNone(d["delivered_cents"])
        self.assertFalse(d["eligible"])

    def test_tax_is_rounded_up_and_counted(self):
        with mock.patch.object(config, "SALES_TAX_RATE", 0.075):
            cost = deal_decision.delivered_cost({"price": 100.01, "shipping": 0.0})
        self.assertEqual((cost["tax_cents"], cost["delivered_cents"]), (751, 10752))

    def test_custom_minimum_discount(self):
        at_limit = self.decide(scored(price=170.0), min_discount_pct=15)
        self.assertTrue(at_limit["eligible"], at_limit["reasons"])
        self.assertEqual(at_limit["max_delivered_cents"], 17000)
        over = self.decide(scored(price=170.01), min_discount_pct=15)
        self.assertEqual(over["reasons"], ["discount_below_minimum"])

    def test_profit_never_overrides_rule(self):
        listing = scored(price=190.0)
        listing["profit"] = 500.0
        listing["local_profit"] = 400.0
        self.assertFalse(self.decide(listing)["eligible"])

    def test_recent_price_drop_vetoes(self):
        older = comps([22000] * 6, newest_days_ago=10)
        recent = comps([17500, 17600, 17700], newest_days_ago=1, step=1)
        snap = lambda p, m: market_comps.snapshot(p, m, now=NOW, comps=older + recent)
        with mock.patch.object(config, "COMPS_MAX_IQR_PCT", 100):
            d = self.decide(scored(price=180.0), snap)
        self.assertIn("recent_prices_erase_discount", d["reasons"])


class MarketGateTest(DecisionTestCase):
    def test_no_comps_rejects_with_market_reason(self):
        d = self.decide(scored(price=50.0), lambda p, m: market_comps.snapshot(p, m, now=NOW, comps=[]))
        self.assertEqual(d["reasons"], ["no_market_data"])
        self.assertEqual(d["sample_count"], 0)
        self.assertEqual(deal_decision.summarize([{"deal_decision": d}])["no_price_data"], 1)

    def test_thin_stale_or_dispersed_comps_reject(self):
        thin = comps([20000] * 7)
        stale = comps([20000] * 8, newest_days_ago=8, step=1)
        wide = comps([10000, 12000, 15000, 20000, 20000, 25000, 28000, 30000])
        for rows, reason in ((thin, "comps_insufficient"), (stale, "comps_stale"), (wide, "comps_too_dispersed")):
            with self.subTest(reason=reason):
                d = self.decide(scored(price=50.0), lambda p, m, rows=rows: market_comps.snapshot(p, m, now=NOW, comps=rows))
                self.assertIn(reason, d["reasons"])
                self.assertFalse(d["eligible"])


class ListingTypeTest(DecisionTestCase):
    def test_auction_variation_and_unconfirmed_fixed_price(self):
        self.assertIn("not_fixed_price", self.decide(scored(buying_options=["AUCTION"], bid_count=3))["reasons"])
        self.assertIn("variation_listing", self.decide(scored(item_group=True))["reasons"])
        self.assertIn("fixed_price_unconfirmed", self.decide(scored(buying_options=[]))["reasons"])

    def test_combo_and_whole_pc_stay_in_specialist_tools(self):
        listing = scored("Ryzen 5 5600X + MSI B550 TOMAHAWK combo", search=COMBO)
        self.assertIn("specialist_listing_type", self.decide(listing, search=COMBO)["reasons"])

    def test_condition_field(self):
        self.assertIn("condition_not_used", self.decide(scored(condition="New", condition_id="1000"))["reasons"])
        self.assertIn("condition_not_working",
                      self.decide(scored(condition="For parts or not working", condition_id="7000"))["reasons"])

    def test_lot_and_accessory(self):
        self.assertIn("lot_or_quantity", self.decide(scored("Lot of 2 EVGA RTX 3060 12GB"))["reasons"])
        self.assertIn("accessory", self.decide(scored("Replacement fans for EVGA RTX 3060 12GB"))["reasons"])


class VariantTest(DecisionTestCase):
    def test_unknown_variants_reject(self):
        self.assertIn("variant_unknown", self.decide(scored("NVIDIA RTX 3060 graphics card"))["reasons"])
        ram = {"name": "RAM", "parts": ["ram"], "required": ["ram"]}
        unknown_kit = scored("Corsair Vengeance LPX 16GB DDR4 3200 desktop memory", search=ram)
        self.assertIn("variant_unknown", self.decide(unknown_kit, search=ram)["reasons"])
        mobo = {"name": "Motherboard", "parts": ["mobo"], "required": ["mobo"]}
        chipset_only = scored("B550 ATX motherboard AM4", search=mobo)
        self.assertIn("variant_unknown", self.decide(chipset_only, search=mobo)["reasons"])

    def test_suffix_is_part_of_the_variant(self):
        seen = []
        snap = market(20000)
        self.decide(scored("MSI RTX 3060 Ti Ventus 8GB"), lambda p, m: seen.append(m) or snap(p, m))
        self.assertEqual(seen, ["RTX 3060 Ti"])

    def test_exact_ram_kit_and_board_pass_identity(self):
        self.assertIsNone(market_comps.exact_variant_problem("ram", "DDR4 Desktop 16GB (2x8GB) 3200"))
        self.assertIsNone(market_comps.exact_variant_problem("mobo", "MSI B550 TOMAHAWK"))
        self.assertIsNotNone(market_comps.exact_variant_problem("ram", "DDR4 Laptop 16GB (2x8GB)"))


class ConditionEvidenceTest(DecisionTestCase):
    def evidence(self, *description, title="EVGA RTX 3060 12GB", **extra):
        return deal_decision.condition_evidence({"title": title, "description": list(description), **extra})

    def test_affirmative_claim_is_labeled_seller_claim(self):
        ev = self.evidence("Tested and working, no artifacts.")
        self.assertEqual(ev["status"], "seller_claims_working")
        self.assertIn("Tested and working", ev["working"][0]["text"])
        self.assertIn("not an independent test", ev["note"])

    def test_negation_and_scope(self):
        self.assertEqual(self.evidence("Works great. No artifacts, crashes, or issues.")["status"], "seller_claims_working")
        self.assertEqual(self.evidence("Works great. Never had any problems.")["status"], "seller_claims_working")
        scoped = self.evidence("Works great with no artifacts at idle, artifacts under load.")
        self.assertEqual(scoped["status"], "fault_reported")
        self.assertIn("artifacts under load", " ".join(f["text"] for f in scoped["faults"]))
        self.assertEqual(self.evidence("Works great but artifacts under load.")["status"], "fault_reported")

    def test_faults_untested_and_missing_parts(self):
        cases = {
            "Works fine but one fan is not spinning.": "fault_reported",
            "Tested working. Missing one fan.": "fault_reported",
            "Card powers on, no display output.": "fault_reported",
            "Pulled from a working PC but not tested since.": "untested",
            "Untested, sold as-is.": "untested",
            "I have no way to test it.": "untested",
            "Card was repaired last year, works great now.": "fault_reported",
            "Intermittent black screen.": "fault_reported",
        }
        for text, status in cases.items():
            with self.subTest(text=text):
                self.assertEqual(self.evidence(text)["status"], status)

    def test_boilerplate_and_packaging_do_not_count_as_faults(self):
        ev = self.evidence("Fully tested and working.", "If you have any issues please contact me before leaving feedback.",
                           "Missing original box.")
        self.assertEqual(ev["status"], "seller_claims_working")

    def test_no_claim_or_no_details(self):
        self.assertEqual(self.evidence("EVGA card, 12GB.")["status"], "no_working_claim")
        self.assertEqual(deal_decision.condition_evidence({"title": "EVGA RTX 3060 12GB"})["status"], "details_missing")
        self.assertEqual(self.evidence(condition_description="Tested, works perfectly.")["status"], "seller_claims_working")

    def test_title_fault_contradicts_description_claim(self):
        d = self.decide(scored("EVGA RTX 3060 12GB for parts"))
        self.assertIn("fault_reported", d["reasons"])

    def test_missing_details_is_the_only_blocker_for_candidates(self):
        d = self.decide(scored(price=150.0, description=[]))
        self.assertEqual(d["reasons"], ["details_missing"])
        self.assertTrue(deal_decision.needs_details(d))
        self.assertFalse(deal_decision.needs_details(self.decide(scored(price=190.0, description=[]))))


class ContractTest(DecisionTestCase):
    def test_score_listing_exposes_contract(self):
        listing = scored(price=150.0)
        d = listing["deal_decision"]
        self.assertIs(listing["is_deal"], d["eligible"])
        for key, kind in (("eligible", bool), ("reasons", list), ("expires_at", str), ("sample_count", int),
                          ("condition_evidence", dict)):
            self.assertIsInstance(d[key], kind, key)
        for key in ("market_cents", "delivered_cents", "discount_pct", "version"):
            self.assertIn(key, d)
        self.assertIn("spread_is_deal", listing)

    def test_expiry_is_bounded_by_ttl_and_snapshot(self):
        d = self.decide(scored(price=150.0))
        self.assertTrue(d["eligible"], d["reasons"])
        self.assertEqual(d["expires_at"], "2026-12-12T15:30:00Z")
        # Newest sale 7 days ago: the snapshot stops being fresh at midnight, before the 30 minute TTL ends.
        snap = market(20000, newest_days_ago=7, step=1)
        d2 = deal_decision.decide(scored(price=150.0), GPU, now=NOW + timedelta(hours=8, minutes=45), snapshot_fn=snap)
        self.assertTrue(d2["eligible"], d2["reasons"])
        self.assertEqual(d2["expires_at"], "2026-12-13T00:00:00Z")

    def test_manual_evaluation_keeps_raw_numbers(self):
        listing = scanner.score_listing({"title": "EVGA RTX 3060 12GB", "price": 150.0, "shipping": 0.0},
                                        scanner.MANUAL_SEARCH)
        self.assertIn("profit", listing)
        self.assertIn("parts_value", listing)
        self.assertFalse(listing["is_deal"])
        self.assertIn("fixed_price_unconfirmed", listing["deal_decision"]["reasons"])


class QualifyDealsTest(DecisionTestCase):
    def setUp(self):
        super().setUp()
        p = mock.patch.object(market_comps, "snapshot", lambda part, model, now=None, **kw: market(20000)(part, model))
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch("ebay_api.budget_exhausted", return_value=False)
        self.budget = p.start()
        self.addCleanup(p.stop)

    def test_candidate_details_are_fetched_then_decided(self):
        listing = scored(price=150.0, description=[])
        get_details = mock.Mock(return_value={"specifics": [], "description": WORKING})
        [result] = scanner.qualify_deals([listing], {"GPU": GPU}, get_details, now=NOW)
        get_details.assert_called_once_with("111")
        self.assertTrue(result["is_deal"], result["deal_decision"]["reasons"])
        self.assertEqual(result["deal_decision"]["condition_evidence"]["status"], "seller_claims_working")

    def test_details_reveal_fault(self):
        listing = scored(price=150.0, description=[])
        get_details = mock.Mock(return_value={"specifics": [], "description": ["Artifacts under load."]})
        [result] = scanner.qualify_deals([listing], {"GPU": GPU}, get_details, now=NOW)
        self.assertFalse(result["is_deal"])
        self.assertIn("fault_reported", result["deal_decision"]["reasons"])

    def test_no_fetch_for_non_candidates_or_exhausted_budget(self):
        get_details = mock.Mock()
        scanner.qualify_deals([scored(price=195.0, description=[])], {"GPU": GPU}, get_details, now=NOW)
        get_details.assert_not_called()
        self.budget.return_value = True
        [result] = scanner.qualify_deals([scored(price=150.0, description=[])], {"GPU": GPU}, get_details, now=NOW)
        get_details.assert_not_called()
        self.assertEqual(result["deal_decision"]["reasons"], ["details_missing"])


class RamFormFactorTest(DecisionTestCase):
    RAM = {"name": "RAM", "parts": ["ram"], "required": ["ram"]}

    def ram_decision(self, title, *, specifics=None, description=None, price=35.0):
        listing = scored(
            title,
            price=price,
            shipping=0.0,
            search=self.RAM,
            specifics=list(specifics or []),
            description=list(WORKING if description is None else description),
        )
        return self.decide(listing, market(8000), search=self.RAM)

    def test_mislisted_paymore_sodimm_with_udimm_specifics_is_rejected(self):
        d = self.ram_decision(
            "SK Hynix HMA81GU6DJR8N-XU 8GB (1x8GB) RAM DDR4 3200MHz",
            specifics=["Brand: SK Hynix", "Form Factor: UDIMM", "Model: HMA81GU6DJR8N-XU"],
            description=[
                "Serial#",
                "HMA81GS6AFR8NUHN0AC840",
                "This RAM does not include a heat sink.",
                "This device is in fully working, used condition. It has been fully tested.",
            ],
        )
        self.assertFalse(d["eligible"])
        self.assertIn("laptop_or_oem", d["reasons"])
        self.assertIn("unsupported_variant", d["reasons"])

    def test_oem_and_retail_sodimm_part_numbers_are_rejected(self):
        cases = [
            "Kingston KKRVFX 16GB (2x8GB) RAM DDR4 3200MHz MIF 350EE8FF",
            "Samsung DDR5-4800B (1Rx16) 16GB (2x8GB) RAM DDR5 4800MHz M425R1GB4BB0-CQK0L",
            "SK Hynix HMCG88AGBSA092NAA 32GB (2x16GB) RAM DDR5 5600MHz",
            "Micron MTA16ATF2G64HZ-3G2J1 16GB (1x16GB) RAM DDR4 3200MHz",
            "Micron Crucial 32GB (2x16GB) RAM DDR4 3200MHz CT16G4SFRA32A.M16FE",
            "Kingston FURY 32GB (2x16GB) RAM DDR4 3200MHz HX424S14BK2/32",
            "Kingston FURY Impact 32GB (2x16GB) RAM DDR5 4800MHz KF548S38IBK2-32",
            "Corsair Vengeance 32GB (2x16GB) DDR5 4800MHz CMSX32GX5M2A4800C40",
            "ADATA AD4S320032G22-BGN 32GB (1x32GB) RAM DDR4 3200MHz",
            "SMART ST2046SO410825-SE 32GB (2x16GB) RAM DDR4 3200MHz",
            "Kingston 16GB (2x8GB) DDR4 2400T-SA-11 RAM",
            "Samsung 16GB (2x8GB) DDR4 3200MHz PC4-3200AA-SC0-11",
        ]
        for title in cases:
            with self.subTest(title=title):
                d = self.ram_decision(title)
                self.assertFalse(d["eligible"], f"Expected rejection for {title}")
                self.assertTrue(
                    {"laptop_or_oem", "unsupported_variant", "below_min_spec"} & set(d["reasons"]),
                    d["reasons"],
                )

    def test_bare_oem_udimm_ecc_and_unverified_form_factor_are_rejected(self):
        cases = [
            ("Samsung 32GB (2x16GB) DDR4 3200 UDIMM Desktop RAM M378A2K43EB1-CWE", ["Form Factor: UDIMM"], None),
            ("Crucial 32GB Kit (2x16GB) DDR4 3200 Desktop RAM CT16G4DFRA32A UDIMM", ["Form Factor: UDIMM"], None),
            ("Generic 16GB (2x8GB) DDR4 3200 RAM", [], None),
            ("Kingston 32GB (2x16GB) DDR4 3200 ECC UDIMM Desktop RAM", ["Form Factor: UDIMM", "Error Correction: ECC"], None),
            (
                "Corsair Vengeance LPX 16GB (2x8GB) DDR4 3200 Desktop RAM",
                ["Form Factor: UDIMM"],
                ["This RAM does not include a heat sink. Tested and working."],
            ),
        ]
        for title, specs, desc in cases:
            with self.subTest(title=title):
                d = self.ram_decision(title, specifics=specs, description=desc)
                self.assertFalse(d["eligible"], f"Expected rejection for {title}")
                self.assertIn("unsupported_variant", d["reasons"])

    def test_gaming_desktop_ram_kits_pass(self):
        cases = [
            ("Corsair Vengeance LPX 16GB (2x8GB) DDR4 3200MHz", ["Form Factor: UDIMM"], ["Hynix CJR die. Tested and working."]),
            (
                "Corsair Vengeance LPX 32GB (2x16GB) DDR4 3200MHz",
                ["Form Factor: DIMM"],
                ["Tested and working. NOT for laptops (needs SODIMM) or servers that require registered ECC (RDIMM) memory."],
            ),
            ("G.Skill Ripjaws V 32GB (2x16GB) DDR4-3600 CL16", [], None),
            ("Kingston FURY Beast 32GB (2x16GB) DDR5 6000 UDIMM", ["Form Factor: UDIMM"], None),
            ("Apacer 32GB (4x8GB) DDR4-2400 288-Pin Unbuffered DIMM RAM", ["Form Factor: DIMM"], None),
        ]
        for title, specs, desc in cases:
            with self.subTest(title=title):
                d = self.ram_decision(title, specifics=specs, description=desc)
                self.assertTrue(d["eligible"], f"Expected pass for {title}, got {d['reasons']}")


if __name__ == "__main__":
    unittest.main()
