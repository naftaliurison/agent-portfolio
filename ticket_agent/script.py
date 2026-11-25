"""The recorded steps the fake model replays for ISSUE-142.

The choices are recorded. The file writes, the test runs (including the failing
one in the middle) and the refused tool call all really happen.
"""

NEW_TESTS = '''"""Tests for billing.proration."""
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

    # ISSUE-142: months that are not 30 days long.
    def test_last_day_of_january_refunds_nothing(self):
        self.assertEqual(prorated_refund_cents(3100, date(2026, 1, 31)), 0)

    def test_half_of_february(self):
        self.assertEqual(prorated_refund_cents(2800, date(2026, 2, 14)), 1400)

    def test_leap_day_refunds_nothing(self):
        self.assertEqual(prorated_refund_cents(2900, date(2028, 2, 29)), 0)


if __name__ == "__main__":
    unittest.main()
'''

FIXED_CODE = '''"""Refunds for subscriptions cancelled part-way through a month."""
import calendar
from datetime import date


def days_in_month(day: date) -> int:
    """Length of the month that `day` falls in (28 to 31)."""
    return calendar.monthrange(day.year, day.month)[1]


def unused_days(cancel_date: date) -> int:
    """Days left in the month after the cancellation day."""
    return days_in_month(cancel_date) - cancel_date.day


def prorated_refund_cents(monthly_price_cents: int, cancel_date: date) -> int:
    """Refund for the unused part of the month, in whole cents."""
    return round(monthly_price_cents * unused_days(cancel_date) / days_in_month(cancel_date))
'''

SCRIPT = [
    {"text": "Looking at the repository before changing anything.",
     "tools": [{"name": "list_files"}]},
    {"tools": [{"name": "read_file", "input": {"path": "billing/proration.py"}},
               {"name": "read_file", "input": {"path": "tests/test_proration.py"}}]},
    {"text": "The code treats every month as 30 days, and the tests only cover 30-day months. "
             "First, tests that show the bug.",
     "tools": [{"name": "write_file", "input": {"path": "tests/test_proration.py", "content": NEW_TESTS}},
               {"name": "run_tests"}]},
    {"text": "Three failures, matching the report. Checking how this file got here.",
     "tools": [{"name": "run_shell", "input": {"command": "git log --oneline -5 billing/proration.py"}}]},
    {"text": "No shell in this run; not needed. Using the real length of the month instead of 30.",
     "tools": [{"name": "write_file", "input": {"path": "billing/proration.py", "content": FIXED_CODE}},
               {"name": "run_tests"}]},
    {"text": "Cause: `billing/proration.py` assumed every month has 30 days, so refunds were wrong in "
             "28-, 29- and 31-day months and went negative on the 31st. Fix: use the real length of the "
             "month from the standard library's `calendar.monthrange`. Added three tests (31 January, "
             "14 February, leap day) that failed before the change and pass after it. Existing tests "
             "still pass. No new dependencies."},
]
