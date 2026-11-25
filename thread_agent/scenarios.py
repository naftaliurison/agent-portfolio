"""Four short threads, and the recorded steps the fake model replays when asked.

Each event is (time, author, text). An author of "WORLD" is a change made
outside the thread, straight in the release calendar.
"""

ASK = ("@agent Atlas 2.4 cannot ship this Thursday, QA needs more time. "
       "Can you move it to the first safe day next week?")

SCRIPT = [
    {"tools": [{"name": "list_releases"}]},
    {"tools": [{"name": "check_date", "input": {"release_id": "atlas-2.4", "day": "2026-03-09"}},
               {"name": "check_date", "input": {"release_id": "atlas-2.4", "day": "2026-03-10"}}]},
    {"tools": [{"name": "check_date", "input": {"release_id": "atlas-2.4", "day": "2026-03-11"}}]},
    {"tools": [{"name": "propose_date_change", "input": {
        "release_id": "atlas-2.4", "new_date": "2026-03-11",
        "reason": "QA needs more time; 9 and 10 March are in the quarter-close freeze"}}]},
    {"text": "Monday 9 and Tuesday 10 March are inside the payments quarter-close freeze. "
             "Wednesday 11 March is the first clear day, so I have proposed that. "
             "Nothing has changed yet."},
]

SCENARIOS = {
    "yes": {
        "title": "Someone else says yes (refused), then the asker says yes (applied)",
        "events": [
            ("10:00", "Wren Okafor", ASK),
            ("10:01", "Osei Lund", "yes"),
            ("10:02", "Wren Okafor", "yes"),
        ],
    },
    "no": {
        "title": "The asker says no (discarded)",
        "events": [
            ("10:00", "Wren Okafor", ASK),
            ("10:03", "Wren Okafor", "no"),
        ],
    },
    "expired": {
        "title": "The asker answers after the 10-minute window (expired)",
        "events": [
            ("10:00", "Wren Okafor", ASK),
            ("10:15", "Wren Okafor", "yes"),
        ],
    },
    "stale": {
        "title": "The calendar changes before the yes (re-check stops the apply)",
        "events": [
            ("10:00", "Wren Okafor", ASK),
            ("10:04", "WORLD", ("atlas-2.4", "2026-03-13",
                                "Dana Whitlock moves Atlas 2.4 to 2026-03-13 directly in the release calendar")),
            ("10:05", "Wren Okafor", "yes"),
        ],
    },
}
