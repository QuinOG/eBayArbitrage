"""shopping_plan.recommend_build: one coherent 4-slot build from listings plus owned stock."""
import copy
import json
import unittest
from datetime import datetime, timedelta, timezone

import inventory
import shopping_plan

NOW = datetime(2026, 12, 12, 18, 0, tzinfo=timezone.utc)


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def listing(item_id, part, model, delivered, market=None, eligible=True, minutes=30, specs=None, **extra):
    """Scanned listing shaped like scanner + deal_decision.apply() output."""
    p = {"part": part, "model": model}
    if specs:
        p["specs"] = specs
    return {
        "item_id": item_id, "title": f"{model} used working", "listing_url": f"https://www.ebay.com/itm/{item_id}",
        "price": delivered / 100, "shipping": 0.0, "parts": [p],
        "deal_decision": {
            "version": "test", "eligible": eligible, "reasons": [] if eligible else ["discount_below_minimum"],
            "expires_at": iso(NOW + timedelta(minutes=minutes)), "listing_id": item_id,
            "part": part, "variant": model, "delivered_cents": delivered,
            "market_cents": market if market is not None else int(delivered * 1.25),
        },
        **extra,
    }


def item(item_id, category, name, quantity=1, unit_cost=50.0, stage="tested", **extra):
    """Inventory row built by the real inventory.normalize_item."""
    row = inventory.normalize_item({"category": category, "name": name, "quantity": quantity,
                                    "unit_cost": unit_cost, "stage": stage, **extra}, existing_id=item_id)
    row.update({k: v for k, v in extra.items() if k in ("reservations", "status", "market_value")})
    return row


OWNED_DDR4 = item("ram1", "ram", "Corsair Vengeance LPX 32GB DDR4 3200", quantity=2, unit_cost=30.0, capacity_gb=16)

AM4_FEED = [
    listing("cpu-5600", "cpu", "Ryzen 5 5600", 7000),
    listing("cpu-5700x", "cpu", "Ryzen 7 5700X", 11000),
    listing("mobo-b550", "mobo", "MSI B550 Tomahawk", 8500),
    listing("mobo-b450", "mobo", "MSI B450 Tomahawk Max", 6000),
    listing("gpu-3070", "gpu", "RTX 3070", 24000),
    listing("gpu-3060", "gpu", "RTX 3060 12GB", 17000),
]


def plan(listings, items, **kw):
    kw.setdefault("sold_builds", [])
    return shopping_plan.recommend_build(listings, items, now=NOW, **kw)


class MainExampleTests(unittest.TestCase):
    def test_owned_ddr4_gets_cpu_board_gpu_listings_and_ram_marked_owned(self):
        out = plan(AM4_FEED, [OWNED_DDR4])
        rec = out["recommendation"]
        self.assertEqual(out["status"], "complete")
        self.assertEqual(rec["platform"], "AM4")
        self.assertEqual(rec["slots"]["ram"]["source"], "owned")
        self.assertEqual(rec["slots"]["ram"]["item_id"], "ram1")
        self.assertEqual(rec["slots"]["ram"]["ram_gb"], 32)
        for slot in ("cpu", "mobo", "gpu"):
            self.assertEqual(rec["slots"][slot]["source"], "listing", slot)
        self.assertEqual(rec["slots"]["cpu"]["platform"], rec["slots"]["mobo"]["platform"])
        self.assertNotEqual(rec["fit"]["status"], "conflict")
        self.assertEqual(rec["missing_slots"], [])
        self.assertEqual(rec["owned_item_ids"], ["ram1"])
        self.assertEqual(sorted(rec["listing_ids"]), sorted(rec["slots"][s]["listing_id"] for s in ("cpu", "mobo", "gpu")))
        self.assertEqual(rec["economics"]["cash_for_listings"],
                         sum(rec["slots"][s]["delivered"] for s in ("cpu", "mobo", "gpu")))
        json.dumps(out)

    def test_static_sale_table_does_not_produce_profit(self):
        rec = plan(AM4_FEED, [OWNED_DDR4])["recommendation"]
        self.assertEqual(rec["economics"]["sale_estimate"]["source"], "static_table")
        self.assertIsNone(rec["economics"]["profit"])
        self.assertEqual(rec["economics"]["profit_status"], "unsupported_sale_evidence")

    def test_operator_estimate_supports_profit(self):
        out = plan(AM4_FEED, [OWNED_DDR4], operator_sale_estimates={"RTX 3070": 900, "RTX 3060": 700})
        econ = out["recommendation"]["economics"]
        self.assertEqual(econ["profit_status"], "supported")
        self.assertIsInstance(econ["profit"], float)
        expected = (900 - econ["cash_for_listings"] - econ["owned_opportunity_cost"]
                    - econ["expenses"]["total"] - econ["considerations_budget"])
        self.assertAlmostEqual(econ["profit"], expected, places=2)

    def test_provisional_checks_and_considerations_are_separate(self):
        rec = plan(AM4_FEED, [OWNED_DDR4])["recommendation"]
        kinds = {p["kind"] for p in rec["fit"]["provisional"]}
        self.assertIn("psu", kinds)
        self.assertIn("bench_test", kinds)
        self.assertEqual([c["slot"] for c in rec["considerations"]], ["psu", "case"])
        self.assertNotIn("psu", rec["slots"])
        self.assertNotIn("case", rec["slots"])
        self.assertGreater(rec["economics"]["considerations_budget"], 0)

    def test_bios_dependency_is_provisional_not_a_fit(self):
        feed = [listing("cpu-5600", "cpu", "Ryzen 5 5600", 7000), listing("mobo-b450", "mobo", "MSI B450 Tomahawk Max", 6000),
                listing("gpu-3070", "gpu", "RTX 3070", 24000)]
        rec = plan(feed, [OWNED_DDR4])["recommendation"]
        self.assertEqual(rec["fit"]["status"], "needs_verification")
        self.assertFalse(rec["fit"]["verified"])
        self.assertIn("bios", {p["kind"] for p in rec["fit"]["provisional"]})

    def test_inputs_are_not_modified(self):
        feed, items = copy.deepcopy(AM4_FEED), [copy.deepcopy(OWNED_DDR4)]
        plan(feed, items)
        self.assertEqual(feed, AM4_FEED)
        self.assertEqual(items, [OWNED_DDR4])


class PlatformTests(unittest.TestCase):
    def test_conflicting_platforms_never_combine(self):
        feed = [listing("cpu-7600", "cpu", "Ryzen 5 7600", 13000), listing("mobo-b650", "mobo", "MSI B650 Tomahawk", 12000),
                listing("cpu-5600", "cpu", "Ryzen 5 5600", 7000), listing("mobo-b550", "mobo", "MSI B550 Tomahawk", 8500),
                listing("gpu-3070", "gpu", "RTX 3070", 24000)]
        out = plan(feed, [OWNED_DDR4])
        for b in [out["recommendation"]] + out["alternatives"]:
            plats = {b["slots"][s].get("platform") for s in ("cpu", "mobo") if b["slots"][s]["source"] != "missing"}
            self.assertEqual(len(plats), 1, b["slots"])
            self.assertNotEqual(b["fit"]["status"], "conflict")
        rec = out["recommendation"]
        self.assertEqual(rec["platform"], "AM4")
        self.assertEqual(rec["slots"]["ram"]["source"], "owned")

    def test_ddr5_platform_does_not_consume_ddr4_ram(self):
        feed = [listing("cpu-7600", "cpu", "Ryzen 5 7600", 13000), listing("mobo-b650", "mobo", "MSI B650 Tomahawk", 12000),
                listing("gpu-3070", "gpu", "RTX 3070", 24000)]
        rec = plan(feed, [OWNED_DDR4])["recommendation"]
        self.assertEqual(rec["platform"], "AM5")
        self.assertEqual(rec["slots"]["ram"]["source"], "missing")
        self.assertIn("DDR5", rec["slots"]["ram"]["target"])
        self.assertEqual(rec["owned_item_ids"], [])
        self.assertEqual(rec["economics"]["profit_status"], "incomplete_build")

    def test_sodimm_listing_is_excluded(self):
        feed = AM4_FEED[:1] + [listing("ram-so", "ram", "32GB DDR4 SODIMM laptop", 4000)]
        out = plan(feed, [])
        self.assertIn("ram-so", {e["listing_id"] for e in out["excluded_listings"]})
        self.assertEqual(out["recommendation"]["slots"]["ram"]["source"], "missing")


class EligibilityTests(unittest.TestCase):
    def test_expired_and_ineligible_listings_are_excluded(self):
        feed = [listing("gpu-old", "gpu", "RTX 3080", 20000, minutes=-1),
                listing("gpu-bad", "gpu", "RTX 3080 Ti", 20000, eligible=False),
                listing("gpu-ok", "gpu", "RTX 3060 12GB", 17000)]
        out = plan(feed, [OWNED_DDR4])
        self.assertEqual(out["recommendation"]["slots"]["gpu"]["listing_id"], "gpu-ok")
        reasons = {e["listing_id"]: e["reason"] for e in out["excluded_listings"]}
        self.assertEqual(reasons["gpu-old"], "Deal decision expired.")
        self.assertEqual(reasons["gpu-bad"], "Deal decision is not eligible.")

    def test_expiry_is_judged_at_now(self):
        feed = [listing("gpu-ok", "gpu", "RTX 3060 12GB", 17000, minutes=10)]
        later = shopping_plan.recommend_build(feed, [], now=NOW + timedelta(minutes=11), sold_builds=[])
        self.assertEqual(later["status"], "empty")

    def test_reserved_stock_is_not_consumed(self):
        reserved = item("ram1", "ram", "Corsair Vengeance LPX 32GB DDR4 3200", quantity=2, capacity_gb=16,
                        reservations=[{"id": "r1", "build_key": "other", "qty": 2}])
        out = plan(AM4_FEED, [reserved])
        self.assertNotEqual(out["recommendation"]["slots"]["ram"]["source"], "owned")
        self.assertEqual(out["excluded_stock"][0]["reason"], "All units are reserved.")

    def test_expired_reservation_frees_stock(self):
        lapsed = item("ram1", "ram", "Corsair Vengeance LPX 32GB DDR4 3200", quantity=2, capacity_gb=16,
                      reservations=[{"id": "r1", "build_key": "other", "qty": 2, "expires_at": iso(NOW - timedelta(hours=1))}])
        rec = plan(AM4_FEED, [lapsed])["recommendation"]
        self.assertEqual(rec["slots"]["ram"]["source"], "owned")

    def test_ordered_failed_and_installed_stock_are_skipped(self):
        rows = [item("g1", "gpu", "RTX 3080", stage="ordered"), item("g2", "gpu", "RTX 3080", stage="failed"),
                item("g3", "gpu", "RTX 3080", status="in_build")]
        out = plan([], rows)
        self.assertEqual(out["status"], "empty")
        self.assertEqual({e["item_id"] for e in out["excluded_stock"]}, {"g1", "g2", "g3"})


class MultiplicityTests(unittest.TestCase):
    def test_duplicate_listing_counted_once(self):
        feed = AM4_FEED + [listing("gpu-3070", "gpu", "RTX 3070", 24000)]
        out = plan(feed, [OWNED_DDR4])
        self.assertEqual([e["reason"] for e in out["excluded_listings"] if e["listing_id"] == "gpu-3070"],
                         ["Duplicate listing."])
        ids = out["recommendation"]["listing_ids"]
        self.assertEqual(len(ids), len(set(ids)))

    def test_one_item_per_slot_and_owned_preferred(self):
        rows = [OWNED_DDR4, item("ram2", "ram", "G.Skill Ripjaws 16GB DDR4", quantity=2, capacity_gb=8, unit_cost=15.0),
                item("gpu1", "gpu", "RTX 3060 12GB", unit_cost=150.0)]
        feed = AM4_FEED + [listing("ram-l", "ram", "Corsair 32GB (2x16GB) DDR4", 4000)]
        rec = plan(feed, rows)["recommendation"]
        self.assertEqual(rec["slots"]["gpu"]["source"], "owned")
        self.assertEqual(rec["slots"]["ram"]["source"], "owned")
        self.assertEqual(len(rec["owned_item_ids"]), 2)
        self.assertEqual(sorted(rec["purchase_slots"]), ["cpu", "mobo"])

    def test_alternatives_are_distinct(self):
        out = plan(AM4_FEED, [OWNED_DDR4], alternatives=3)
        sigs = [tuple(b["listing_ids"]) for b in [out["recommendation"]] + out["alternatives"]]
        self.assertEqual(len(sigs), len(set(sigs)))
        self.assertTrue(out["alternatives"])

    def test_search_is_bounded(self):
        feed = [listing(f"gpu-{i}", "gpu", "RTX 3060 12GB", 17000 + i) for i in range(30)]
        feed += [listing(f"cpu-{i}", "cpu", "Ryzen 5 5600", 7000 + i) for i in range(30)]
        feed += [listing(f"mobo-{i}", "mobo", "MSI B550 Tomahawk", 8500 + i) for i in range(30)]
        out = plan(feed, [OWNED_DDR4], max_options=4, node_limit=40)
        self.assertTrue(out["search"]["truncated"])
        self.assertLessEqual(out["search"]["combinations_evaluated"], 40)
        rec = out["recommendation"]
        self.assertEqual(rec["slots"]["cpu"]["listing_id"], "cpu-0")
        self.assertEqual(rec["slots"]["mobo"]["listing_id"], "mobo-0")


class EmptyTests(unittest.TestCase):
    def test_nothing_in(self):
        out = plan([], [])
        self.assertEqual(out["status"], "empty")
        self.assertIsNone(out["recommendation"])
        self.assertEqual(out["alternatives"], [])
        json.dumps(out)

    def test_only_owned_ram_lists_missing_slots_with_budgets(self):
        out = plan([], [OWNED_DDR4])
        rec = out["recommendation"]
        self.assertEqual(out["status"], "partial")
        self.assertEqual(sorted(rec["missing_slots"]), ["cpu", "gpu", "mobo"])
        for s in rec["missing_slots"]:
            self.assertEqual(rec["slots"][s]["source"], "missing")
            self.assertGreater(rec["slots"][s]["estimated_budget"], 0)
        self.assertIsNone(rec["economics"]["profit"])


if __name__ == "__main__":
    unittest.main()
