"""Transactional local sandbox effects, separate from LangGraph checkpoints."""

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

from src.calendar_agent import LocalCalendar, interval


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
            return [json.loads(row[0]) for row in conn.execute("SELECT event FROM bookings")]

    def commit(self, source_key: str, plan: dict, calendar_path: str) -> dict:
        """Book, enqueue a simulated reply, and file follow-up exactly once locally."""
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            existing = conn.execute("SELECT result FROM actions WHERE source_key=?", (source_key,)).fetchone()
            if existing:
                return json.loads(existing[0])
            event = plan.get("event")
            if event:
                begin, finish = interval(event["start"], event["end"])
                current = LocalCalendar(Path(calendar_path))
                conflicts = current.conflicts(begin, finish)
                for (raw,) in conn.execute("SELECT event FROM bookings"):
                    saved = json.loads(raw)
                    a, b = interval(saved["start"], saved["end"])
                    if a < finish and b > begin:
                        conflicts.append(saved)
                if conflicts:
                    return {"status": "conflict_at_commit", "conflicts": conflicts,
                            "sent": False, "booked": False}
                conn.execute("INSERT INTO bookings VALUES (?,?)", (source_key, json.dumps(event)))
            reply = plan.get("reply")
            if reply:
                conn.execute("INSERT INTO outbox VALUES (?,?)", (source_key, json.dumps(reply)))
                due = datetime.fromisoformat(plan["reference_time"]) + timedelta(days=2)
                conn.execute("INSERT INTO followups VALUES (?,?)", (source_key, json.dumps({
                    "status": "pending", "due": due.isoformat(), "subject": reply["subject"],
                })))
            result = {"status": "completed_local", "booked": bool(event),
                      "outbox_queued": bool(reply), "followup_filed": bool(reply), "sent": False}
            conn.execute("INSERT INTO actions VALUES (?,?)", (source_key, json.dumps(result)))
            return result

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
