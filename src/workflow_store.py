"""Transactional local sandbox effects, separate from LangGraph checkpoints."""

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta
from email.utils import parseaddr
from pathlib import Path

from src.calendar_agent import LocalCalendar, interval
from src.meeting_identity import topic_key


class ActionStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS actions (
                    source_key TEXT PRIMARY KEY, result TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS bookings (
                    source_key TEXT PRIMARY KEY, event TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS outbox (
                    source_key TEXT PRIMARY KEY, reply TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS followups (
                    source_key TEXT PRIMARY KEY, item TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS reports (
                    thread_id TEXT PRIMARY KEY, report TEXT NOT NULL);
            """)
            # Older sandbox bookings lack sender metadata. Recover only from the
            # matching saved reply receipt; never guess ownership from a title.
            legacy = conn.execute("SELECT b.source_key,b.event,o.reply FROM bookings b "
                                  "JOIN outbox o ON b.source_key=o.source_key").fetchall()
            for key, raw_event, raw_reply in legacy:
                event, reply = json.loads(raw_event), json.loads(raw_reply)
                sender = parseaddr(reply.get("to", ""))[1].casefold()
                if not event.get("requester_email") and "@" in sender:
                    event.update({"requester_email": sender, "meeting_topic": topic_key(reply.get("subject", "")),
                                  "source_message_id": "", "calendar_uid": None,
                                  "identity_origin": "legacy_local_outbox"})
                    conn.execute("UPDATE bookings SET event=? WHERE source_key=?", (json.dumps(event), key))

    @contextmanager
    def connect(self):
        conn = sqlite3.connect(self.path, timeout=30)
        try:
            conn.execute("PRAGMA busy_timeout=30000")
            with conn:
                yield conn
        finally:
            conn.close()

    def bookings(self):
        with self.connect() as conn:
            return [{**json.loads(raw), "booking_id": key}
                    for key, raw in conn.execute("SELECT source_key,event FROM bookings")]

    def commit(self, source_key: str, plan: dict, calendar_path: str, require_existing_booking=False) -> dict:
        """Finalize reply/follow-up once; allow bundled booking only for legacy plans."""
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            existing = conn.execute("SELECT result FROM actions WHERE source_key=?", (source_key,)).fetchone()
            if existing:
                return json.loads(existing[0])
            event = plan.get("event")
            repeat_of = plan.get("repeat_of")
            if repeat_of:
                target = conn.execute("SELECT event FROM bookings WHERE source_key=?", (repeat_of,)).fetchone()
                if not target or json.loads(target[0]).get("requester_email") != plan["requester_email"]:
                    raise ValueError("The referenced sender's meeting no longer exists; review again.")
            if event:
                own = conn.execute("SELECT event FROM bookings WHERE source_key=?", (source_key,)).fetchone()
                if require_existing_booking and not own:
                    raise ValueError("Inbox cannot confirm a meeting before the calendar agent books it.")
                if own and json.loads(own[0]) != event:
                    raise ValueError("Confirmed booking differs from the approved reply plan.")
                begin, finish = interval(event["start"], event["end"])
                current = LocalCalendar(Path(calendar_path))
                conflicts = current.conflicts(begin, finish)
                for (raw,) in conn.execute("SELECT event FROM bookings WHERE source_key<>?", (source_key,)):
                    saved = json.loads(raw)
                    a, b = interval(saved["start"], saved["end"])
                    if a < finish and b > begin:
                        conflicts.append(saved)
                if conflicts:
                    return {"status": "conflict_at_commit", "conflicts": conflicts,
                            "sent": False, "booked": bool(own), "outbox_queued": False}
                if not own:
                    conn.execute("INSERT INTO bookings VALUES (?,?)", (source_key, json.dumps(event)))
            reply = plan.get("reply")
            if reply:
                conn.execute("INSERT INTO outbox VALUES (?,?)", (source_key, json.dumps(reply)))
                if not repeat_of:
                    due = datetime.fromisoformat(plan["reference_time"]) + timedelta(days=2)
                    conn.execute("INSERT INTO followups VALUES (?,?)", (source_key, json.dumps({
                        "status": "pending", "due": due.isoformat(), "subject": reply["subject"],
                    })))
            result = {"status": "reminder_acknowledged_local" if repeat_of else "completed_local", "booked": bool(event),
                      "outbox_queued": bool(reply), "followup_filed": bool(reply) and not bool(repeat_of), "sent": False}
            if repeat_of:
                result["repeat_of"] = repeat_of
            conn.execute("INSERT INTO actions VALUES (?,?)", (source_key, json.dumps(result)))
            return result

    def book_event(self, source_key: str, event: dict, calendar_path: str) -> dict:
        """Calendar agent reserves a slot before the inbox agent queues a reply."""
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            own = conn.execute("SELECT event FROM bookings WHERE source_key=?", (source_key,)).fetchone()
            if own:
                if json.loads(own[0]) != event:
                    raise ValueError("Idempotency key already belongs to a different booking.")
                return {"status": "booked_local", "booked": True, "sent": False, "outbox_queued": False}
            begin, finish = interval(event["start"], event["end"])
            conflicts = LocalCalendar(Path(calendar_path)).conflicts(begin, finish)
            for (raw,) in conn.execute("SELECT event FROM bookings"):
                saved = json.loads(raw)
                a, b = interval(saved["start"], saved["end"])
                if a < finish and b > begin:
                    conflicts.append(saved)
            if conflicts:
                return {"status": "conflict_at_commit", "booked": False, "outbox_queued": False,
                        "sent": False, "conflicts": conflicts}
            conn.execute("INSERT INTO bookings VALUES (?,?)", (source_key, json.dumps(event)))
            return {"status": "booked_local", "booked": True, "sent": False, "outbox_queued": False}

    def record_report(self, thread_id: str, report: dict):
        with self.connect() as conn:
            conn.execute("INSERT OR REPLACE INTO reports VALUES (?,?)", (thread_id, json.dumps(report)))

    def digest(self, day: str | None = None):
        if day is not None:
            datetime.strptime(day, "%Y-%m-%d")
        with self.connect() as conn:
            reports = [json.loads(row[0]) for row in conn.execute("SELECT report FROM reports ORDER BY thread_id")]
            if day:
                reports = [r for r in reports if r["reference_time"][:10] == day]
            return {"day": day, "reports": reports,
                    "bookings": [json.loads(r[0]) for r in conn.execute("SELECT event FROM bookings")],
                    "local_outbox": [json.loads(r[0]) for r in conn.execute("SELECT reply FROM outbox")],
                    "followups": [json.loads(r[0]) for r in conn.execute("SELECT item FROM followups")]}
