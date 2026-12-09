import os
import tempfile
import unittest
from unittest import mock

import active_bin
import alerts
import app as app_module
import compat
import config
import ebay_api
import inventory
import local_flip
import scanner
import triage


class TestFlipMachineCore(unittest.TestCase):
    # --- #5: Pricing & inventory bug fixes ---

    def test_make_part_preserves_quantity_and_gpu_memory_preserves_ddr4(self):
        row = scanner.make_part("cpu", "Ryzen 5 5600", {"value": 85.0, "sales": 10, "confidence": "high", "kind": "exact", "priced_as": "Ryzen 5 5600"}, quantity=3)
        self.assertEqual(row["quantity"], 3)
        self.assertEqual(row["value"], 255.0)

        cleaned = scanner.GPU_MEMORY.sub(r"\1", "Gaming PC RTX 3070 16GB DDR4 3200")
        self.assertIn("16GB DDR4", cleaned)

    def test_active_bin_rejects_attached_ti_and_no_display_and_negative_caches(self):
        self.assertFalse(active_bin.title_matches_model("gpu", "RTX 3060 12GB", "EVGA NVIDIA RTX 3060Ti 8GB GPU"))
        self.assertFalse(active_bin.title_matches_model("gpu", "RTX 3070 8GB", "MSI RTX 3070 8GB no display"))
        self.assertFalse(active_bin.title_matches_model("gpu", "RTX 3070 8GB", "ASUS RTX 3070 8GB no signal"))

        with tempfile.TemporaryDirectory() as tmp:
            db = os.path.join(tmp, "bin_cache.db")
            active_bin.save_cached("gpu", "RTX 9999", {
                "value": -1.0,
                "raw_floor": 0.0,
                "sales": 1,
                "confidence": "none",
                "discount": 0.15,
                "fetched_at": active_bin.time.time(),
                "samples": [],
            }, db_path=db)
            self.assertIsNone(active_bin.get_cached("gpu", "RTX 9999", db_path=db))
            self.assertTrue(active_bin.is_cached_or_missed("gpu", "RTX 9999", db_path=db))

    def test_apply_mobo_build_cap_is_idempotent(self):
        parts = [
            {"part": "cpu", "model": "Core i5-10400", "value": 50.0},
            {"part": "mobo", "model": "ASUS B460", "value": 130.0},
        ]
        flags = []
        scanner.apply_mobo_build_cap(parts, flags, force=True)
        scanner.apply_mobo_build_cap(parts, flags, force=True)
        cap_flags = [f for f in flags if f.startswith("Motherboard build value capped at ")]
        self.assertEqual(len(cap_flags), 1)
        self.assertEqual(parts[1]["value"], 100.0)

    def test_triage_bought_is_idempotent_and_validates_cost(self):
        with tempfile.TemporaryDirectory() as tmp:
            inv_path = os.path.join(tmp, "inventory.json")
            tri_path = os.path.join(tmp, "triage.json")
            app_module.app.testing = True
            client = app_module.app.test_client()
            with mock.patch.object(inventory, "INVENTORY_FILE", inv_path), \
                 mock.patch.object(triage, "TRIAGE_FILE", tri_path):
                bad = client.post("/api/triage/bought", json={"item_id": "999", "landed_cost": "NaN"})
                self.assertEqual(bad.status_code, 400)

                payload = {
                    "item_id": "555123",
                    "title": "Ryzen 5 5600X + MSI B550M",
                    "landed_cost": 160.0,
                    "parts": [
                        {"part": "cpu", "model": "Ryzen 5 5600X", "value": 90.0, "quantity": 1},
                        {"part": "mystery", "model": "Mystery Box", "value": 10.0, "quantity": 1},
                    ],
                }
                r1 = client.post("/api/triage/bought", json=payload)
                self.assertEqual(r1.status_code, 200)
                ids1 = r1.get_json()["added_inventory_ids"]
                self.assertEqual(len(ids1), 2)

                # Second call with same item_id must NOT duplicate inventory
                r2 = client.post("/api/triage/bought", json=payload)
                self.assertEqual(r2.status_code, 200)
                self.assertTrue(r2.get_json().get("already_bought"))
                self.assertEqual(r2.get_json()["added_inventory_ids"], ids1)

                items = inventory.load_inventory(inv_path)
                self.assertEqual(len(items), 2)
                cats = {it["name"]: it["category"] for it in items}
                self.assertEqual(cats["Mystery Box"], "other")

    # --- #1: Local PC flip valuation ---

    def test_local_flip_valuation_and_buy_limits(self):
        listing = {"title": "EVGA RTX 3070 8GB XC3", "price": 210.0, "shipping": 10.0, "search": "GPU", "flip_ready": True}
        parts = [{"part": "gpu", "model": "RTX 3070 8GB", "value": 240.0, "confidence": "high"}]
        lf = local_flip.estimate_local_flip(listing, parts)
        self.assertTrue(lf["applicable"])
        self.assertEqual(lf["target_gpu"], "RTX 3070")
        self.assertGreater(lf["est_local_sale"], 650.0)
        self.assertGreater(lf["local_profit"], 80.0)
        self.assertGreater(lf["max_buy_price"], 0.0)
        self.assertLess(lf["max_offer_price"], lf["max_buy_price"])
        self.assertLess(lf["max_auction_bid"], lf["max_buy_price"])

    # --- #2: Fast-lane targeted sourcing ---

    def test_search_listings_forwards_q_and_price_filter(self):
        fake_resp = mock.MagicMock(status_code=200)
        fake_resp.json.return_value = {"itemSummaries": [], "total": 0}
        with mock.patch("ebay_api.api_headers", return_value={"Authorization": "Bearer test"}), \
             mock.patch("ebay_api.request_with_retry", return_value=fake_resp) as req:
            ebay_api.search_listings("27386", q="(rtx 3070,rtx 4060)", max_price=500, limit=80)
        params = req.call_args.kwargs["params"]
        self.assertEqual(params["q"], "(rtx 3070,rtx 4060)")
        self.assertIn("price:[..500]", params["filter"])
        self.assertIn("priceCurrency:USD", params["filter"])
        self.assertEqual(params["limit"], 80)

    # --- #4: High-confidence alerts with pre-calculated buy limits ---

    def test_alerts_gate_low_confidence_and_include_buy_limits(self):
        deals = [
            {
                "item_id": "low1", "title": "RTX 3070", "price": 150.0, "shipping": 0.0, "tax": 11.25,
                "profit": 80.0, "confidence": "low", "flip_ready": True, "shipping_unknown": False,
            },
            {
                "item_id": "ship1", "title": "RTX 3070", "price": 150.0, "shipping": 0.0, "tax": 11.25,
                "profit": 80.0, "confidence": "high", "flip_ready": True, "shipping_unknown": True,
            },
            {
                "item_id": "ok1", "title": "EVGA RTX 3070 8GB", "price": 180.0, "shipping": 10.0, "tax": 14.25,
                "profit": 5.0, "parts_value": 209.0, "confidence": "high", "flip_ready": True,
                "shipping_unknown": False,
                "parts": [{"part": "gpu", "model": "RTX 3070 8GB", "value": 209.0, "confidence": "high", "kind": "active_bin"}],
                "local_flip": {
                    "applicable": True, "is_local_deal": True, "local_profit": 165.0, "local_roi_pct": 28.0,
                    "est_local_sale": 740.0, "total_build_cost": 575.0, "target_gpu": "RTX 3070", "target_platform": "AM4",
                    "max_buy_price": 249.0, "max_offer_price": 219.12, "max_auction_bid": 221.63,
                },
            },
        ]
        cands = alerts.filter_alert_candidates(deals, sent_map={}, triage_state={"dismissed": {}, "bought": {}})
        self.assertEqual([c["item_id"] for c in cands], ["ok1"])

        embed = alerts.build_discord_embed(cands[0])
        field_names = [f["name"] for f in embed["fields"]]
        self.assertIn("Max Buy (BIN)", field_names)
        self.assertIn("Max Best Offer", field_names)
        self.assertIn("Max Auction Bid", field_names)

        msg = alerts.build_email_message(cands, {}, "a@b.com", "a@b.com")
        plain = msg.get_body(preferencelist=("plain",)).get_content()
        self.assertIn("Max BIN $249.00", plain)
        self.assertIn("Max Offer $219.12", plain)
        self.assertIn("Max Bid $221.63", plain)

    # --- #3: Compatibility catalog & inventory-driven scanner ---

    def test_compat_parses_suffixed_cpus_and_mobos(self):
        self.assertEqual(compat.detect_specs("AMD Ryzen 5 5600X", "cpu")["platform"], "AM4")
        self.assertEqual(compat.detect_specs("AMD Ryzen 7 7800X3D", "cpu")["platform"], "AM5")
        self.assertEqual(compat.detect_specs("Intel Core i5-12400F", "cpu")["platform"], "LGA1700")
        self.assertEqual(compat.detect_specs("MSI B550M PRO-VDH WIFI", "mobo")["platform"], "AM4")
        self.assertEqual(compat.detect_specs("ASUS PRIME B650M-A AX", "mobo")["platform"], "AM5")
        self.assertEqual(compat.detect_specs("ASUS PRIME B650M-A AX", "mobo")["ddr"], "DDR5")

    def test_inventory_suggest_builds_subtracts_owned_cost_and_matches_live_listings(self):
        items = [
            inventory.normalize_item({"category": "cpu", "name": "Ryzen 5 5600X", "quantity": 1, "unit_cost": 90.0}),
            inventory.normalize_item({"category": "ram", "name": "DDR4 3200 16GB Stick", "quantity": 2, "unit_cost": 20.0}),
        ]
        builds = inventory.suggest_builds(items)
        owned_build = builds[0]
        self.assertEqual(owned_build["owned_cost"], 130.0)
        self.assertEqual(owned_build["est_net_profit"], round(owned_build["est_local_sale"] - owned_build["total_build_cost"], 2))

        live = [
            {
                "item_id": "mb1",
                "title": "MSI B550M PRO-VDH WIFI Motherboard",
                "search": "Motherboard",
                "price": 65.0,
                "shipping": 5.0,
                "tax": 5.25,
                "parts_value": 80.0,
                "profit": 4.75,
                "confidence": "high",
                "flip_ready": True,
                "parts": [{"part": "mobo", "model": "MSI B550M PRO-VDH", "value": 80.0}],
                "flags": [],
            },
            {
                "item_id": "mb_bad",
                "title": "ASUS B650M-A DDR5 Motherboard",
                "search": "Motherboard",
                "price": 110.0,
                "shipping": 0.0,
                "tax": 8.25,
                "parts_value": 120.0,
                "profit": 1.75,
                "confidence": "high",
                "flip_ready": True,
                "parts": [{"part": "mobo", "model": "ASUS B650M-A", "value": 120.0}],
                "flags": [],
            },
        ]
        matches = inventory.suggest_purchases(items, live, triage_state={"dismissed": {}, "bought": {}})
        self.assertEqual([m["item_id"] for m in matches], ["mb1"])
        self.assertTrue(matches[0]["completes_build"])


if __name__ == "__main__":
    unittest.main()
