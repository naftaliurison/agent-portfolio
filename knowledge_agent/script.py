"""What the fake model was recorded to do, keyed by job. (The demo's stand-in replies are in data/answers.json.)

Only the model's choices are recorded: which facts it proposes from the chat
log and how it words each question. The checks on those facts, who is asked,
and what a reply changes in the graph all run for real.
"""

SCRIPTS = {
    # Reading the chat log. The first proposal names an area that does not exist and is refused.
    "extract:chat-platform": [
        {"tools": [{"name": "record_fact", "input": {
            "area": "Billing pipeline", "attribute": "schedule", "value": "daily at 02:00 UTC",
            "said_by": "Osei Lund", "said_on": "2026-11-18"}}]},
        {"tools": [
            {"name": "record_fact", "input": {
                "area": "Billing export", "attribute": "schedule", "value": "daily at 02:00 UTC",
                "said_by": "Osei Lund", "said_on": "2026-11-18"}},
            {"name": "record_fact", "input": {
                "area": "Mobile app", "attribute": "minimum ios version", "value": "iOS 17",
                "said_by": "Tamsin Reyes", "said_on": "2026-11-18"}},
        ]},
        {"text": "Recorded 2 facts. Wren's idea about the rate limit is a plan, not a fact, so I left it out."},
    ],
    # Wording the questions. Who gets asked, and about what, was decided by code before this.
    "draft:atlas-api/rate-limit": [
        {"tools": [{"name": "send_question", "input": {"question": (
            "Hi Wren, the handbook says the Atlas API rate limit is 500 requests per minute, but MER-311 "
            "(closed 14 October) says 1000. Which is right today?")}}]},
        {"text": "Queued."},
    ],
    "draft:platform-on-call/rotation": [
        {"tools": [{"name": "send_question", "input": {"question": (
            "Hi Dana, the handbook (last edited 10 February) says the Platform on-call rotation is weekly. "
            "Is that still the case?")}}]},
        {"text": "Queued."},
    ],
}
