"""Email arrival, worker handoffs, and browser/API boundaries."""

import asyncio
import io
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from src.mail_queue import MailQueue
from src.mail_worker import MailWorker
from src.web import SMTPInbox, create_app
from src.workflow import open_workflow
from test_workflow import StructuredModel


class WebTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {"LANGSMITH_TRACING": "false", "LANGCHAIN_TRACING_V2": "false"})
        env.start()
        self.addCleanup(env.stop)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        calendar = self.root / "calendar.json"
        calendar.write_text('{"events": []}', encoding="utf-8")
        start = (datetime.now(timezone.utc) + timedelta(days=2)).replace(hour=10, minute=0, second=0, microsecond=0)
        self.decision = {"intent": "meeting", "summary": "Planning", "priority": "normal",
                         "start": start.isoformat(), "end": (start + timedelta(minutes=30)).isoformat()}
        self.models = []

        def factory(workspace):
            model = StructuredModel(self.decision)
            self.models.append(model)
            return open_workflow(workspace, model)

        self.app = create_app({"TESTING": True, "AUTO_ACTIONS": False, "SECRET_KEY": "test-session-secret",
            "MAIL_ROOT": self.root / "mail", "CALENDAR_PATH": str(calendar),
            "INGEST_TOKEN": "test-ingest-token", "INBOX_ADDRESS": "agent@postbox.test"}, workflow_factory=factory)
        self.client = self.app.test_client()
        self.client.get("/")
        with self.client.session_transaction() as session:
            setup_csrf = session["csrf"]
        response = self.client.post("/enter", data={ "name": "Workspace Owner", "csrf": setup_csrf})
        self.assertEqual(response.status_code, 302)
        self.csrf = self.client.get("/api/session").json["csrf_token"]
        self.headers = {"X-CSRF-Token": self.csrf}
        self.queue = self.app.extensions["mail_queue"]
        self.worker = self.app.extensions["mail_worker"]

    def receive(self, **fields):
        return self.client.post("/api/messages", json={"sender": "mira@example.com", "subject": "Planning",
            "body": "Could we meet?", **fields}, headers=self.headers)

    def test_arrival_queues_main_agent_and_approval_finishes_the_loop(self):
        received = self.receive()
        self.assertEqual(received.status_code, 202)
        key = received.json["id"]
        self.assertEqual(self.models, [])  # No inference runs inside the HTTP request.
        self.assertTrue(self.worker.process_one())
        row = self.client.get("/api/messages/" + key).json
        self.assertEqual(row["status"], "awaiting_review")
        self.assertEqual(row["state"]["audit"][0]["node"], "main_agent")
        self.assertTrue(row["state"]["is_meeting"])
        self.assertEqual(row["state"]["read_tool_call"]["name"], "read_email")
        self.assertEqual(self.client.get("/api/overview").json["bookings"], [])
        response = self.client.post(f"/api/messages/{key}/decision", json={"decision": "approve"}, headers=self.headers)
        self.assertEqual(response.status_code, 202)
        self.worker.process_one()
        final = self.client.get("/api/messages/" + key).json
        self.assertEqual(final["status"], "completed_local")
        self.assertEqual(final["interrupts"], [])
        actions = self.client.get("/api/overview").json
        self.assertEqual(len(actions["bookings"]), 1)
        self.assertEqual(len(actions["local_outbox"]), 1)
        self.assertEqual(len(actions["followups"]), 1)

    def test_identical_deliveries_are_queued_but_booking_is_not_repeated(self):
        raw = b"From: mira@example.com\r\nSubject: Hello\r\n\r\nHello."
        headers = {"Authorization": "Bearer test-ingest-token"}
        first = self.client.post("/api/messages", data=raw, content_type="message/rfc822", headers=headers)
        first_id = first.json["id"]
        self.worker.process_one()
        self.client.post(f"/api/messages/{first_id}/decision", json={"decision": "approve"}, headers=self.headers)
        self.worker.process_one()
        second = self.client.post("/api/messages", data=raw, content_type="message/rfc822", headers=headers)
        self.assertEqual((first.status_code, second.status_code), (202, 202))
        first_id, second_id = first.json["id"], second.json["id"]
        self.assertNotEqual(first_id, second_id)
        self.assertEqual(len(self.queue.list_messages()), 2)
        self.worker.process_one()
        self.client.post(f"/api/messages/{first_id}/decision", json={"decision": "approve"}, headers=self.headers)
        self.worker.process_one()
        self.assertEqual(self.queue.message(second_id)["status"], "already_processed")
        overview = self.client.get("/api/overview").json
        self.assertEqual(len(overview["bookings"]), 1)
        self.assertEqual(len(overview["local_outbox"]), 1)

    def test_trace_links_are_scoped_to_each_execution_attempt_and_email(self):
        key = self.receive().json["id"]
        path = f"/api/messages/{key}"
        with patch("src.mail_worker.tracing_is_enabled", return_value=True):
            self.worker.process_one()
            self.client.post(path + "/decision", json={"decision": "approve"}, headers=self.headers)
            self.worker.process_one()
        traces = self.client.get(path).json["traces"]
        self.assertEqual([entry["operation"] for entry in traces], ["resume", "run"])
        self.assertNotEqual(traces[0]["run_id"], traces[1]["run_id"])
        link = path + "/traces/" + traces[0]["run_id"]
        other = self.receive().json["id"]
        self.assertEqual(self.app.test_client().get(link).status_code, 403)
        with patch("src.web.Client") as client:
            client.return_value.get_run_url.return_value = "https://smith.langchain.com/test"
            self.assertEqual(self.client.get(f"/api/messages/{other}/traces/{traces[0]['run_id']}").status_code, 404)
            client.assert_not_called()
            response = self.client.get(link)
            self.assertEqual(response.status_code, 302)
            self.assertEqual(response.location, "https://smith.langchain.com/test")
            self.assertEqual(str(client.return_value.read_run.call_args.args[0]), traces[0]["run_id"])

    def test_mutations_require_session_proof_and_ingest_token_cannot_approve(self):
        self.assertEqual(self.client.post("/api/messages", json={}).status_code, 403)
        key = self.receive().json["id"]
        self.worker.process_one()
        machine = self.app.test_client()
        rejected = machine.post(f"/api/messages/{key}/decision", json={"decision": "approve"},
                                headers={"Authorization": "Bearer test-ingest-token"})
        self.assertEqual(rejected.status_code, 403)
        self.assertEqual(self.queue.message(key)["status"], "awaiting_review")

    def test_html_is_source_data_not_rendered_content(self):
        response = self.receive(html='<script>alert("x")</script><img src="https://outside.invalid/pixel">')
        row = self.client.get('/api/messages/' + response.json['id'])
        self.assertEqual(row.content_type, "application/json")
        self.assertIn("<script>", row.json["parts"][1]["text"])
        page = self.client.get("/")
        self.assertNotIn(b'alert("x")', page.data)
        self.assertIn("script-src 'self'", page.headers["Content-Security-Policy"])

    def test_upload_filename_cannot_escape_inbox(self):
        raw = b"From: mira@example.com\nSubject: Uploaded\n\nHello"
        response = self.client.post('/api/messages', data={"email": (io.BytesIO(raw), "../../outside.eml")},
                                    headers=self.headers)
        self.assertEqual(response.status_code, 202)
        row = self.queue.message(response.json["id"])
        path = Path(row["email_path"])
        self.assertEqual(path.name, "received.eml")
        self.assertTrue(path.is_relative_to(self.queue.root))

    def test_failed_worker_can_retry_from_checkpoint_without_redelivery(self):
        key = self.receive().json["id"]
        real = self.worker.workflow_factory

        def fail_before_graph(workspace):
            raise RuntimeError("Temporary model outage")

        self.worker.workflow_factory = fail_before_graph
        self.worker.process_one()
        self.assertEqual(self.queue.message(key)["status"], "failed")
        self.worker.workflow_factory = real
        self.assertEqual(self.client.post(f'/api/messages/{key}/retry', headers=self.headers).status_code, 202)
        self.worker.process_one()
        self.assertEqual(self.queue.message(key)["status"], "awaiting_review")
        self.assertEqual(len(self.queue.list_messages()), 1)

    def test_job_recovery_after_restart_and_single_worker_lock(self):
        key = self.receive().json["id"]
        self.queue.claim()
        recovered = MailQueue(self.queue.root)
        recovered.recover()
        self.assertEqual(recovered.message(key)["status"], "queued")
        self.worker.process_one()
        self.assertEqual(self.queue.message(key)["status"], "awaiting_review")
        self.worker.start()
        try:
            another = MailWorker(self.queue, self.worker.calendar)
            with self.assertRaisesRegex(RuntimeError, "already owns"):
                another.start()
        finally:
            self.worker.stop()

    def test_smtp_delivery_queues_without_inline_inference_and_does_not_relay(self):
        receiver = SMTPInbox(self.queue, self.worker, "agent@postbox.test")
        envelope = SimpleNamespace(rcpt_tos=[], original_content=b"From: mira@example.com\r\nSubject: SMTP\r\n\r\nHello")
        self.assertTrue(asyncio.run(receiver.handle_RCPT(None, None, envelope, "other@outside.test", [])).startswith("550"))
        self.assertTrue(asyncio.run(receiver.handle_RCPT(None, None, envelope, "agent@postbox.test", [])).startswith("250"))
        self.assertTrue(asyncio.run(receiver.handle_DATA(None, None, envelope)).startswith("250"))
        self.assertEqual(self.models, [])
        self.assertEqual(len(self.queue.list_messages()), 1)
        self.assertTrue(self.worker.wake.is_set())

    def test_approval_cannot_be_replayed_or_applied_before_review(self):
        key = self.receive().json["id"]
        self.assertEqual(self.client.post(f'/api/messages/{key}/decision', json={"decision": "approve"}, headers=self.headers).status_code, 400)
        self.worker.process_one()
        self.client.post(f'/api/messages/{key}/decision', json={"decision": "approve"}, headers=self.headers)
        self.assertEqual(self.client.post(f'/api/messages/{key}/decision', json={"decision": "approve"}, headers=self.headers).status_code, 400)
        self.worker.process_one()
        self.assertEqual(len(self.client.get('/api/overview').json['local_outbox']), 1)

    def test_bad_inputs_and_unknown_messages_are_rejected(self):
        self.assertEqual(self.client.get('/api/messages/../../.env').status_code, 404)
        self.assertEqual(self.receive(sender="not-an-address").status_code, 400)
        self.assertEqual(self.client.post('/api/messages', data=b'x'*300_001, content_type='message/rfc822', headers=self.headers).status_code, 413)

    def test_kill_switch_persists_and_delivery_token_cannot_resume(self):
        key = self.receive().json['id']
        self.assertEqual(self.client.post('/api/agent/control', json={'enabled': False}).status_code, 403)
        self.assertEqual(self.client.post('/api/agent/control', json={'enabled': False}, headers=self.headers).status_code, 200)
        self.assertFalse(self.client.get('/health').json['agent_enabled'])
        self.assertFalse(self.worker.process_one())
        self.assertEqual(self.queue.message(key)['status'], 'queued')
        self.assertTrue(MailWorker(self.queue, self.worker.calendar).paused)
        self.assertEqual(self.client.post('/api/agent/control', json={'enabled': True}, headers={'Authorization':'Bearer test-ingest-token'}).status_code, 403)
        self.client.post('/api/agent/control', json={'enabled': True}, headers=self.headers)
        self.assertTrue(self.worker.process_one())
        self.assertEqual(self.queue.message(key)['status'], 'awaiting_review')

    def test_profile_closing_persists_and_is_applied_to_new_local_reply(self):
        anonymous = self.app.test_client()
        self.assertEqual(anonymous.get("/api/profile").status_code, 403)
        profile = {"name": "Caleb", "closing": "Kind regards",
                   "about_me": "I coordinate demos with Mira (mira@example.com)."}
        self.assertEqual(self.client.post("/api/profile", json=profile).status_code, 403)
        self.assertEqual(self.client.post("/api/profile", json=profile, headers=self.headers).status_code, 200)
        self.assertEqual(self.client.get("/api/profile").json, profile)
        key = self.receive().json["id"]
        self.worker.process_one()
        self.assertEqual(self.queue.message(key)["state"]["decision"]["priority"], "high")
        self.client.post(f"/api/messages/{key}/decision", json={"decision":"approve"}, headers=self.headers)
        self.worker.process_one()
        reply = self.client.get("/api/overview").json["local_outbox"][0]
        self.assertTrue(reply["body"].endswith("\n\nKind regards,\nCaleb"))

    def test_remove_message_requires_csrf_and_cancels_queued_work(self):
        key = self.receive().json["id"]
        path = f"/api/messages/{key}"
        self.assertEqual(self.client.delete(path).status_code, 403)
        self.assertEqual(self.client.delete(path, headers=self.headers).status_code, 204)
        self.assertEqual(self.client.get(path).status_code, 404)
        self.assertEqual(self.client.get("/api/messages").json["messages"], [])
        self.assertFalse(self.worker.process_one())
        self.assertEqual(self.queue.message(key)["status"], "removed")

    def test_remove_does_not_interrupt_a_running_job(self):
        key = self.receive().json["id"]
        self.assertIsNotNone(self.queue.claim())
        self.assertEqual(self.client.delete(f"/api/messages/{key}", headers=self.headers).status_code, 400)
        self.assertEqual(self.queue.message(key)["status"], "processing")

    def test_bulk_upload_queues_twenty_independent_jobs_in_order(self):
        files = [(io.BytesIO(f"From: bulk@example.com\r\nSubject: Message {i}\r\n\r\nHello".encode()),
                  f"{i}.eml") for i in range(20)]
        response = self.client.post("/api/messages/bulk", data={"email": files}, headers=self.headers)
        self.assertEqual(response.status_code, 200)
        results = response.json["results"]
        self.assertEqual(len({item["id"] for item in results}), 20)
        self.assertTrue(all(item["status"] == "queued" for item in results))
        self.assertEqual(self.models, [])
        jobs = []
        with self.queue.connect() as db:
            jobs = [row["message_id"] for row in db.execute("SELECT message_id FROM jobs ORDER BY id")]
        self.assertEqual(jobs, [item["id"] for item in results])

    def test_bulk_upload_accepts_identical_files_and_reports_invalid_files(self):
        raw = b"From: bulk@example.com\r\nSubject: Duplicate\r\n\r\nHello"
        files = [(io.BytesIO(raw), "one.eml"), (io.BytesIO(raw), "two.eml"),
                 (io.BytesIO(b"Missing sender"), "bad.eml"),
                 (io.BytesIO(b"x" * 256_001), "large.eml")]
        response = self.client.post("/api/messages/bulk", data={"email": files}, headers=self.headers)
        results = response.json["results"]
        self.assertEqual([item["status"] for item in results], ["queued", "queued", "rejected", "rejected"])
        self.assertNotEqual(results[0]["id"], results[1]["id"])
        self.assertEqual(len(self.queue.list_messages()), 2)
        self.assertEqual(self.app.test_client().post("/api/messages/bulk").status_code, 403)

    def test_signout_ends_browser_access_without_pausing_agent(self):
        self.assertEqual(self.client.post('/api/signout').status_code, 403)
        token = self.client.get_cookie("postbox_auth").value
        self.assertEqual(self.client.post('/api/signout', headers=self.headers).status_code, 200)
        replay = self.app.test_client()
        replay.set_cookie("postbox_auth", token)
        self.assertEqual(replay.get('/api/messages').status_code, 403)
        self.assertEqual(self.client.get('/api/messages').status_code, 403)
        self.assertEqual(self.client.get('/api/settings').status_code, 403)
        self.assertEqual(self.client.post('/api/agent/control', json={'enabled':False}, headers=self.headers).status_code, 403)
        self.assertFalse(self.worker.paused)
        page = self.client.get('/')
        self.assertIn(b"Welcome back", page.data)
        self.assertNotIn(b'id="messages"', page.data)
        with self.client.session_transaction() as session:
            new_csrf = session['csrf']
        self.assertNotEqual(new_csrf, self.csrf)
        delivery = self.client.post('/api/messages', data=b'From: sender@example.com\r\nSubject: test\r\n\r\nHello', content_type='message/rfc822', headers={'Authorization':'Bearer test-ingest-token'})
        self.assertEqual(delivery.status_code, 202)
        self.assertEqual(self.client.post('/enter',data={'csrf':new_csrf}).status_code,302)
        self.assertEqual(self.client.get('/api/messages').status_code,200)

    def test_kill_switch_interrupts_between_graph_nodes_and_resumes_checkpoint(self):
        key = self.receive().json['id']
        original = self.queue.progress
        def pause_after_update(key, text):
            original(key, text)
            self.worker.set_paused(True)
        with patch.object(self.queue, 'progress', side_effect=pause_after_update):
            self.worker.process_one()
        self.assertEqual(self.queue.message(key)['status'], 'queued')
        self.assertEqual(self.client.get('/api/overview').json['bookings'], [])
        self.worker.set_paused(False)
        self.worker.process_one()
        self.assertEqual(self.queue.message(key)['status'], 'awaiting_review')
