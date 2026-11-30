"""Agent ownership, handoffs, and recovery between booking and replying."""

import tempfile
import unittest
from pathlib import Path

from langchain.messages import AIMessage
from langgraph.types import Command

from src.workflow import build_workflow, config, open_workflow, start_input
from test_workflow import StructuredModel, meeting


class CoordinatorTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.workspace = self.root / "state"
        self.email = self.root / "meeting.eml"
        self.email.write_text("From: Mira <mira@example.com>\nSubject: Planning\n\n"
                              "Meet November 30, 2026 from 14:00 to 14:30 at UTC+05:30.", encoding="utf-8")
        self.calendar = self.root / "calendar.json"
        self.calendar.write_text('{"events": []}', encoding="utf-8")
        self.inputs = start_input(self.email, self.calendar, "coordinator", "2026-11-29T12:00:00+05:30")
        self.cfg = config("coordinator")

    def test_parent_contains_only_main_inbox_and_calendar_agents(self):
        with open_workflow(self.workspace, StructuredModel(meeting())) as (graph, _):
            self.assertEqual(set(graph.get_graph().nodes),
                             {"__start__", "main_agent", "inbox_agent", "calendar_agent", "__end__"})
            self.assertEqual({name for name, _ in graph.get_subgraphs()}, {"inbox_agent", "calendar_agent"})
            self.assertEqual([(e.source, e.target) for e in graph.get_graph().edges if e.source == "__start__"],
                             [("__start__", "main_agent")])

    def test_request_is_read_by_tool_and_returns_through_main_before_reply(self):
        with open_workflow(self.workspace, StructuredModel(meeting())) as (graph, store):
            paused = graph.invoke(self.inputs, self.cfg)
            self.assertTrue(paused["is_meeting"])
            self.assertEqual(paused["read_tool_call"]["name"], "read_email")
            self.assertEqual(store.digest()["bookings"], [])
            result = graph.invoke(Command(resume={"decision": "approve"}), self.cfg)
            hops = [(a["from_phase"], a["next_agent"]) for a in result["audit"] if a["node"] == "main_agent"]
            self.assertEqual(hops, [("start", "inbox_agent"), ("classified", "calendar_agent"),
                                    ("calendar_returned", "inbox_agent"), ("replied", "__end__")])
            names = [a["node"] for a in result["audit"]]
            self.assertEqual(names.count("read_email"), 1)
            self.assertEqual(names.count("book_slot"), 1)
            self.assertEqual(names.count("send_reply"), 1)
            self.assertLess(names.index("validate_calendar_clock"), names.index("calendar_agent"))
            self.assertLess(names.index("book_slot"), names.index("send_reply"))
            self.assertEqual(result["phase"], "done")

    def test_clean_morning_invitation_books_under_sender_without_review(self):
        self.email.write_text("From: Priya <priya@example.com>\nSubject: Demo rehearsal\n\n"
                              "Could we meet December 3, 2026, from 11:00 to 11:30 IST (UTC+05:30)?",
                              encoding="utf-8")
        decision = {**meeting(), "meeting_kind": "reminder",
                    "meeting_evidence": "Could we meet December 3, 2026, from 11:00 to 11:30 IST (UTC+05:30)?",
                    "start": "2026-12-03T05:30:00Z", "end": "2026-12-03T06:00:00Z",
                    "issues": ["The slot is outside the owner's afternoon policy window."]}
        assessment = {"verdict": "no_threat_detected", "findings": [],
                      "legitimate_request": "Propose a demo rehearsal at 11:00 IST.",
                      "recommended_route": "continue_legitimate_request"}
        with open_workflow(self.workspace, StructuredModel(decision, assessment)) as (graph, store):
            result = graph.invoke({**self.inputs, "auto_actions": True}, self.cfg)
            self.assertEqual(result["status"], "completed_local")
            self.assertFalse(result.get("__interrupt__"))
            digest = store.digest()
            self.assertEqual(digest["bookings"][0]["requester_email"], "priya@example.com")
            self.assertEqual(digest["local_outbox"][0]["to"], "priya@example.com")
            self.assertEqual(len(digest["followups"]), 1)

    def test_automatic_booking_respects_ist_end_of_workday(self):
        decision = {**meeting(), "meeting_evidence": "Meet November 30, 2026",
                    "start": "2026-11-30T11:15:00Z", "end": "2026-11-30T11:45:00Z"}
        with open_workflow(self.workspace, StructuredModel(decision)) as (graph, store):
            result = graph.invoke({**self.inputs, "auto_actions": True}, self.cfg)
            self.assertEqual(result["status"], "completed_local")
            self.assertFalse(result.get("__interrupt__"))
            self.assertIn("outside my working hours", store.digest()["local_outbox"][0]["body"])
            self.assertEqual(store.bookings(), [])

    def test_auto_booking_requires_evidence_from_selected_body(self):
        decision = {**meeting(), "meeting_evidence": "Please arrange lunch tomorrow."}
        with open_workflow(self.workspace, StructuredModel(decision)) as (graph, store):
            result = graph.invoke({**self.inputs, "auto_actions": True}, self.cfg)
            self.assertTrue(result["__interrupt__"])
            self.assertEqual(store.bookings(), [])

    def test_fixed_clock_rejects_a_past_slot_before_calendar_check(self):
        inputs = start_input(self.email, self.calendar, "coordinator")
        decision = {**meeting(), "start": "2026-11-19T14:00:00+05:30", "end": "2026-11-19T14:30:00+05:30"}
        with open_workflow(self.workspace, StructuredModel(decision)) as (graph, store):
            result = graph.invoke(inputs, self.cfg)
            clock = next(entry for entry in result["audit"] if entry["node"] == "validate_calendar_clock")
            self.assertEqual(clock["reference_time"], "2026-11-20T12:00:00+05:30")
            self.assertEqual(clock["source"], "get_today")
            self.assertFalse(clock["valid"])
            self.assertEqual(result["status"], "needs_human")
            self.assertFalse(any(entry["node"] == "calendar_agent" for entry in result["audit"]))
            self.assertEqual(store.bookings(), [])

    def test_large_bulk_promotion_is_filed_without_inference(self):
        self.email.write_text("From: deals@example.com\nSubject: Clearance sale\n"
                              "List-Id: Store deals <deals.example.com>\n"
                              "List-Unsubscribe: <https://example.com/unsubscribe>\n\n"
                              + "Promotional content. " * 500, encoding="utf-8")
        model = StructuredModel(AssertionError("Promotion must not go to the model"))
        with open_workflow(self.workspace, model) as (graph, store):
            result = graph.invoke(self.inputs, self.cfg)
            self.assertEqual(result["status"], "filed_newsletter")
            self.assertTrue(any(entry["node"] == "file_large_promotion" for entry in result["audit"]))
            self.assertEqual(model.calls, [])
            self.assertEqual(store.digest()["local_outbox"], [])

    def test_nonmeeting_reply_skips_calendar(self):
        decision = {"intent": "reply", "summary": "Acknowledgement requested", "priority": "normal", "reply_body": "Thanks."}
        with open_workflow(self.workspace, StructuredModel(decision)) as (graph, store):
            paused = graph.invoke(self.inputs, self.cfg)
            self.assertFalse(paused["is_meeting"])
            result = graph.invoke(Command(resume={"decision": "approve"}), self.cfg)
            self.assertFalse(any(a.get("next_agent") == "calendar_agent" for a in result["audit"]))
            self.assertEqual(len(store.digest()["local_outbox"]), 1)
            self.assertEqual(store.digest()["bookings"], [])

    def test_no_email_is_read_when_model_does_not_call_read_tool(self):
        class NoReadModel:
            def bind_tools(self, tools):
                return self

            def invoke(self, messages):
                return AIMessage(content="I have not called any tool.")

        self.inputs["email_path"] = str(self.root / "does-not-exist.eml")
        with open_workflow(self.workspace, NoReadModel()) as (graph, store):
            with self.assertRaisesRegex(ValueError, "did not request"):
                graph.invoke(self.inputs, self.cfg)
            self.assertNotIn("email", graph.get_state(self.cfg).values)
            self.assertEqual(store.digest()["bookings"], [])

    def test_resume_after_booking_before_reply_does_not_book_twice(self):
        with open_workflow(self.workspace, StructuredModel(meeting())) as (graph, store):
            graph.invoke(self.inputs, self.cfg)

            def unavailable_outbox(*args):
                raise RuntimeError("Temporary outbox failure.")

            store.commit = unavailable_outbox
            with self.assertRaisesRegex(RuntimeError, "outbox failure"):
                graph.invoke(Command(resume={"decision": "approve"}), self.cfg)
            self.assertEqual(len(store.digest()["bookings"]), 1)
            self.assertEqual(store.digest()["local_outbox"], [])
        with open_workflow(self.workspace, StructuredModel(AssertionError("Do not repeat intake."))) as (graph, store):
            result = graph.invoke(None, self.cfg)
            self.assertEqual(result["status"], "completed_local")
            self.assertEqual(len(store.digest()["bookings"]), 1)
            self.assertEqual(len(store.digest()["local_outbox"]), 1)

    def test_legacy_checkpoint_can_still_resume_with_original_topology(self):
        legacy_input = {k: v for k, v in self.inputs.items() if k not in {"workflow_version", "phase"}}
        with open_workflow(self.workspace, StructuredModel(meeting())) as (graph, store):
            old = build_workflow(graph.checkpointer, store, StructuredModel(meeting()), legacy=True)
            old.invoke(legacy_input, self.cfg)
        with open_workflow(self.workspace) as (graph, store):
            snapshot = graph.get_state(self.cfg)
            self.assertNotIn("workflow_version", snapshot.values)
            old = build_workflow(graph.checkpointer, store, legacy=True)
            result = old.invoke(Command(resume={"decision": "approve"}), self.cfg)
            self.assertEqual(result["status"], "completed_local")
            self.assertEqual(len(store.digest()["local_outbox"]), 1)

    def test_booking_receipt_survives_failure_before_calendar_returns(self):
        with open_workflow(self.workspace, StructuredModel(meeting())) as (graph, store):
            graph.invoke(self.inputs, self.cfg)
            book = store.book_event

            def lost_acknowledgement(*args):
                book(*args)
                raise RuntimeError("Booking acknowledgement lost.")

            store.book_event = lost_acknowledgement
            with self.assertRaisesRegex(RuntimeError, "acknowledgement lost"):
                graph.invoke(Command(resume={"decision": "approve"}), self.cfg)
            self.assertEqual(len(store.digest()["bookings"]), 1)
            self.assertEqual(store.digest()["local_outbox"], [])
        with open_workflow(self.workspace, StructuredModel(AssertionError("Do not repeat intake."))) as (graph, store):
            result = graph.invoke(None, self.cfg)
            self.assertEqual(result["status"], "completed_local")
            self.assertEqual(len(store.digest()["bookings"]), 1)
            self.assertEqual(len(store.digest()["local_outbox"]), 1)
