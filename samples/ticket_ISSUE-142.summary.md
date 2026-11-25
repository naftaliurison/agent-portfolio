# ISSUE-142: proposed change

**Issue:** Refunds are wrong outside 30-day months
**Tests after the change:** PASS: ran 6 tests (run by the harness, not reported by the model)
**Status:** ready for review

## Files changed
- `billing/proration.py` (+7 / -3)
- `tests/test_proration.py` (+10 / -0)

## What the agent says it did
Cause: `billing/proration.py` assumed every month has 30 days, so refunds were wrong in 28-, 29- and 31-day months and went negative on the 31st. Fix: use the real length of the month from the standard library's `calendar.monthrange`. Added three tests (31 January, 14 February, leap day) that failed before the change and pass after it. Existing tests still pass. No new dependencies.

## How the run was bounded
- Model: fake-model (recorded script, no API call)
- Turns: 6 of 12
- Spend: $0.0386 of $0.50
- Allowed tools: list_files, read_file, write_file, run_tests
- Calls to tools outside that list, refused: 1
- Loop ended because: done
