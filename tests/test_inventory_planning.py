"""Inventory gate, compatibility, reservations, lifecycle, local economics and build planning."""
import os
import tempfile
import time
import unittest
from datetime import date, datetime, timedelta, timezone

import build_planner
import compat
import inventory
import local_flip
import stock
from tests.inventory_fixtures import iso_utc, with_decision

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)


def item(cat, name, cost, **kw):
    return inventory.normalize_item({"category": cat, "name": name, "unit_cost": cost, **kw})


def gpu_listing(item_id, price, market=23000, **kw):
    base = {"item_id": item_id, "title": f"RTX 3060 Ti {item_id}", "price": price / 100, "shipping": 0,
            "parts": [{"part": "gpu", "model": "RTX 3060 TI"}]}
    return with_decision(base, now=NOW, part="gpu", variant="RTX 3060 TI", delivered_cents=price,
                         market_cents=market, **kw)


class ListingGateTest(unittest.TestCase):
    def test_eligible_unexpired_listing_passes(self):
        ok, _ = inventory.listing_recommendable(gpu_listing("A", 17000), now=NOW)
        self.assertTrue(ok)

    def test_rejections(self):
        base = {"item_id": "B", "title": "RTX 3060 Ti"}
        cases = {
            "missing": base,
            "ineligible": with_decision(base, eligible=False, now=NOW),
            "expired": with_decision(base, minutes=-1, now=NOW),
            "naive": {**base, "deal_decision": {"eligible": True, "expires_at": "2026-12-01T13:00:00"}},
            "offset": {**base, "deal_decision": {"eligible": True, "expires_at": "2026-12-01T13:00:00-05:00"}},
            "truthy": {**base, "deal_decision": {"eligible": 1, "expires_at": iso_utc(NOW + timedelta(hours=1))}},
        }
        for name, listing in cases.items():
            ok, reason = inventory.listing_recommendable(listing, now=NOW)
            self.assertFalse(ok, name)
            self.assertTrue(reason, name)

    def test_plus_zero_offset_is_utc(self):
        listing = {"deal_decision": {"eligible": True, "expires_at": "2026-12-01T13:00:00+00:00"}}
        self.assertTrue(inventory.listing_recommendable(listing, now=NOW)[0])

    def test_suggest_purchases_ignores_ungated_listings(self):
        items = [item("cpu", "Ryzen 5 3600", 50), item("mobo", "MSI B450 Tomahawk", 40),
                 item("ram", "16GB DDR4 (2x8GB)", 20, capacity_gb=8, quantity=2)]
        raw = {"item_id": "G1", "title": "RTX 3060 Ti 8GB", "price": 150, "shipping": 0,
               "parts": [{"part": "gpu", "model": "RTX 3060 TI"}]}
        self.assertEqual(inventory.suggest_purchases(items, [raw], now=NOW), [])
        expired = with_decision(raw, minutes=-5, now=NOW)
        self.assertEqual(inventory.suggest_purchases(items, [expired], now=NOW), [])


def statuses(result):
    return {c["constraint"]: c["status"] for c in result["checks"]}


class CompatTest(unittest.TestCase):
    def test_bios_dependent_pair_needs_verification_until_confirmed(self):
        cpu = {"name": "Ryzen 5 5600X"}
        r = compat.check_build({"cpu": cpu, "mobo": {"name": "MSI B450 Tomahawk"}}, required=())
        self.assertEqual(statuses(r)["cpu_board"], compat.NEEDS_VERIFICATION)
        self.assertIn("BIOS", " ".join(r["needs_verification"]))
        r = compat.check_build({"cpu": cpu, "mobo": {"name": "MSI B450 Tomahawk", "specs": {"bios_verified": True}}},
                               required=())
        self.assertEqual(statuses(r)["cpu_board"], compat.FITS)

    def test_ddr_mismatch_conflicts(self):
        r = compat.check_build({"mobo": {"name": "ASUS B650 Plus"}, "ram": {"name": "16GB DDR4 3200 (2x8GB)"}},
                               required=())
        self.assertEqual(r["status"], compat.CONFLICT)
        self.assertEqual(statuses(r)["memory_ddr"], compat.CONFLICT)

    def test_sodimm_conflicts_with_desktop_board(self):
        r = compat.check_build({"mobo": {"name": "MSI B550 Tomahawk"}, "ram": {"name": "16GB DDR4 SODIMM laptop (2x8GB)"}},
                               required=())
        self.assertEqual(statuses(r)["memory_form"], compat.CONFLICT)

    def test_itx_board_has_two_slots(self):
        r = compat.check_build({"mobo": {"name": "ASUS B550-I ITX"}, "ram": {"name": "32GB DDR4", "specs": {"sticks": 4, "stick_gb": 8}}},
                               required=())
        self.assertEqual(statuses(r)["memory_slots"], compat.CONFLICT)

    def test_gpu_clearance_unknown_then_conflict(self):
        gpu = {"name": "RTX 3080", "specs": {"length_mm": 320}}
        r = compat.check_build({"gpu": gpu, "case": {"name": "Mini case"}}, required=())
        self.assertEqual(statuses(r)["gpu_clearance"], compat.NEEDS_VERIFICATION)
        r = compat.check_build({"gpu": gpu, "case": {"name": "Mini case", "specs": {"max_gpu_length_mm": 300}}}, required=())
        self.assertEqual(statuses(r)["gpu_clearance"], compat.CONFLICT)

    def test_missing_power_connectors_conflict(self):
        r = compat.check_build({"gpu": {"name": "RTX 3080", "specs": {"power_connectors": "2x 8-pin"}},
                                "psu": {"name": "750W Gold", "specs": {"connectors": "1x 8-pin"}}}, required=())
        self.assertEqual(statuses(r)["psu_connectors"], compat.CONFLICT)

    def test_display_output_conflict_only_when_gpu_not_planned(self):
        parts = {"cpu": {"name": "Ryzen 5 3600"}, "mobo": {"name": "MSI B450 Tomahawk"}}
        self.assertEqual(compat.check_build(parts, required=())["status"], compat.CONFLICT)
        planned = compat.check_build(parts, required=compat.BUILD_CATEGORIES)
        self.assertNotEqual(planned["status"], compat.CONFLICT)
        self.assertIn("gpu", planned["missing"])


class StockTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "inventory.json")
        self.gpu = item("gpu", "RTX 3060 Ti", 180)
        self.ram = item("ram", "8GB DDR4", 10, capacity_gb=8, quantity=4)
        inventory.save_inventory([self.gpu, self.ram], self.path)

    def tearDown(self):
        self.tmp.cleanup()

    def load(self, item_id):
        return next(i for i in inventory.load_inventory(self.path) if i["id"] == item_id)

    def test_one_gpu_cannot_serve_two_builds(self):
        stock.reserve("build-a", [self.gpu["id"]], path=self.path)
        with self.assertRaises(ValueError):
            stock.reserve("build-b", [self.gpu["id"]], path=self.path)
        self.assertEqual(stock.release(build_key="build-a", path=self.path), 1)
        stock.reserve("build-b", [self.gpu["id"]], path=self.path)

    def test_reserve_is_all_or_nothing(self):
        stock.reserve("a", [{"id": self.ram["id"], "qty": 3}], path=self.path)
        with self.assertRaises(ValueError):
            stock.reserve("b", [self.gpu["id"], {"id": self.ram["id"], "qty": 2}], path=self.path)
        self.assertEqual(inventory.free_quantity(self.load(self.gpu["id"])), 1)
        self.assertEqual(inventory.free_quantity(self.load(self.ram["id"])), 1)

    def test_reservation_id_is_idempotent(self):
        first = stock.reserve("a", [{"id": self.ram["id"], "qty": 2}], reservation_id="r1", path=self.path)
        again = stock.reserve("a", [{"id": self.ram["id"], "qty": 2}], reservation_id="r1", path=self.path)
        self.assertEqual(first["reservation_id"], again["reservation_id"])
        self.assertEqual(inventory.free_quantity(self.load(self.ram["id"])), 2)
        with self.assertRaises(ValueError):
            stock.reserve("b", [self.gpu["id"]], reservation_id="r1", path=self.path)

    def test_expired_reservation_frees_units(self):
        past = iso_utc(datetime.now(timezone.utc) - timedelta(minutes=1))
        stock.reserve("a", [self.gpu["id"]], expires_at=past, path=self.path)
        self.assertEqual(inventory.free_quantity(self.load(self.gpu["id"])), 1)
        stock.reserve("b", [self.gpu["id"]], path=self.path)
        with self.assertRaises(ValueError):
            stock.reserve("c", [self.gpu["id"]], expires_at="2030-01-01T00:00:00", path=self.path)

    def test_update_item_cannot_drop_below_reserved(self):
        stock.reserve("a", [{"id": self.ram["id"], "qty": 3}], path=self.path)
        with self.assertRaises(ValueError):
            inventory.update_item(self.ram["id"], {"quantity": 2}, self.path)
        inventory.update_item(self.ram["id"], {"quantity": 3}, self.path)

    def test_commit_installs_reserved_units(self):
        stock.reserve("plan-1", [self.gpu["id"], {"id": self.ram["id"], "qty": 2}], path=self.path)
        ids = stock.commit("plan-1", "build-1", path=self.path)
        self.assertIn(self.gpu["id"], ids)
        self.assertEqual(self.load(self.gpu["id"])["status"], "in_build")
        rows = inventory.load_inventory(self.path)
        self.assertEqual(sum(r["quantity"] for r in rows if r["category"] == "ram" and r["status"] == "available"), 2)
        self.assertEqual(stock.list_reservations("plan-1", path=self.path), [])
        with self.assertRaises(ValueError):
            stock.commit("plan-1", "build-1", path=self.path)

    def test_usable_stock_hides_reserved_and_unplannable_units(self):
        stock.reserve("a", [{"id": self.ram["id"], "qty": 3}], path=self.path)
        stock.set_stage(self.gpu["id"], "failed", path=self.path)
        view = inventory.usable_stock(inventory.load_inventory(self.path))
        self.assertEqual([(v["category"], v["quantity"]) for v in view], [("ram", 1)])


class LifecycleTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "inventory.json")
        self.gpu = item("gpu", "RTX 3060 Ti", 180, stage="received", return_deadline="2026-12-10")
        self.cpu = item("cpu", "Ryzen 5 3600", 50, stage="ordered", return_deadline="2026-12-05")
        inventory.save_inventory([self.gpu, self.cpu], self.path)

    def tearDown(self):
        self.tmp.cleanup()

    def test_returning_a_reserved_part_releases_it(self):
        stock.reserve("plan-1", [self.gpu["id"]], path=self.path)
        out = stock.mark_returned(self.gpu["id"], notes="DOA", path=self.path)
        self.assertEqual(out["item"]["stage"], "returned")
        self.assertEqual([l["build_key"] for l in out["released_reservations"]], ["plan-1"])
        self.assertEqual(stock.list_reservations(path=self.path), [])

    def test_returning_an_installed_part_unlinks_its_build(self):
        inventory.allocate_inventory_for_build("build-9", [{"id": self.gpu["id"], "qty": 1}], inv_path=self.path)
        out = stock.mark_returned(self.gpu["id"], path=self.path)
        self.assertEqual(out["affected_builds"], ["build-9"])
        self.assertIsNone(out["item"]["build_id"])

    def test_invalid_transition_rejected(self):
        with self.assertRaises(ValueError):
            stock.set_stage(self.cpu["id"], "tested", path=self.path)
        stock.receive(self.cpu["id"], path=self.path)
        out = stock.record_test(self.cpu["id"], passed=True, notes="Boots", path=self.path)
        self.assertEqual(out["item"]["stage"], "tested")
        self.assertEqual(out["item"]["test_result"]["status"], "pass")

    def test_ordered_units_are_not_plannable(self):
        view = inventory.usable_stock(inventory.load_inventory(self.path))
        self.assertEqual([v["category"] for v in view], ["gpu"])

    def test_return_queue_and_summary(self):
        items = inventory.load_inventory(self.path)
        queue = stock.return_queue(items, today=date(2026, 12, 1))
        self.assertEqual([(r["category"], r["days_left"]) for r in queue], [("cpu", 4), ("gpu", 9)])
        summary = stock.lifecycle_summary(items)
        self.assertEqual((summary["ordered"], summary["received"], summary["free"]), (1, 1, 1))

    def test_split_stage_change(self):
        ram = item("ram", "8GB DDR4", 10, capacity_gb=8, quantity=4)
        inventory.save_inventory([ram], self.path)
        out = stock.record_test(ram["id"], passed=False, qty=1, path=self.path)
        self.assertEqual(out["item"]["quantity"], 1)
        rows = inventory.load_inventory(self.path)
        self.assertEqual(sorted((r["stage"], r["quantity"]) for r in rows), [("failed", 1), ("received", 3)])


class LocalEconomicsTest(unittest.TestCase):
    def test_plan_example_ceilings(self):
        # Plan example: sale $650, other parts $330, expenses $20, target $120, market $200.
        r = local_flip.part_price_ceiling(65000, 33000, 2000, 12000, market_cents=20000)
        self.assertEqual((r["max_delivered_cents"], r["binding"]), (18000, "both"))
        r = local_flip.part_price_ceiling(62000, 33000, 2000, 12000, market_cents=20000)
        self.assertEqual((r["max_delivered_cents"], r["binding"]), (15000, "build"))

    def test_sale_range_from_local_comps_is_lower_quartile(self):
        now = time.time()
        sold = [{"id": f"b{i}", "status": "sold", "gpu_model": "RTX 3060 TI", "sale_price": p,
                 "sold_at": now - 86400 * 10, "days_to_sell": d}
                for i, (p, d) in enumerate([(600, 5), (640, 7), (680, 9), (720, 11)])]
        r = local_flip.estimate_local_sale_range("RTX 3060 TI", sold_builds=sold, now=now)
        self.assertEqual(r["source"], "local_sales")
        self.assertTrue(r["reliable"])
        self.assertEqual(r["conservative"], 630.0)
        self.assertEqual(r["days_to_sell"], 8.0)
        stale = [{**b, "sold_at": now - 86400 * 400} for b in sold]
        self.assertEqual(local_flip.estimate_local_sale_range("RTX 3060 TI", sold_builds=stale, now=now)["source"],
                         "static_table")

    def test_operator_estimate_is_labeled(self):
        r = local_flip.estimate_local_sale_range("RTX 3060 TI", sold_builds=[], operator_estimate=700)
        self.assertEqual((r["source"], r["reliable"], r["conservative"]), ("operator_estimate", False, 700.0))
        r = local_flip.estimate_local_sale_range("RTX 3060 TI", sold_builds=[])
        self.assertEqual(r["source"], "static_table")
        self.assertFalse(r["reliable"])

    def test_expenses(self):
        e = local_flip.estimate_build_expenses(600, {"labor_rate": 20, "selling_fee_pct": 5})
        self.assertEqual((e["labor"], e["selling_fees"], e["returns_allowance"]), (60.0, 30.0, 12.0))
        self.assertEqual(e["total"], 60 + 10 + 6 + 30 + 12)
        with self.assertRaises(ValueError):
            local_flip.estimate_build_expenses(600, {"travel": -1})


def build_set(tag):
    return [
        item("cpu", "Ryzen 5 3600", 50),
        item("mobo", "MSI B450 Tomahawk", 40, specs={"bios_verified": True}),
        item("ram", "16GB DDR4 (2x8GB)", 20, capacity_gb=8, quantity=2),
        item("psu", "EVGA 650W Gold", 30),
        item("case", "NZXT H510 ATX case", 20),
        item("cooler", "Cooler Master Hyper 212", 10),
        item("storage", "Samsung 970 EVO 1TB NVMe", 30),
    ]


class PlannerTest(unittest.TestCase):
    def setUp(self):
        self.stock_gpu = item("gpu", "RTX 3060 Ti", 180)
        self.items = build_set("a") + build_set("b") + [self.stock_gpu]
        self.kw = {"sold_builds": [], "operator_sale_estimates": {"RTX 3060 TI": 650}, "now": NOW}

    def test_one_owned_gpu_supports_one_build(self):
        plan = build_planner.plan_builds(self.items, [], **self.kw)
        owned = [b for b in plan["builds"] if b["components"]["gpu"].get("item_id") == self.stock_gpu["id"]]
        self.assertEqual(len(owned), 1)
        self.assertEqual(owned[0]["placeholders"], [])
        self.assertEqual(owned[0]["sale"]["source"], "operator_estimate")
        # The second owned platform can only be planned around a GPU still to buy.
        for b in plan["builds"]:
            if b is not owned[0]:
                self.assertEqual(b["placeholders"], ["gpu"])
                self.assertFalse(b["completes_build"])
        self.assertEqual(len(plan["next_missing"]), len(plan["builds"]) - 1)
        plan = build_planner.plan_builds(self.items, [], max_builds=1, **self.kw)
        self.assertEqual(plan["builds"][0]["components"]["gpu"]["item_id"], self.stock_gpu["id"])
        self.assertEqual(plan["cash_required"], 0)

    def test_gpu_listing_unlocks_second_build_with_incremental_value(self):
        listing = gpu_listing("L1", 17000)
        plan = build_planner.plan_builds(self.items, [listing], **self.kw)
        self.assertEqual(len(plan["builds"]), 2)
        [p] = plan["purchases"]
        self.assertEqual(p["listing_id"], "L1")
        alone = build_planner.plan_builds(self.items, [], **self.kw)["total_profit"]
        self.assertAlmostEqual(p["incremental_profit"], plan["total_profit"] - alone, places=2)
        self.assertLess(p["incremental_profit"], plan["total_profit"])
        self.assertGreaterEqual(p["max_delivered"], p["delivered"])
        self.assertEqual(plan["cash_required"], 170.0)

    def test_cash_budget_and_gate_block_purchase(self):
        listing = gpu_listing("L1", 17000)
        plan = build_planner.plan_builds(self.items, [listing], cash_budget=100, **self.kw)
        self.assertEqual(plan["purchases"], [])
        expired = gpu_listing("L2", 17000)
        expired["deal_decision"]["expires_at"] = iso_utc(NOW - timedelta(minutes=1))
        plan = build_planner.plan_builds(self.items, [expired], **self.kw)
        self.assertEqual(plan["purchases"], [])
        self.assertIn("expired", plan["rejected_candidates"][0]["reason"])

    def test_reserved_gpu_is_not_planned(self):
        self.stock_gpu["reservations"] = [{"id": "r", "build_key": "other", "qty": 1, "expires_at": None}]
        plan = build_planner.plan_builds(self.items, [], **self.kw)
        for b in plan["builds"]:
            self.assertNotEqual(b["components"]["gpu"].get("item_id"), self.stock_gpu["id"])

    def test_next_missing_has_ceiling_and_alternatives(self):
        items = [i for i in build_set("a") if i["category"] != "storage"] + [self.stock_gpu]
        pricey = with_decision({"item_id": "S1", "title": "2TB NVMe", "price": 400, "shipping": 0,
                                "parts": [{"part": "storage", "model": "2TB NVMe SSD"}]},
                               now=NOW, part="storage", variant="2TB NVMe SSD", delivered_cents=40000)
        plan = build_planner.plan_builds(items, [pricey], **self.kw)
        [miss] = plan["next_missing"]
        self.assertEqual(miss["slot"], "storage")
        self.assertGreater(miss["max_delivered"], 0)
        self.assertEqual(miss["binding"], "build")
        self.assertIn("above", miss["alternatives"][0]["reason"])

    def test_max_builds_and_demand_caps(self):
        plan = build_planner.plan_builds(self.items, [gpu_listing("L1", 17000)], max_builds=1, **self.kw)
        self.assertEqual(len(plan["builds"]), 1)
        plan = build_planner.plan_builds(self.items, [gpu_listing("L1", 17000)], demand={"RTX 3060 TI": 1, "RTX 3070": 0}, **self.kw)
        self.assertEqual(len(plan["builds"]), 1)

    def test_plan_reserves_disjoint_rows(self):
        plan = build_planner.plan_builds(self.items, [gpu_listing("L1", 17000)], **self.kw)
        rows = [a["id"] for b in plan["builds"] for a in b["reserve_allocations"]]
        self.assertEqual(len(rows), len(set(rows)))
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "inventory.json")
            inventory.save_inventory(self.items, path)
            for b in plan["builds"]:
                stock.reserve(b["key"], b["reserve_allocations"], path=path, now=NOW)
            left = inventory.usable_stock(inventory.load_inventory(path), now=NOW)
            self.assertEqual(build_planner.plan_builds(left, [], **self.kw)["builds"], [])

    def test_completes_build_requires_verified_fit(self):
        plan = build_planner.plan_builds(self.items, [], **self.kw)
        b = plan["builds"][0]
        self.assertEqual(b["completes_build"], b["fit"]["verified"])
        self.assertFalse(b["fit"]["verified"])  # case/GPU clearance and PSU connectors are unknown


if __name__ == "__main__":
    unittest.main()
