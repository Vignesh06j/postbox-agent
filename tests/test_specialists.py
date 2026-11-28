"""Local inbox/calendar integration checks; no account access required."""

import json
import tempfile
import unittest
from pathlib import Path

from langchain.messages import AIMessage, HumanMessage, ToolMessage

from src.calendar_agent import LocalCalendar, build_calendar_agent
from src.inbox_agent import LocalInbox, build_inbox_agent
from test_agent import ScriptedModel, tool_call


class SpecialistTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.inbox = self.root / "inbox"
        self.inbox.mkdir()
        (self.inbox / "sample.eml").write_text(
            "From: Sender <sender@example.com>\nTo: user@example.com\n"
            "Subject: Hello\nMIME-Version: 1.0\nContent-Type: multipart/mixed; boundary=x\n\n"
            "--x\nContent-Type: text/plain\n\nPlease meet at 14:00.\n"
            "--x\nContent-Type: text/calendar\nContent-Disposition: attachment; filename=event.ics\n\n"
            "BEGIN:VCALENDAR\nEND:VCALENDAR\n--x--\n", encoding="utf-8",
        )
        self.calendar = self.root / "calendar.json"
        self.write_events([
            {"id": "one", "title": "Busy", "start": "2026-11-30T10:00:00+05:30",
             "end": "2026-11-30T11:00:00+05:30"},
            {"id": "two", "title": "Overlapping", "start": "2026-11-30T10:30:00+05:30",
             "end": "2026-11-30T11:30:00+05:30"},
        ])

    def write_events(self, events):
        self.calendar.write_text(json.dumps({"events": events}), encoding="utf-8")

    def tool_map(self, backend):
        return {item.name: item for item in backend.tools()}

    def test_inbox_parses_mime_and_drafts_without_writing(self):
        backend = LocalInbox(self.inbox)
        tools = self.tool_map(backend)
        before = (self.inbox / "sample.eml").read_bytes()
        headers = json.loads(tools["list_messages"].invoke({}))
        self.assertEqual(headers[0]["id"], "mail-001")
        body = json.loads(tools["read_message"].invoke({"message_id": "mail-001"}))
        self.assertIn("Please meet", body["parts"][0]["content"])
        self.assertEqual(body["attachments"][0]["content_type"], "text/calendar")
        draft = json.loads(tools["propose_reply"].invoke({"message_id": "mail-001", "body": "Thanks."}))
        self.assertFalse(draft["sent"])
        self.assertEqual(draft["status"], "proposal_only")
        self.assertEqual((self.inbox / "sample.eml").read_bytes(), before)
        self.assertEqual(len(list(self.inbox.iterdir())), 1)
        with self.assertRaises(ValueError):
            tools["read_message"].invoke({"message_id": "../../.env"})

    def test_calendar_free_slots_merge_overlap_and_normalize_offsets(self):
        tools = self.tool_map(LocalCalendar(self.calendar))
        result = json.loads(tools["find_free_slots"].invoke({
            "start": "2026-11-30T03:30:00Z", "end": "2026-11-30T06:30:00Z",
            "duration_minutes": 30,
        }))
        self.assertEqual(result["slots"], [
            {"start": "2026-11-30T03:30:00+00:00", "end": "2026-11-30T04:00:00+00:00"},
            {"start": "2026-11-30T06:00:00+00:00", "end": "2026-11-30T06:30:00+00:00"},
        ])

    def test_conflicts_block_proposals_and_adjacent_times_are_free(self):
        before = self.calendar.read_bytes()
        tool = self.tool_map(LocalCalendar(self.calendar))["propose_event"]
        for start, end, status in [
            ("2026-11-30T05:00:00Z", "2026-11-30T05:15:00Z", "blocked_conflict"),
            ("2026-11-30T11:30:00+05:30", "2026-11-30T12:00:00+05:30", "proposal_only"),
        ]:
            result = json.loads(tool.invoke({"title": "New", "start": start, "end": end}))
            self.assertEqual(result["status"], status)
            self.assertFalse(result["saved"])
        self.assertEqual(self.calendar.read_bytes(), before)

    def test_calendar_rejects_invalid_or_ambiguous_data(self):
        valid = {"id": "one", "title": "Busy", "start": "2026-11-30T10:00:00+05:30",
                 "end": "2026-11-30T11:00:00+05:30"}
        cases = [
            [dict(valid, start="2027-02-30T10:00:00+05:30")],
            [dict(valid, start="2026-11-30T10:00:00")],
            [dict(valid, end="2026-11-30T09:00:00+05:30")],
            [dict(valid, recurrence="weekly")], [valid, valid],
            [{"id": "incomplete"}],
        ]
        for events in cases:
            with self.subTest(events=events), self.assertRaises(ValueError):
                self.write_events(events)
                LocalCalendar(self.calendar)

    def test_specialist_graphs_execute_only_their_own_tools(self):
        cases = [
            (build_inbox_agent, self.inbox, "list_messages", "list_events"),
            (build_calendar_agent, self.calendar, "list_events", "read_message"),
        ]
        for factory, path, allowed, forbidden in cases:
            with self.subTest(agent=factory.__name__):
                graph = factory(path, model=ScriptedModel([
                    tool_call(allowed, {}), tool_call(forbidden, {}, "denied"),
                    AIMessage(content="Finished."),
                ]))
                result = graph.invoke({"messages": [HumanMessage(content="Review data.")], "llm_calls": 0})
                observations = [m for m in result["messages"] if isinstance(m, ToolMessage)]
                self.assertEqual(observations[0].status, "success")
                self.assertEqual(observations[1].status, "error")
                self.assertEqual(result["llm_calls"], 3)


if __name__ == "__main__":
    unittest.main()
