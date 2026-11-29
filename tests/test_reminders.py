"""Different email messages referring to one confirmed meeting must not book twice."""

import tempfile
import json
import unittest
from pathlib import Path

from langgraph.types import Command

from src.meeting_identity import match_meeting
from src.workflow import config, open_workflow, start_input
from test_workflow import StructuredModel, meeting


class ReminderTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.inbox = self.root / "inbox"
        self.inbox.mkdir()
        self.workspace = self.root / "runtime"
        self.calendar = self.root / "calendar.json"
        self.calendar.write_text('{"events": []}', encoding="utf-8")
        self.original = self.write_email("original", "Planning", "Mira <mira@example.com>")

    def write_email(self, key, subject, sender, references="", body="Meeting request."):
        path = self.inbox / f"{key}.eml"
        path.write_text(f"From: {sender}\nSubject: {subject}\nMessage-ID: <{key}@example.com>\n"
                        f"References: {references}\n\n{body}\n", encoding="utf-8")
        return path

    def run_email(self, path, decision, thread, approve=False):
        with open_workflow(self.workspace, StructuredModel(decision)) as (graph, store):
            result = graph.invoke(start_input(path, self.calendar, thread, "2026-11-29T12:00:00+05:30"), config(thread))
            if approve:
                result = graph.invoke(Command(resume={"decision": "approve"}), config(thread))
            return result, store.digest()

    def book_original(self):
        return self.run_email(self.original, meeting(), "original-thread", approve=True)

    def reminder_decision(self, **fields):
        return {"intent": "meeting", "meeting_kind": "reminder", "summary": "Reminder of the agreed meeting.",
                "priority": "normal", **fields}

    def test_reminder_after_restart_acknowledges_without_new_booking_or_followup(self):
        self.book_original()
        reminder = self.write_email("reminder", "Re: Planning", "Mira <mira@example.com>", "<original@example.com>")
        result, digest = self.run_email(reminder, self.reminder_decision(), "reminder-thread")
        self.assertEqual(result["meeting_match"]["kind"], "repeat")
        self.assertIsNone(result["proposal"]["event"])
        self.assertIn("No new booking has been made", result["proposal"]["reply"]["body"])
        self.assertEqual(len(digest["bookings"]), 1)
        self.assertEqual(len(digest["local_outbox"]), 1)
        with open_workflow(self.workspace) as (graph, store):
            result = graph.invoke(Command(resume={"decision": "approve"}), config("reminder-thread"))
            graph.invoke(None, config("reminder-thread"))
            digest = store.digest()
        self.assertEqual(result["status"], "reminder_acknowledged_local")
        self.assertFalse(result["result"]["booked"])
        self.assertEqual(len(digest["bookings"]), 1)
        self.assertEqual(len(digest["local_outbox"]), 2)
        self.assertEqual(len(digest["followups"]), 1)
        self.assertEqual(digest["bookings"][0]["requester_email"], "mira@example.com")
        self.assertIn("mira@example.com", digest["bookings"][0]["title"])

    def test_new_message_same_topic_and_time_is_a_repeat_even_with_new_classification(self):
        self.book_original()
        reminder = self.write_email("second", "Reminder: Re: Planning", "Mira Renamed <MIRA@EXAMPLE.COM>")
        result, _ = self.run_email(reminder, {**meeting(), "start": "2026-11-30T08:30:00Z",
                                            "end": "2026-11-30T09:00:00Z"}, "second-thread")
        self.assertEqual(result["meeting_match"]["kind"], "repeat")

    def test_same_sender_can_request_another_meeting(self):
        self.book_original()
        other = self.write_email("other", "Budget review", "Mira <mira@example.com>")
        decision = {**meeting(), "start": "2026-11-30T16:00:00+05:30", "end": "2026-11-30T16:30:00+05:30"}
        result, digest = self.run_email(other, decision, "other-thread", approve=True)
        self.assertEqual(result["meeting_match"]["kind"], "new")
        self.assertEqual(len(digest["bookings"]), 2)

    def test_another_sender_cannot_claim_the_original_meeting_by_thread_id(self):
        self.book_original()
        other = self.write_email("other", "Re: Planning", "Other <other@example.com>", "<original@example.com>")
        result, digest = self.run_email(other, self.reminder_decision(), "other-thread")
        self.assertEqual(result["status"], "needs_human")
        self.assertEqual(len(digest["local_outbox"]), 1)

    def test_reschedule_and_changed_reminder_are_not_duplicate_confirmations(self):
        self.book_original()
        for index, kind in enumerate(["reschedule", "reminder", "cancel"]):
            other = self.write_email(f"change-{index}", "Re: Planning", "Mira <mira@example.com>", "<original@example.com>")
            decision = self.reminder_decision(meeting_kind=kind, start="2026-11-30T16:00:00+05:30",
                                               end="2026-11-30T16:30:00+05:30")
            result, digest = self.run_email(other, decision, f"change-thread-{index}")
            self.assertEqual(result["status"], "needs_human")
            self.assertEqual(len(digest["bookings"]), 1)

    def test_ambiguous_reminder_does_not_choose_between_occurrences(self):
        self.book_original()
        second = self.write_email("second", "Planning", "Mira <mira@example.com>")
        decision = {**meeting(), "start": "2026-12-01T14:00:00+05:30", "end": "2026-12-01T14:30:00+05:30"}
        self.run_email(second, decision, "second-thread", approve=True)
        reminder = self.write_email("reminder", "Reminder: Planning", "Mira <mira@example.com>")
        result, _ = self.run_email(reminder, self.reminder_decision(), "reminder-thread")
        self.assertEqual(result["status"], "needs_human")
        self.assertIn("Several meetings", result["decision"]["issues"][-1])

    def test_redelivery_does_not_create_an_extra_acknowledgement(self):
        self.book_original()
        result, digest = self.run_email(self.original, meeting(), "redelivery-thread")
        self.assertEqual(result["status"], "already_processed")
        self.assertEqual(len(digest["local_outbox"]), 1)

    def test_uid_matches_with_different_subject_and_no_thread_headers(self):
        email = {"subject": "New reminder subject"}
        inspection = {"sender": "mira@example.com", "invites": [{"uid": "event-1"}]}
        booking = {"requester_email": "mira@example.com", "calendar_uid": "event-1",
                   "meeting_topic": "planning", "start": meeting()["start"], "end": meeting()["end"]}
        result = match_meeting(email, inspection, self.reminder_decision(), [booking])
        self.assertEqual(result["kind"], "repeat")

    def test_legacy_booking_recovers_sender_from_its_saved_outbox_receipt(self):
        self.book_original()
        with open_workflow(self.workspace) as (_, store):
            with store.connect() as conn:
                raw = conn.execute("SELECT source_key,event FROM bookings").fetchone()
                event = json.loads(raw[1])
                for key in ("requester_email", "meeting_topic", "source_message_id", "calendar_uid"):
                    event.pop(key, None)
                conn.execute("UPDATE bookings SET event=? WHERE source_key=?", (json.dumps(event), raw[0]))
        reminder = self.write_email("reminder", "Reminder: Planning", "Mira <mira@example.com>")
        result, digest = self.run_email(reminder, self.reminder_decision(), "reminder-thread")
        self.assertEqual(result["meeting_match"]["kind"], "repeat")
        self.assertEqual(digest["bookings"][0]["identity_origin"], "legacy_local_outbox")


if __name__ == "__main__":
    unittest.main()
