"""Durable local mail receipt and a single-worker job queue."""

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from email import policy
from email.parser import BytesParser
from email.utils import parseaddr
from pathlib import Path
from uuid import uuid4


def timestamp():
    return datetime.now(timezone.utc).isoformat()


class MailQueue:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.path = self.root / "inbox.sqlite"
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS messages (
                    id TEXT PRIMARY KEY, sender TEXT NOT NULL, subject TEXT NOT NULL,
                    message_id TEXT, refs TEXT, received_at TEXT NOT NULL,
                    email_path TEXT NOT NULL, status TEXT NOT NULL, progress TEXT,
                    state TEXT, interrupts TEXT, error TEXT);
                CREATE TABLE IF NOT EXISTS jobs (
                    id INTEGER PRIMARY KEY, message_id TEXT NOT NULL,
                    operation TEXT NOT NULL, decision TEXT, status TEXT NOT NULL,
                    created_at TEXT NOT NULL);
                CREATE UNIQUE INDEX IF NOT EXISTS one_active_job ON jobs(message_id)
                    WHERE status IN ('queued', 'running');
                CREATE TABLE IF NOT EXISTS message_traces (
                    run_id TEXT PRIMARY KEY, message_id TEXT NOT NULL,
                    operation TEXT NOT NULL, started_at TEXT NOT NULL);
            """)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def receive(self, raw: bytes):
        if not raw or len(raw) > 256_000:
            raise ValueError("Email must contain 1 to 256000 bytes.")
        parsed = BytesParser(policy=policy.default).parsebytes(raw)
        sender = str(parsed.get("From", ""))
        if "@" not in parseaddr(sender)[1]:
            raise ValueError("Email needs a valid From header.")
        key = uuid4().hex
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT count(*) FROM jobs WHERE status IN ('queued','running')").fetchone()[0] >= 100:
                raise ValueError("Inbox processing queue is full. Try again after pending messages finish.")
            folder = self.root / "mail" / key
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / "received.eml"
            path.write_bytes(raw)
            refs = (str(parsed.get("References", "")) + " " + str(parsed.get("In-Reply-To", ""))).strip()
            db.execute("INSERT INTO messages(id,sender,subject,message_id,refs,received_at,email_path,status,progress) "
                       "VALUES (?,?,?,?,?,?,?,?,?)", (key, sender, str(parsed.get("Subject", "(No subject)")),
                       str(parsed.get("Message-ID", "")), refs, timestamp(), str(path), "queued", "Email received"))
            db.execute("INSERT INTO jobs(message_id,operation,status,created_at) VALUES (?,'run','queued',?)",
                       (key, timestamp()))
        return key

    def list_messages(self):
        with self.connect() as db:
            return [dict(row) for row in db.execute(
                "SELECT id,sender,subject,received_at,status,progress,error FROM messages "
                "WHERE status <> 'removed' ORDER BY received_at DESC")]

    def record_trace(self, key, run_id, operation):
        with self.connect() as db:
            db.execute("INSERT INTO message_traces VALUES (?, ?, ?, ?)",
                       (str(run_id), key, operation, timestamp()))

    def traces(self, key):
        with self.connect() as db:
            return [dict(row) for row in db.execute(
                "SELECT run_id, operation, started_at FROM message_traces "
                "WHERE message_id=? ORDER BY started_at DESC", (key,))]

    def remove(self, key):
        """Remove from the inbox and cancel queued work in the same transaction."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT status FROM messages WHERE id=?", (key,)).fetchone()
            if not row:
                raise KeyError("Message not found.")
            if row["status"] == "processing":
                raise ValueError("This email is processing. Remove it after the run finishes.")
            db.execute("UPDATE jobs SET status='cancelled' WHERE message_id=? AND status='queued'", (key,))
            db.execute("UPDATE messages SET status='removed',progress='Removed from inbox' WHERE id=?", (key,))

    def message(self, key):
        with self.connect() as db:
            row = db.execute("SELECT * FROM messages WHERE id=?", (key,)).fetchone()
        if not row:
            raise KeyError("Message not found.")
        row = dict(row)
        row["state"] = json.loads(row["state"]) if row["state"] else {}
        row["interrupts"] = json.loads(row["interrupts"]) if row["interrupts"] else []
        return row

    def enqueue(self, key, operation, decision=None):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT status FROM messages WHERE id=?", (key,)).fetchone()
            if not row:
                raise KeyError("Message not found.")
            if operation == "resume" and row["status"] != "awaiting_review":
                raise ValueError("This message is not waiting for approval.")
            if operation == "continue" and row["status"] != "failed":
                raise ValueError("Only failed runs can be retried.")
            db.execute("INSERT INTO jobs(message_id,operation,decision,status,created_at) VALUES (?,?,?,'queued',?)",
                       (key, operation, decision, timestamp()))
            db.execute("UPDATE messages SET status='queued',progress='Queued',error=NULL WHERE id=?", (key,))

    def recover(self):
        with self.connect() as db:
            db.execute("UPDATE jobs SET status='queued' WHERE status='running'")
            db.execute("UPDATE messages SET status='queued',progress='Recovering interrupted run' "
                       "WHERE id IN (SELECT message_id FROM jobs WHERE status='queued')")

    def claim(self):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM jobs WHERE status='queued' ORDER BY id LIMIT 1").fetchone()
            if not row:
                return None
            db.execute("UPDATE jobs SET status='running' WHERE id=?", (row["id"],))
            db.execute("UPDATE messages SET status='processing',progress='Starting main agent' WHERE id=?", (row["message_id"],))
            return dict(row)

    def progress(self, key, text):
        with self.connect() as db:
            db.execute("UPDATE messages SET progress=? WHERE id=?", (text, key))

    def requeue(self, job):
        with self.connect() as db:
            db.execute("UPDATE jobs SET status='queued' WHERE id=?", (job["id"],))
            db.execute("UPDATE messages SET status='queued',progress='Paused by kill switch' WHERE id=?",
                       (job["message_id"],))

    def finish(self, job, state, interrupts):
        status = "awaiting_review" if interrupts else state.get("status", "failed")
        with self.connect() as db:
            db.execute("UPDATE messages SET status=?,progress=?,state=?,interrupts=?,error=NULL WHERE id=?",
                       (status, "Waiting for your decision" if interrupts else "Run finished",
                        json.dumps(state), json.dumps(interrupts), job["message_id"]))
            db.execute("UPDATE jobs SET status='complete' WHERE id=?", (job["id"],))

    def fail(self, job, error):
        with self.connect() as db:
            db.execute("UPDATE messages SET status='failed',progress='Run needs a retry',error=? WHERE id=?",
                       (error, job["message_id"]))
            db.execute("UPDATE jobs SET status='failed' WHERE id=?", (job["id"],))

    def prepare_context(self, row):
        refs = row["refs"].split()[-5:]
        folder = Path(row["email_path"]).parent
        with self.connect() as db:
            for reference in refs:
                match = db.execute("SELECT id,email_path FROM messages WHERE message_id=? AND id<>? "
                                   "ORDER BY received_at DESC LIMIT 1", (reference, row["id"])).fetchone()
                if match:
                    (folder / f"context-{match['id']}.eml").write_bytes(Path(match["email_path"]).read_bytes())
