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
from tests.inventory_fixtures import with_decision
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
        self.assertEqual(lf["max_buy_price"], lf["max_item_price"])
        self.assertEqual(lf["max_auction_bid"], lf["max_item_price"])
        self.assertLess(lf["max_item_price"], lf["max_landed_cost"])
        self.assertLess(lf["max_offer_price"], lf["max_item_price"])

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
        # The scanner's deal_decision is the only fixed price gate. Confidence, shipping and
        # local flip figures without an eligible decision never alert.
        deals = [
            {
                "item_id": "low1", "title": "RTX 3070", "price": 150.0, "shipping": 0.0, "tax": 11.25,
                "profit": 80.0, "confidence": "low", "flip_ready": True, "shipping_unknown": False,
            },
            {
                "item_id": "ship1", "title": "RTX 3070", "price": 150.0, "shipping": 0.0, "tax": 11.25,
                "profit": 80.0, "confidence": "high", "flip_ready": True, "shipping_unknown": True,
                "deal_decision": {"eligible": False, "reasons": ["shipping unknown"]},
            },
            {
                "item_id": "ok1", "title": "EVGA RTX 3070 8GB", "price": 180.0, "shipping": 10.0, "tax": 14.25,
                "profit": 5.0, "parts_value": 209.0, "confidence": "high", "flip_ready": True,
                "shipping_unknown": False,
                "parts": [{"part": "gpu", "model": "RTX 3070 8GB", "value": 209.0, "confidence": "high", "kind": "active_bin"}],
                "deal_decision": {
                    "eligible": True, "variant": "RTX 3070 8GB", "delivered_cents": 19000, "market_cents": 24000,
                    "discount_pct": 20.83, "sample_count": 11, "max_delivered_cents": 21600,
                    "expires_at": "2999-01-01T00:00:00Z", "condition_evidence": ["Seller: works perfectly"],
                },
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
        self.assertIn("Delivered", field_names)
        self.assertIn("Market", field_names)
        self.assertIn("Limit", field_names)

        msg = alerts.build_email_message(cands, {}, "a@b.com", "a@b.com")
        plain = msg.get_body(preferencelist=("plain",)).get_content()
        self.assertIn("$190.00 delivered, 20.8% below $240.00", plain)
        self.assertIn("Limit $216.00 delivered", plain)
        self.assertIn("Estimated local build profit +$165 (estimate only", plain)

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
        live = [with_decision(x) for x in live]
        matches = inventory.suggest_purchases(items, live, triage_state={"dismissed": {}, "bought": {}})
        self.assertEqual([m["item_id"] for m in matches], ["mb1"])
        # Still missing a GPU, so completes_build must stay False until all 4 core slots are covered.
        self.assertFalse(matches[0]["completes_build"])
        items_with_gpu = items + [
            inventory.normalize_item({"category": "gpu", "name": "EVGA RTX 3070 8GB", "quantity": 1, "unit_cost": 200.0})
        ]
        matches_full = inventory.suggest_purchases(items_with_gpu, live, triage_state={"dismissed": {}, "bought": {}})
        # All 4 core slots are covered, but a Ryzen 5000 CPU on a B550 board needs a BIOS check,
        # so the listing cannot claim to complete the build.
        self.assertTrue(matches_full[0]["core_covered"])
        self.assertFalse(matches_full[0]["completes_build"])
        self.assertEqual(matches_full[0]["fit_status"], "needs_verification")
        self.assertTrue(any("BIOS" in c["reason"] for c in matches_full[0]["fit_checks"]))
        # A Ryzen 3000 CPU is supported on B550's launch BIOS, so the combination is verified.
        items_3600 = [it for it in items_with_gpu if it["category"] != "cpu"] + [
            inventory.normalize_item({"category": "cpu", "name": "Ryzen 5 3600", "quantity": 1, "unit_cost": 60.0})
        ]
        matches_3600 = inventory.suggest_purchases(items_3600, live, triage_state={"dismissed": {}, "bought": {}})
        self.assertTrue(matches_3600[0]["completes_build"])


class TestFlipMachineRound2(unittest.TestCase):
    # --- Rank 1: Local-flip false signals, phantom parts, extras exclusion, ECC RAM, buy limits ---

    def test_empty_box_and_no_gpu_do_not_produce_phantom_local_profit(self):
        search = {"name": "GPU", "parts": ["gpu"], "required": ["gpu"]}
        empty_box = scanner.score_listing({"title": "EMPTY BOX RTX 3070 8GB", "price": 25.0, "shipping": 5.0}, search)
        self.assertFalse(empty_box["local_flip"]["applicable"])
        self.assertFalse(empty_box["is_local_deal"])
        self.assertEqual(empty_box["local_profit"], 0.0)

        combo_search = {"name": "Combo", "combo": True, "parts": ["cpu", "mobo", "ram", "gpu"], "required": ["cpu", "mobo"]}
        no_gpu = scanner.score_listing(
            {"title": "Ryzen 5 5600 + MSI B550 Tomahawk combo, no GPU, pairs great with RTX 3070", "price": 150.0, "shipping": 10.0},
            combo_search,
        )
        self.assertNotIn("gpu", {p["part"] for p in no_gpu["parts"]})
        self.assertTrue(any(m["part"] == "gpu" for m in no_gpu["local_flip"]["missing_for_build"]))
        self.assertLess(no_gpu["local_profit"], 160.0)

    def test_find_extras_respects_exclusions_and_complete_pc_on_desk(self):
        extras = scanner.find_extras({"title": "Ryzen 5 5600 + B550 combo no PSU no cooler no SSD"})
        self.assertEqual(extras, [])

        import deal_desk
        res = deal_desk.analyze(
            {"title": "Gaming PC Ryzen 5 5600 RTX 3060 12GB 16GB DDR4 1TB NVMe 650W", "price": 420.0, "shipping": 0.0},
            kind="pc",
        )
        lf = res["listing"]["local_flip"]
        self.assertTrue(lf["applicable"])
        missing_parts = {m["part"] for m in lf["missing_for_build"]}
        self.assertNotIn("mobo", missing_parts)
        self.assertNotIn("case", missing_parts)
        self.assertNotIn("psu", missing_parts)
        self.assertNotIn("cooler", missing_parts)
        self.assertGreater(lf["local_profit"], 100.0)

    def test_buy_limits_subtract_shipping_and_tax_and_cap_retail_single_ram(self):
        # High-shipping GPU: verify buying at max_item_price preserves target profit after tax + shipping.
        listing = {"title": "RTX 3070 8GB", "price": 150.0, "shipping": 100.0, "search": "GPU", "flip_ready": True}
        parts = [{"part": "gpu", "model": "RTX 3070 8GB", "value": 240.0}]
        lf = local_flip.estimate_local_flip(listing, parts, target_profit=120.0, sold_builds=[])
        landed_at_max = round((lf["max_item_price"] + 100.0) * (1.0 + config.SALES_TAX_RATE), 2)
        self.assertLessEqual(landed_at_max, lf["max_landed_cost"] + 0.05)
        self.assertLess(lf["max_item_price"], lf["max_landed_cost"] - 100.0)
        self.assertEqual(lf["headroom"], round(lf["max_item_price"] - 150.0, 2))

        # Ordinary retail-priced standalone 16GB DDR4 RAM must NOT fire as a local deal.
        ram_listing = {"title": "Corsair 16GB DDR4 3200", "price": 30.0, "shipping": 4.0, "search": "RAM", "flip_ready": True}
        ram_parts = [{"part": "ram", "model": "DDR4 Desktop 16GB", "value": 28.0}]
        lf_ram = local_flip.estimate_local_flip(ram_listing, ram_parts, sold_builds=[])
        self.assertFalse(lf_ram["is_local_deal"])
        self.assertLessEqual(lf_ram["max_landed_cost"], 28.0)

    def test_active_bin_rejects_ecc_server_rdimm_for_desktop_ram(self):
        self.assertFalse(active_bin.title_matches_model("ram", "DDR4 Desktop 16GB", "Samsung 16GB DDR4 2666 ECC Registered Server RDIMM"))
        self.assertFalse(active_bin.title_matches_model("ram", "DDR4 Desktop 16GB", "Crucial 16GB DDR4 3200 SO-DIMM Laptop RAM"))
        self.assertTrue(active_bin.title_matches_model("ram", "DDR4 Desktop 16GB", "Corsair Vengeance LPX 16GB (2x8GB) DDR4 3200 Desktop Memory"))

    # --- Rank 2: Compatibility & build-aware inventory valuation ---

    def test_ddr_dual_returns_unknown_and_board_ddr_governs_build_plan(self):
        self.assertIsNone(compat.ddr_compatible("DDR4", "DDR4/DDR5"))
        self.assertTrue(compat.ddr_compatible("DDR4/DDR5", "DDR4/DDR5"))
        self.assertFalse(compat.ddr_compatible("DDR4", "DDR5"))

        # i5-12400F + Z690 DDR5 + DDR4 RAM must NOT attach DDR4 RAM to the DDR5 board!
        items = [
            inventory.normalize_item({"category": "cpu", "name": "Core i5-12400F", "quantity": 1, "unit_cost": 100.0}),
            inventory.normalize_item({"category": "mobo", "name": "MSI PRO Z690-A DDR5", "quantity": 1, "unit_cost": 110.0}),
            inventory.normalize_item({"category": "ram", "name": "DDR4 3200 16GB Stick", "quantity": 2, "unit_cost": 20.0}),
        ]
        builds = inventory.suggest_builds(items)
        anchor_build = builds[0]
        self.assertFalse(any("DDR4" in s for s in anchor_build["owned_used"]))
        self.assertTrue(any(m["part"] == "RAM" and "DDR5" in m["target"] for m in anchor_build["missing_parts"]))
        self.assertTrue(any("incompatible" in w.lower() for w in anchor_build["compat_warnings"]))

    def test_ram_build_includes_owned_cost_and_kit_split_and_rename_redetects(self):
        with tempfile.TemporaryDirectory() as tmp:
            inv_path = os.path.join(tmp, "inventory.json")
            # Kit splitting: 32GB (2x16GB) entered as qty=1 @ $200 -> 2 sticks x 16GB @ $100/stick
            kit = inventory.add_item({"category": "ram", "name": "Corsair 32GB (2x16GB) DDR4 3200", "quantity": 1, "unit_cost": 200.0}, path=inv_path)
            self.assertEqual(kit["quantity"], 2)
            self.assertEqual(kit["capacity_gb"], 16)
            self.assertEqual(kit["unit_cost"], 100.0)

            builds = inventory.suggest_builds(inventory.load_inventory(inv_path))
            self.assertEqual(builds[0]["owned_cost"], 200.0)
            self.assertEqual(builds[0]["est_net_profit"], round(builds[0]["est_local_sale"] - builds[0]["total_build_cost"], 2))
            self.assertLess(builds[0]["est_net_profit"], 0.0)

            # Rename re-detection: B450 -> B650 updates AM4/DDR4 to AM5/DDR5
            mb = inventory.add_item({"category": "mobo", "name": "MSI B450 Tomahawk", "quantity": 1, "unit_cost": 60.0}, path=inv_path)
            self.assertEqual(mb["platform"], "AM4")
            self.assertEqual(mb["ram_type"], "DDR4")
            updated = inventory.update_item(mb["id"], {"name": "MSI B650 Tomahawk", "platform": "AM4"}, path=inv_path)
            self.assertEqual(updated["platform"], "AM5")
            self.assertEqual(updated["ram_type"], "DDR5")

            # Standalone RAM listing matches owned AM5 motherboard even though RAM has no platform token
            ram_listing = {
                "item_id": "ram5", "title": "G.Skill 32GB DDR5 6000 Desktop", "search": "RAM",
                "price": 60.0, "shipping": 0.0, "tax": 4.5, "parts_value": 85.0, "profit": 20.5,
                "confidence": "high", "parts": [{"part": "ram", "model": "DDR5 Desktop 32GB", "value": 85.0}],
                "flags": [],
            }
            recs = inventory.suggest_purchases([updated], [with_decision(ram_listing)], triage_state={"dismissed": {}, "bought": {}})
            self.assertEqual([r["item_id"] for r in recs], ["ram5"])
            self.assertIn("DDR5", recs[0]["reasons"][0])

    # --- Rank 3 & 4: Alerts ID gate, auction snipe gate, negative spread format, cache merge ---

    def test_alerts_local_flip_id_gate_and_auction_gate_and_signed_format(self):
        from datetime import datetime, timedelta, timezone
        soon = (datetime.now(timezone.utc) + timedelta(minutes=20)).isoformat()
        far = (datetime.now(timezone.utc) + timedelta(minutes=80)).isoformat()
        deals = [
            {
                # Low part-price confidence (chipset fallback mobo) MUST still alert on strong local flip!
                "item_id": "combo_lf", "title": "Ryzen 5 5600 + B550M Combo", "price": 115.0, "shipping": 5.0, "tax": 9.0,
                "parts_value": 120.0, "profit": -9.0, "confidence": "low", "flip_ready": True, "shipping_unknown": False,
                "parts": [
                    {"part": "cpu", "model": "Ryzen 5 5600", "value": 80.0, "confidence": "high", "kind": "exact"},
                    {"part": "mobo", "model": "B550M", "value": 40.0, "confidence": "low", "kind": "fallback"},
                ],
                "flags": ["Board brand and model unknown, priced as an average B550M board."],
                "local_flip": {
                    "applicable": True, "is_local_deal": True, "local_profit": 165.0, "local_roi_pct": 28.0,
                    "est_local_sale": 740.0, "total_build_cost": 575.0, "target_gpu": "RTX 3070", "target_platform": "AM4",
                    "max_item_price": 155.0, "max_buy_price": 155.0, "max_offer_price": 139.5, "max_auction_bid": 155.0, "headroom": 40.0,
                },
            },
            {
                # Far-out auction (80 min left) should NOT spam alert yet.
                "item_id": "auc_far", "title": "RTX 3070 8GB", "price": 50.0, "shipping": 10.0, "tax": 4.5,
                "buying_option": "AUCTION", "end_date": far, "flip_ready": True, "shipping_unknown": False,
                "parts": [{"part": "gpu", "model": "RTX 3070 8GB", "value": 220.0}],
                "flags": [],
                "local_flip": {"applicable": True, "max_auction_bid": 200.0, "local_profit": 250.0, "is_local_deal": True},
            },
            {
                # Closing-soon auction (20 min left, $100 headroom) SHOULD alert!
                "item_id": "auc_soon", "title": "RTX 3070 8GB", "price": 100.0, "shipping": 10.0, "tax": 8.25,
                "buying_option": "AUCTION", "end_date": soon, "flip_ready": True, "shipping_unknown": False,
                "parts": [{"part": "gpu", "model": "RTX 3070 8GB", "value": 220.0}],
                "flags": [],
                "local_flip": {
                    "applicable": True, "max_auction_bid": 200.0, "max_item_price": 200.0, "max_buy_price": 200.0,
                    "max_offer_price": 180.0, "est_local_sale": 740.0, "total_build_cost": 500.0,
                    "local_profit": 240.0, "local_roi_pct": 48.0, "headroom": 100.0, "is_local_deal": True,
                },
            },
        ]
        cands = alerts.filter_alert_candidates(deals, sent_map={}, triage_state={"dismissed": {}, "bought": {}})
        # A strong local flip estimate no longer bypasses the market rule; auctions keep their own gate.
        self.assertEqual({c["item_id"] for c in cands}, {"auc_soon"})

        # Signed formatting never prints "+$-9.00"
        self.assertEqual(alerts._signed(-9.0), "-$9.00")
        msg = alerts.build_email_message([deals[2]], {}, "a@b.com", "a@b.com")
        plain = msg.get_body(preferencelist=("plain",)).get_content()
        self.assertNotIn("+$-", plain)
        self.assertIn("Max auction bid $200.00", plain)

    def test_merge_into_scan_cache_and_central_api_usage(self):
        app_module.SCAN_CACHE["result"] = ([{"item_id": "old1", "title": "Old GPU", "profit": 10.0}], [], [])
        app_module.SCAN_CACHE["at"] = 100.0
        app_module.merge_into_scan_cache([{"item_id": "new1", "title": "Fast GPU", "profit": 50.0}])
        cached, _ = app_module.get_cached_only()
        ids = [d["item_id"] for d in cached[0]]
        self.assertIn("new1", ids)
        self.assertIn("old1", ids)

        before = ebay_api.get_api_usage()["calls"]
        fake_resp = mock.MagicMock(status_code=200)
        with mock.patch("ebay_api.requests.request", return_value=fake_resp):
            ebay_api.request_with_retry("GET", "https://api.ebay.com/buy/browse/v1/item/get_item_by_legacy_id")
        self.assertEqual(ebay_api.get_api_usage()["calls"], before + 1)

    # --- Rank 5: Connected build allocation, release, sold, extras capture & price calibration ---

    def test_connected_build_allocation_and_closed_loop_calibration(self):
        with tempfile.TemporaryDirectory() as tmp:
            inv_path = os.path.join(tmp, "inventory.json")
            bld_path = os.path.join(tmp, "builds.json")

            gpu = inventory.add_item({"category": "gpu", "name": "EVGA RTX 3070 8GB", "quantity": 1, "unit_cost": 210.0}, path=inv_path)
            ram = inventory.add_item({"category": "ram", "name": "DDR4 3200 16GB Stick", "quantity": 4, "unit_cost": 15.0}, path=inv_path)

            # Allocate 1 GPU + 2 of 4 RAM sticks into a build
            bld = inventory.add_build({
                "name": "Ryzen 5 5600 + RTX 3070 Build",
                "status": "building",
                "item_ids": [{"id": gpu["id"], "qty": 1}, {"id": ram["id"], "qty": 2}],
                "extra_cost": 240.0,
            }, path=bld_path, inv_path=inv_path)
            self.assertEqual(bld["parts_cost"], 240.0)
            self.assertEqual(bld["gpu_model"], "RTX 3070")
            avail = inventory.available_items(inventory.load_inventory(inv_path))
            # GPU is allocated (unavailable); 2 RAM sticks remain available on shelf
            self.assertEqual(len(avail), 1)
            self.assertEqual(avail[0]["quantity"], 2)

            # Deleting an unsold build releases its parts back to available
            self.assertTrue(inventory.delete_build(bld["id"], path=bld_path, inv_path=inv_path))
            avail_after = inventory.available_items(inventory.load_inventory(inv_path))
            self.assertTrue(any(it["category"] == "gpu" for it in avail_after))

            # Closed-loop calibration: 2 realized RTX 3070 sales at $820 and $860 pull sale base up from $740
            sold_builds = [
                {"status": "sold", "gpu_model": "RTX 3070", "sale_price": 820.0},
                {"status": "sold", "gpu_model": "RTX 3070", "sale_price": 860.0},
            ]
            cal_base, src, cnt = local_flip.get_calibrated_sale_base("RTX 3070", sold_builds=sold_builds)
            self.assertEqual(src, "calibrated")
            self.assertEqual(cnt, 2)
            self.assertGreater(cal_base, 790.0)

    def test_triage_bought_captures_detected_extras(self):
        with tempfile.TemporaryDirectory() as tmp:
            inv_path = os.path.join(tmp, "inventory.json")
            tri_path = os.path.join(tmp, "triage.json")
            app_module.app.testing = True
            client = app_module.app.test_client()
            with mock.patch.object(inventory, "INVENTORY_FILE", inv_path), \
                 mock.patch.object(triage, "TRIAGE_FILE", tri_path):
                r = client.post("/api/triage/bought", json={
                    "item_id": "desk-extra-1",
                    "title": "Gaming PC Ryzen 5 5600 + RTX 3060",
                    "landed_cost": 400.0,
                    "parts": [
                        {"part": "cpu", "model": "Ryzen 5 5600", "value": 90.0},
                        {"part": "gpu", "model": "RTX 3060 12GB", "value": 210.0},
                    ],
                    "extras": [
                        {"name": "Power supply", "model": "650W Gold"},
                        {"name": "Storage", "model": "1TB NVMe"},
                    ],
                })
                self.assertEqual(r.status_code, 200)
                items = inventory.load_inventory(inv_path)
                cats = {it["category"] for it in items}
                self.assertEqual(cats, {"cpu", "gpu", "psu", "storage"})


if __name__ == "__main__":
    unittest.main()
