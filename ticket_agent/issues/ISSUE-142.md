# ISSUE-142: Refunds are wrong outside 30-day months

Reported by: Support (Meridian Labs, an invented company)

A customer on the 31.00 plan cancelled on 31 January and our refund came out
as **minus 1.03**. Another on the 28.00 plan cancelled on 14 February and was
refunded 14.93 instead of 14.00.

Expected: the refund is the unused share of the month the customer actually
cancelled in. Cancelling on the last day of any month refunds nothing.

The code is in `billing/proration.py`. Please add tests that show the bug
before fixing it.
