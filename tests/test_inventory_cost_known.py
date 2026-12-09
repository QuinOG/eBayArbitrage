"""A $0 part cost is either free or never entered. Only an explicit flag marks it free."""
import unittest

import inventory


class CostKnownTest(unittest.TestCase):
    def item(self, **body):
        return inventory.normalize_item({"category": "gpu", "name": "RTX 3060 12GB", **body})

    def test_zero_cost_without_flag_is_unknown(self):
        self.assertFalse(self.item(unit_cost=0)["cost_known"])
        self.assertFalse(self.item()["cost_known"])

    def test_zero_cost_marked_free_is_known(self):
        self.assertTrue(self.item(unit_cost=0, cost_known=True)["cost_known"])

    def test_any_positive_cost_is_known(self):
        self.assertTrue(self.item(unit_cost=120)["cost_known"])
        self.assertTrue(self.item(unit_cost=120, cost_known=False)["cost_known"])


if __name__ == "__main__":
    unittest.main()
