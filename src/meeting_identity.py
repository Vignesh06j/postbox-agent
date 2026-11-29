"""Conservative identity matching for confirmed local meetings."""

import re

from src.calendar_agent import interval


def topic_key(subject: str) -> str:
    subject = re.sub(r"^(?:(?:re|fw|fwd|reminder)\s*:\s*)+", "", subject.strip(), flags=re.I)
    return " ".join(re.findall(r"\w+", subject.casefold()))


def meeting_metadata(email: dict, inspection: dict) -> dict:
    return {"requester_email": inspection["sender"].casefold(),
            "source_message_id": email.get("message_id", ""),
            "meeting_topic": topic_key(email["subject"]),
            "calendar_uid": next((i["uid"] for i in inspection["invites"] if i.get("uid")), None)}


def match_meeting(email: dict, inspection: dict, decision: dict, bookings: list[dict]) -> dict:
    identity = meeting_metadata(email, inspection)
    candidates = [row for row in bookings if row.get("requester_email") == identity["requester_email"]]
    if decision.get("meeting_kind") in {"reschedule", "cancel"}:
        return {"kind": "needs_human", "reason": "Meeting changes require review; do not treat them as duplicate reminders."}
    if not candidates:
        return {"kind": "needs_human" if decision.get("meeting_kind") == "reminder" else "new",
                "reason": "No confirmed meeting for this sender was found."}
    references = set((email.get("references", "") + " " + email.get("in_reply_to", "")).split())
    if email.get("message_id"):
        references.add(email["message_id"])
    linked = [row for row in candidates if (
        row.get("source_message_id") and row["source_message_id"] in references
        or identity["calendar_uid"] and row.get("calendar_uid") == identity["calendar_uid"])]
    matches = linked or [row for row in candidates if row.get("meeting_topic") == identity["meeting_topic"]]
    start, end = decision.get("start"), decision.get("end")
    if bool(start) != bool(end):
        return {"kind": "needs_human", "reason": "Incomplete meeting times cannot establish a repeat."}
    if start and end:
        try:
            requested = interval(start, end)
        except ValueError as exc:
            return {"kind": "needs_human", "reason": str(exc)}
        matches = [row for row in matches if interval(row["start"], row["end"]) == requested]
    elif decision.get("meeting_kind") != "reminder":
        return {"kind": "new"}
    elif decision.get("windows"):
        return {"kind": "needs_human", "reason": "Reminder contains new scheduling windows; clarify whether this is a change."}
    if len(matches) == 1:
        return {"kind": "repeat", "booking": matches[0]}
    if len(matches) > 1:
        return {"kind": "needs_human", "reason": "Several meetings match this reminder; clarify which occurrence."}
    if decision.get("meeting_kind") == "reminder":
        return {"kind": "needs_human", "reason": "Reminder does not match a confirmed meeting and time; clarify before scheduling."}
    return {"kind": "new"}
