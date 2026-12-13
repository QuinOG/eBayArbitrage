import csv
import os
import shutil
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone

import market_comps

NOW = datetime(2026, 12, 12, 15, 0, tzinfo=timezone.utc)
TODAY = NOW.date()


def sale(**kw):
    row = {"sale_id": "1", "sale_date": "2026-12-10", "source": "product_research", "part": "gpu",
           "price": "200.00", "shipping": "10.00", "currency": "USD", "region": "US", "condition": "Used",
           "quantity": "1", "format": "auction", "title": "EVGA RTX 3060 12GB XC Gaming"}
    row.update(kw)
    return row


class ImportTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.path = os.path.join(self.dir, "sold_comps.csv")

    def test_valid_sale_is_stored_with_model_from_title(self):
        report = market_comps.import_rows([sale()], path=self.path, today=TODAY)
        self.assertEqual(report["added"], 1)
        [row] = market_comps.read_comps(self.path)
        self.assertEqual((row["model"], row["price"], row["shipping"], row["condition"]),
                         ("RTX 3060 12GB", "200.00", "10.00", "used"))

    def test_rejects_unusable_sales(self):
        cases = {
            "best offer": sale(format="best_offer"),
            "unknown format": sale(format="unknown"),
            "no date": sale(sale_date=""),
            "future": sale(sale_date="2026-12-20"),
            "shipping": sale(shipping=""),
            "new": sale(condition="New"),
            "lot": sale(quantity="2"),
            "damaged": sale(title="EVGA RTX 3060 12GB artifacts for parts"),
            "bundle": sale(title="RTX 3060 12GB bundle with PSU"),
            "currency": sale(currency="CAD"),
            "variant unknown": sale(title="NVIDIA RTX 3060 graphics card"),
            "conflict": sale(model="RTX 3060 Ti 8GB"),
        }
        for name, row in cases.items():
            with self.subTest(name):
                report = market_comps.import_rows([row], path=self.path, today=TODAY)
                self.assertEqual(report["added"], 0, report)
                self.assertEqual(sum(report["rejected"].values()), 1)

    def test_duplicates_are_dropped(self):
        market_comps.import_rows([sale()], path=self.path, today=TODAY)
        report = market_comps.import_rows([sale(), sale(sale_id="2")], path=self.path, today=TODAY)
        self.assertEqual((report["added"], report["duplicates"]), (1, 1))
        no_id = sale(sale_id="")
        market_comps.import_rows([no_id], path=self.path, today=TODAY)
        self.assertEqual(market_comps.import_rows([no_id], path=self.path, today=TODAY)["duplicates"], 1)

    def test_csv_import_maps_export_headers(self):
        src = os.path.join(self.dir, "export.csv")
        with open(src, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["Item ID", "Date Sold", "Listing Title", "Sold Price", "Shipping Cost", "Condition",
                        "Quantity Sold", "Listing Format"])
            w.writerow(["9", "Dec 10, 2026", "MSI RTX 3060 Ti Ventus 2X 8GB", "$210.00", "$0.00", "Pre-owned", "1",
                        "Fixed price"])
        report = market_comps.import_csv(src, path=self.path, part="gpu", today=TODAY)
        self.assertEqual(report["added"], 1, report)
        self.assertEqual(market_comps.read_comps(self.path)[0]["model"], "RTX 3060 Ti")

    def test_sales_clean_import_keeps_only_ok_rows_with_known_price(self):
        src = os.path.join(self.dir, "gpu_sales_clean.csv")
        with open(src, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["sold_date", "brand", "model", "price", "shipping", "total", "format", "status", "title"])
            w.writerow(["2026-12-10", "NVIDIA", "RTX 3060 12GB", "200", "0.0", "200", "buy_it_now", "ok", "EVGA RTX 3060 12GB"])
            w.writerow(["2026-12-10", "NVIDIA", "RTX 3060 12GB", "150", "0.0", "150", "best_offer", "ok", "Zotac RTX 3060 12GB"])
            w.writerow(["2026-12-10", "", "", "50", "0.0", "50", "auction", "junk", "RTX 3060 12GB for parts"])
        report = market_comps.import_sales_clean("gpu", src, path=self.path, today=TODAY)
        self.assertEqual(report["added"], 1, report)


class SnapshotTest(unittest.TestCase):
    def rows(self, totals, newest=1, step=2):
        return [{"sale_id": str(i), "sale_date": TODAY - timedelta(days=newest + i * step), "total_cents": t}
                for i, t in enumerate(totals)]

    def snap(self, rows):
        return market_comps.snapshot("gpu", "RTX 3060 12GB", now=NOW, comps=rows)

    def test_credible_median_and_validity(self):
        s = self.snap(self.rows([19000, 19500, 20000, 20000, 20001, 20500, 21000, 21000]))
        self.assertTrue(s["credible"], s["reasons"])
        self.assertEqual(s["market_cents"], 20000)  # (20000 + 20001) // 2, rounded down
        self.assertEqual((s["sample_count"], s["low_cents"], s["high_cents"]), (8, 19000, 21000))
        self.assertEqual(s["newest_sale_date"], "2026-12-11")
        self.assertEqual(s["valid_until"], "2026-12-19T00:00:00Z")  # newest sale + 8 days
        self.assertTrue(s["snapshot_id"])

    def test_window_counts_only_recent_thirty_days(self):
        rows = self.rows([20000] * 7) + [{"sale_id": "old", "sale_date": TODAY - timedelta(days=31), "total_cents": 20000}]
        s = self.snap(rows)
        self.assertEqual((s["sample_count"], s["reasons"]), (7, ["comps_insufficient"]))

    def test_needs_a_sale_within_seven_days(self):
        self.assertIn("comps_stale", self.snap(self.rows([20000] * 8, newest=8, step=1))["reasons"])
        self.assertTrue(self.snap(self.rows([20000] * 8, newest=7, step=1))["credible"])

    def test_dispersion_limit(self):
        tight = self.snap(self.rows([17600, 18000, 19000, 20000, 20000, 21000, 22000, 22400]))
        self.assertTrue(tight["credible"], tight)
        wide = self.snap(self.rows([10000, 12000, 15000, 20000, 20000, 25000, 28000, 30000]))
        self.assertIn("comps_too_dispersed", wide["reasons"])

    def test_no_data(self):
        self.assertEqual(self.snap([])["reasons"], ["no_market_data"])

    def test_reads_file(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        path = os.path.join(d, "c.csv")
        rows = [sale(sale_id=str(i), sale_date=(TODAY - timedelta(days=i)).isoformat()) for i in range(1, 9)]
        self.assertEqual(market_comps.import_rows(rows, path=path, today=TODAY)["added"], 8)
        s = market_comps.snapshot("gpu", "RTX 3060 12GB", now=NOW, path=path)
        self.assertTrue(s["credible"], s["reasons"])
        self.assertEqual(s["market_cents"], 21000)

    def test_center_floor_uses_middle_3_at_15_and_middle_5_at_25(self):
        # n=15: sorted middle 3 are indices 6, 7, 8 -> (19000 + 20000 + 22000) // 3 = 20333
        vals15 = [10000] * 6 + [19000, 20000, 22000] + [30000] * 6
        self.assertEqual(market_comps._center_floor(vals15), 20333)
        # n=25: sorted middle 5 are indices 10..14 -> (18000+19000+20000+21000+23000) // 5 = 20200
        vals25 = [10000] * 10 + [18000, 19000, 20000, 21000, 23000] + [30000] * 10
        self.assertEqual(market_comps._center_floor(vals25), 20200)


class CentsTest(unittest.TestCase):
    def test_to_cents(self):
        self.assertEqual(market_comps.to_cents("$1,234.565"), 123457)
        self.assertEqual(market_comps.to_cents(0.1 + 0.2), 30)
        self.assertIsNone(market_comps.to_cents("nan"))
        self.assertIsNone(market_comps.to_cents(""))

    def test_parse_date(self):
        self.assertEqual(market_comps.parse_date("2026-12-10T23:00:00-05:00"), date(2026, 12, 11))


class ActiveBinSnapshotTest(unittest.TestCase):
    def test_active_bin_fallback_and_sold_cap(self):
        from unittest import mock
        import active_bin
        import config
        rec = {"value": 210.0, "raw_floor": 247.06, "sales": 6, "confidence": "high",
               "fetched_at": (NOW - timedelta(hours=2)).timestamp()}
        with mock.patch.object(config, "ACTIVE_BIN_ENABLED", True), \
             mock.patch.object(active_bin, "get_cached", return_value=rec):
            snap = market_comps.active_bin_snapshot("gpu", "RTX 3060 12GB", now=NOW)
            self.assertTrue(snap["credible"])
            self.assertEqual(snap["source"], "active_bin")
            self.assertEqual(snap["market_cents"], 21000)
            self.assertEqual(snap["sample_count"], 6)
            self.assertEqual(snap["qualified_sales"], 0)
            capped = market_comps.active_bin_snapshot(
                "gpu", "RTX 3060 12GB", now=NOW,
                sold_fallback={"sample_count": 4, "market_cents": 19500},
            )
            self.assertEqual(capped["market_cents"], 19500)
            self.assertIsNone(market_comps.active_bin_snapshot("gpu", "RTX 4090", now=NOW))


class QualifiedSalesTest(unittest.TestCase):
    def rows(self, totals, newest=1, step=1):
        return [{"sale_id": str(i), "sale_date": TODAY - timedelta(days=newest + i * step), "total_cents": t}
                for i, t in enumerate(totals)]

    def test_no_trim_below_five_sales(self):
        rows = self.rows([5000, 20000, 20000, 80000])
        kept = market_comps.filter_qualified_rows(rows)
        self.assertEqual(len(kept), 4)

    def test_trims_outside_half_to_double_median_at_five_or_more(self):
        # Median of 10 sales is 20000; bounds are [10000, 40000] inclusive.
        totals = [9999, 10000, 19000, 20000, 20000, 20000, 20000, 21000, 40000, 40001]
        snap = market_comps.snapshot("gpu", "RTX 3060 12GB", now=NOW, comps=self.rows(totals))
        self.assertEqual(snap["raw_window_count"], 10)
        self.assertEqual(snap["outliers_removed"], 2)
        self.assertEqual(snap["sample_count"], 8)
        self.assertEqual(snap["qualified_sales"], 8)
        self.assertEqual(snap["low_cents"], 10000)
        self.assertEqual(snap["high_cents"], 40000)
        self.assertEqual(snap["source"], "sold_comps")

    def test_trim_dropping_below_five_leaves_unverified(self):
        # 5 raw sales: median 20000, bounds [10000, 40000]; 2 outliers cut -> 3 qualified remain.
        totals = [5000, 19000, 20000, 21000, 50000]
        snap = market_comps.snapshot("gpu", "RTX 3060 12GB", now=NOW, comps=self.rows(totals))
        self.assertEqual(snap["qualified_sales"], 3)
        self.assertEqual(snap["outliers_removed"], 2)
        self.assertEqual(snap["market_cents"], 20000)


if __name__ == "__main__":
    unittest.main()
