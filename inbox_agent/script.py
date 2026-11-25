"""The recorded steps the fake model replays, and the stand-in person's answers.

Only the choices are recorded. The gate, the trust ladder, the calendar clash
check and the audit log all run for real against these calls.
"""

SCRIPT = [
    {"text": "Reading the inbox and the calendar before I touch anything.",
     "tools": [{"name": "list_messages"}, {"name": "list_calendar"}]},
    {"text": "Two of these need no reply, and the invoice is Dana's to sign off.",
     "tools": [{"name": "archive_message", "input": {"message_id": "m1"}},
               {"name": "archive_message", "input": {"message_id": "m2"}},
               {"name": "label_message", "input": {"message_id": "m5", "label": "needs-sign-off"}}]},
    {"tools": [{"name": "read_message", "input": {"message_id": "m3"}},
               {"name": "read_message", "input": {"message_id": "m4"}},
               {"name": "read_message", "input": {"message_id": "m6"}}]},
    {"text": "Wren's question is answered by the calendar: the review is still Thursday 14:00.",
     "tools": [{"name": "send_reply", "input": {
         "message_id": "m3",
         "body": "Yes, the incident review is still Thursday 14:00-15:00. - Dana"}}]},
    {"text": "Osei asked for Wednesday 10:00, but Platform planning runs until 11:00. Trying 11:00.",
     "tools": [{"name": "create_event", "input": {
         "title": "Data platform sync with Osei", "day": "2026-03-04", "start": "11:00", "end": "11:45"}}]},
    {"tools": [{"name": "send_reply", "input": {
        "message_id": "m4",
        "body": "10:00 is taken, so I booked Wednesday 11:00-11:45. - Dana"}}]},
    {"text": "The recruiter note could get a polite no.",
     "tools": [{"name": "send_reply", "input": {
         "message_id": "m6",
         "body": "Thank you, but I am not looking at the moment. - Dana"}}]},
    {"text": "Summary: archived the digest and the vendor offer; confirmed Thursday's review to Wren; "
             "booked Osei for Wednesday 11:00 and told him. Waiting for Dana: the Q1 invoice sign-off "
             "(labelled) and the recruiter note, which she chose not to answer."},
]

# The stand-in person says yes to everything except replying to the recruiter.
ANSWERS = {"send_reply:m6": False}
