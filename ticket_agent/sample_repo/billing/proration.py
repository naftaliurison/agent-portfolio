"""Refunds for subscriptions cancelled part-way through a month."""
from datetime import date

DAYS_IN_MONTH = 30


def unused_days(cancel_date: date) -> int:
    """Days left in the month after the cancellation day."""
    return DAYS_IN_MONTH - cancel_date.day


def prorated_refund_cents(monthly_price_cents: int, cancel_date: date) -> int:
    """Refund for the unused part of the month, in whole cents."""
    return round(monthly_price_cents * unused_days(cancel_date) / DAYS_IN_MONTH)
