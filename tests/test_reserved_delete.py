"""Deleting a reserved inventory row must not silently drop its stock holds."""
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import app
import inventory
import stock
from tests.inventory_fixtures import iso_utc

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)


def item(cat, name, cost, **kw):
    return inventory.normalize_item({"category": cat, "name": name, "unit_cost": cost, **kw})


class ScratchInventory(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "inventory.json")
        self.gpu = item("gpu", "RTX 3060 Ti", 180, quantity=2, stage="tested")
        self.ram = item("ram", "16GB DDR4 3200", 20, quantity=4, stage="tested")
        inventory.save_inventory([self.gpu, self.ram], self.path)

    def raw(self):
        with open(self.path, encoding="utf-8") as f:
            return f.read()

    def rows(self):
        return {it["id"]: it for it in inventory.load_inventory(self.path)}


class DeleteItemTest(ScratchInventory):
    def test_active_reservation_blocks_delete_and_writes_nothing(self):
        stock.reserve("am4-gaming", [{"id": self.gpu["id"], "qty": 1}], path=self.path)
        before = self.raw()
        with self.assertRaises(inventory.ReservedItemError) as ctx:
            inventory.delete_item(self.gpu["id"], path=self.path)
        self.assertIn("Release the reservation first", str(ctx.exception))
        self.assertIn('"am4-gaming"', str(ctx.exception))
        self.assertEqual(ctx.exception.item_id, self.gpu["id"])
        self.assertEqual([r["build_key"] for r in ctx.exception.holds], ["am4-gaming"])
        self.assertEqual(self.raw(), before)
        self.assertEqual(len(stock.list_reservations(path=self.path)), 1)

    def test_future_expiry_still_blocks(self):
        stock.reserve("am4", [self.gpu["id"]], expires_at=iso_utc(NOW + timedelta(hours=1)), path=self.path)
        with self.assertRaises(inventory.ReservedItemError):
            inventory.delete_item(self.gpu["id"], path=self.path, now=NOW)

    def test_expired_reservation_does_not_block(self):
        stock.reserve("am4", [self.gpu["id"]], expires_at=iso_utc(NOW - timedelta(minutes=1)), path=self.path)
        self.assertTrue(inventory.delete_item(self.gpu["id"], path=self.path, now=NOW))
        self.assertNotIn(self.gpu["id"], self.rows())

    def test_delete_after_release_succeeds(self):
        stock.reserve("am4", [self.gpu["id"]], path=self.path)
        self.assertEqual(stock.release(build_key="am4", path=self.path), 1)
        self.assertTrue(inventory.delete_item(self.gpu["id"], path=self.path))
        self.assertNotIn(self.gpu["id"], self.rows())

    def test_deleting_one_row_preserves_other_rows_holds(self):
        stock.reserve("am4", [{"id": self.ram["id"], "qty": 2}], path=self.path)
        self.assertTrue(inventory.delete_item(self.gpu["id"], path=self.path))
        rows = self.rows()
        self.assertEqual(list(rows), [self.ram["id"]])
        self.assertEqual(rows[self.ram["id"]]["quantity"], 4)
        lines = stock.list_reservations(path=self.path)
        self.assertEqual([(l["item_id"], l["build_key"], l["qty"]) for l in lines], [(self.ram["id"], "am4", 2)])

    def test_blocked_delete_preserves_every_row(self):
        stock.reserve("am4", [{"id": self.gpu["id"], "qty": 1}, {"id": self.ram["id"], "qty": 2}], path=self.path)
        with self.assertRaises(inventory.ReservedItemError):
            inventory.delete_item(self.ram["id"], path=self.path)
        rows = self.rows()
        self.assertEqual(set(rows), {self.gpu["id"], self.ram["id"]})
        self.assertEqual(len(stock.list_reservations(path=self.path)), 2)

    def test_missing_row_returns_false(self):
        self.assertFalse(inventory.delete_item("nope", path=self.path))


class DeleteRouteTest(ScratchInventory):
    def setUp(self):
        super().setUp()
        patch = mock.patch.object(inventory, "INVENTORY_FILE", self.path)
        patch.start()
        self.addCleanup(patch.stop)
        self.client = app.app.test_client()

    def test_reserved_delete_returns_409_with_guidance(self):
        stock.reserve("am4-gaming", [{"id": self.gpu["id"], "qty": 2}])
        res = self.client.delete(f"/api/inventory/{self.gpu['id']}")
        self.assertEqual(res.status_code, 409)
        body = res.get_json()
        self.assertEqual(body["code"], "reserved")
        self.assertEqual(body["item_id"], self.gpu["id"])
        self.assertIn("Release the reservation first", body["error"])
        self.assertEqual([(r["build_key"], r["qty"]) for r in body["reservations"]], [("am4-gaming", 2)])
        self.assertIn(self.gpu["id"], self.rows())
        self.assertEqual(len(stock.list_reservations()), 1)

    def test_expired_hold_allows_delete(self):
        stock.reserve("old", [self.gpu["id"]], expires_at=iso_utc(datetime.now(timezone.utc) - timedelta(minutes=5)))
        res = self.client.delete(f"/api/inventory/{self.gpu['id']}")
        self.assertEqual(res.status_code, 200)
        self.assertNotIn(self.gpu["id"], self.rows())

    def test_release_then_delete_keeps_other_holds(self):
        stock.reserve("am4", [{"id": self.gpu["id"], "qty": 1}])
        stock.reserve("other", [{"id": self.ram["id"], "qty": 1}])
        res = self.client.delete("/api/reservations", json={"build_key": "am4"})
        self.assertEqual(res.status_code, 200)
        res = self.client.delete(f"/api/inventory/{self.gpu['id']}")
        self.assertEqual(res.status_code, 200)
        self.assertEqual([(r["item_id"], r["build_key"]) for r in res.get_json()["reservations"]], [(self.ram["id"], "other")])

    def test_unknown_row_is_404(self):
        self.assertEqual(self.client.delete("/api/inventory/missing").status_code, 404)


if __name__ == "__main__":
    unittest.main()
