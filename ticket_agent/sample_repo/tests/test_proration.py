"""Tests for billing.proration."""
import unittest
from datetime import date

from billing.proration import prorated_refund_cents


class ProratedRefundTests(unittest.TestCase):
    def test_half_of_a_30_day_month(self):
        self.assertEqual(prorated_refund_cents(3000, date(2026, 4, 15)), 1500)

    def test_last_day_of_a_30_day_month_refunds_nothing(self):
        self.assertEqual(prorated_refund_cents(3000, date(2026, 4, 30)), 0)

    def test_first_day_of_june(self):
        self.assertEqual(prorated_refund_cents(3000, date(2026, 6, 1)), 2900)


if __name__ == "__main__":
    unittest.main()
