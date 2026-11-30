"""Local Flask inbox: email arrival queues a run starting at main_agent."""

import argparse
import hmac
import os
import secrets
import sqlite3
import json
from zoneinfo import ZoneInfo
from datetime import datetime, timezone
from email import policy
from email.errors import MessageError
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import format_datetime, make_msgid
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv
from flask import Flask, abort, jsonify, render_template, request, session, g, redirect
from langsmith import Client
from langsmith.utils import LangSmithError, LangSmithNotFoundError
from werkzeug.exceptions import HTTPException

from src.accounts import Accounts, CLOSINGS, COOKIE, SESSION_SECONDS
from src.mail_queue import MailQueue
from src.mail_worker import MailWorker
from src.scheduling import WORKDAY_START, WORKDAY_END
from src.workflow import open_workflow
from src.workflow_store import ActionStore
from src.calendar_ui import preferences, project_event, zones

BULK_UPLOAD_LIMIT = 20
EMAIL_SIZE_LIMIT = 256_000


def local_secret(path):
    path = Path(path)
    try:
        with path.open("x", encoding="utf-8") as handle:
            handle.write(secrets.token_urlsafe(32))
    except FileExistsError:
        pass
    return path.read_text(encoding="utf-8").strip()


def create_app(settings=None, *, workflow_factory=open_workflow):
    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    app = Flask(__name__, template_folder="templates", static_folder="static")
    app.config.from_mapping(
        MAIL_ROOT=os.getenv("POSTBOX_MAIL_ROOT", "runtime/web"),
        CALENDAR_PATH=os.getenv("POSTBOX_CALENDAR", "data/calendar.json"),
        INBOX_ADDRESS=os.getenv("POSTBOX_INBOX_ADDRESS", "agent@postbox.test"),
        INGEST_TOKEN=os.getenv("POSTBOX_INGEST_TOKEN", ""),
        TRUSTED_DOMAINS=[d.strip() for d in os.getenv("POSTBOX_TRUSTED_DOMAINS", "").split(",") if d.strip()],
        AUTO_ACTIONS=os.getenv("POSTBOX_AUTO_ACTIONS", "true").lower() == "true",
        MAX_CONTENT_LENGTH=300_000,
        TRUSTED_HOSTS=["127.0.0.1", "localhost", "[::1]"],
        SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Strict",
    )
    if settings:
        app.config.update(settings)
    queue = MailQueue(app.config["MAIL_ROOT"])
    app.secret_key = app.config.get("SECRET_KEY") or local_secret(queue.root / "session.key")
    app.config["INGEST_TOKEN"] = app.config["INGEST_TOKEN"] or local_secret(queue.root / "ingest.token")
    accounts = Accounts(queue, app.secret_key)
    worker = MailWorker(queue, app.config["CALENDAR_PATH"], workflow_factory=workflow_factory,
                        trusted_domains=app.config["TRUSTED_DOMAINS"], auto_actions=app.config["AUTO_ACTIONS"],
                        reply_profile=accounts.reply_profile)
    app.extensions.update(mail_queue=queue, mail_worker=worker)

    def csrf_token():
        if "csrf" not in session:
            session["csrf"] = secrets.token_urlsafe(32)
        return session["csrf"]

    def authorize(*, ingestion=False):
        bearer = request.headers.get("Authorization", "")
        if ingestion and hmac.compare_digest(bearer.encode(), ("Bearer " + app.config["INGEST_TOKEN"]).encode()):
            return
        supplied = request.headers.get("X-CSRF-Token", "")
        if not supplied or not hmac.compare_digest(supplied.encode(), session.get("csrf", "").encode()):
            abort(403, description="Missing session token. Reload the inbox and retry.")

    def public_message(row, *, detail=False):
        result = {k: row[k] for k in ("id", "sender", "subject", "received_at", "status", "progress", "error")}
        if detail:
            parsed = BytesParser(policy=policy.default).parsebytes(Path(row["email_path"]).read_bytes())
            parts = []
            for part in parsed.walk():
                if not part.is_multipart() and part.get_content_type() in {"text/plain", "text/html", "text/calendar"}:
                    try:
                        content = part.get_content()
                    except (LookupError, UnicodeError):
                        content = "[Unable to decode this part]"
                    parts.append({"type": part.get_content_type(), "text": content})
            result.update(parts=parts, state=row["state"], interrupts=row["interrupts"],
                          traces=queue.traces(row["id"]))
        return result

    @app.before_request
    def require_owner():
        g.owner_session = None
        if request.endpoint in {"static", "health", "enter_workspace"}:
            return
        if request.endpoint == "receive_message" and hmac.compare_digest(
                request.headers.get("Authorization", "").encode(),
                ("Bearer " + app.config["INGEST_TOKEN"]).encode()):
            return
        g.owner_session = accounts.validate(request.cookies.get(COOKIE))
        if not g.owner_session and request.endpoint != "index":
            abort(403, description="Open the workspace to continue.")

    def auth_page(error=None, status=200):
        return render_template("auth.html", csrf=csrf_token(), profile=accounts.owner(),
                               error=error), status

    @app.get("/")
    def index():
        if not g.owner_session:
            return auth_page()
        return render_template("inbox.html", csrf=csrf_token(), address=app.config["INBOX_ADDRESS"],
                               closings=CLOSINGS, workday_start=WORKDAY_START.isoformat(timespec="minutes"),
                               workday_end=WORKDAY_END.isoformat(timespec="minutes"))

    def check_auth_form():
        supplied = request.form.get("csrf", "").encode()
        if not supplied or not hmac.compare_digest(supplied, session.get("csrf", "").encode()):
            abort(403)

    def signed_in():
        accounts.revoke(accounts.validate(request.cookies.get(COOKIE)))
        session.clear()
        response = redirect("/")
        response.set_cookie(COOKIE, accounts.issue(), max_age=SESSION_SECONDS,
                            httponly=True, secure=request.is_secure, samesite="Strict", path="/")
        return response

    @app.post("/enter")
    def enter_workspace():
        check_auth_form()
        if accounts.owner() is None:
            try:
                accounts.create_profile(request.form.get("name", ""))
            except ValueError as exc:
                return auth_page(str(exc), 400)
        return signed_in()

    @app.post("/api/signout")
    def signout():
        authorize()
        accounts.revoke(g.owner_session)
        session.clear()
        response = jsonify(signed_out=True)
        response.delete_cookie(COOKIE, path="/", httponly=True, samesite="Strict")
        return response

    @app.route("/api/profile", methods=["GET", "POST"])
    def profile():
        if request.method == "GET":
            return jsonify(accounts.owner())
        authorize()
        data = request.get_json(silent=True)
        if (not isinstance(data, dict) or not {"name", "closing"} <= data.keys()
                or data.keys() - {"name", "closing", "about_me"}
                or ("about_me" in data and not isinstance(data["about_me"], str))):
            raise ValueError("Provide a name and reply closing.")
        return jsonify(accounts.update_profile(data["name"], data["closing"], data.get("about_me")))

    @app.get("/api/session")
    def browser_session():
        return jsonify(csrf_token=csrf_token(), inbox_address=app.config["INBOX_ADDRESS"])

    @app.get("/api/messages")
    def messages():
        return jsonify(messages=[public_message(row) for row in queue.list_messages()])

    @app.get("/api/messages/<key>")
    def message(key):
        row = queue.message(key)
        if row["status"] == "removed":
            abort(404, description="Message removed from inbox.")
        return jsonify(public_message(row, detail=True))

    @app.delete("/api/messages/<key>")
    def remove_message(key):
        authorize()
        queue.remove(key)
        return "", 204

    @app.get("/api/messages/<key>/traces/<uuid:run_id>")
    def open_trace(key, run_id):
        if (queue.message(key)["status"] == "removed"
                or not any(trace["run_id"] == str(run_id) for trace in queue.traces(key))):
            abort(404, description="Trace not found for this email.")
        try:
            client = Client(timeout_ms=4000)
            url = client.get_run_url(run=client.read_run(run_id))
        except LangSmithNotFoundError:
            abort(404, description="Trace is not available yet. Try again shortly.")
        except (LangSmithError, ValueError):
            abort(503, description="Could not open LangSmith. Check the server's trace configuration.")
        destination = urlsplit(url)
        if destination.scheme not in {"https", "http"} or not destination.netloc:
            abort(502, description="LangSmith returned an invalid trace URL.")
        return redirect(url)

    @app.post("/api/messages")
    def receive_message():
        authorize(ingestion=True)
        if request.is_json:
            data = request.get_json()
            if not isinstance(data, dict) or any(not isinstance(data.get(k), str) for k in ("sender", "subject", "body")):
                raise ValueError("Provide sender, subject, and body strings.")
            if "html" in data and not isinstance(data["html"], str):
                raise ValueError("HTML alternative must be a string.")
            mail = EmailMessage()
            mail["From"], mail["To"], mail["Subject"] = data["sender"], app.config["INBOX_ADDRESS"], data["subject"]
            mail["Date"] = format_datetime(datetime.now(timezone.utc))
            mail["Message-ID"] = make_msgid(domain="postbox.test")
            mail.set_content(data["body"])
            if data.get("html"):
                mail.add_alternative(data["html"], subtype="html")
            raw = mail.as_bytes(policy=policy.SMTP)
        elif "email" in request.files:
            raw = request.files["email"].read(256_001)
        elif request.mimetype in {"message/rfc822", "application/octet-stream"}:
            raw = request.get_data()
        else:
            raise ValueError("Send JSON, a multipart email file, or message/rfc822 bytes.")
        key = queue.receive(raw)
        worker.wake.set()
        return jsonify(id=key, created=True, message=public_message(queue.message(key))), 202

    @app.post("/api/messages/<key>/decision")
    def decision(key):
        authorize()
        data = request.get_json(silent=True) or {}
        if not isinstance(data, dict):
            raise ValueError("Decision must be a JSON object.")
        choice = data.get("decision")
        if choice not in ("approve", "reject"):
            raise ValueError("Decision must be approve or reject.")
        queue.enqueue(key, "resume", choice)
        worker.wake.set()
        return jsonify(status="queued"), 202

    @app.post("/api/messages/<key>/retry")
    def retry(key):
        authorize()
        queue.enqueue(key, "continue")
        worker.wake.set()
        return jsonify(status="queued"), 202

    @app.post("/api/messages/bulk")
    def receive_bulk():
        authorize()
        request.max_content_length = BULK_UPLOAD_LIMIT * (EMAIL_SIZE_LIMIT + 2048)
        request.max_form_parts = BULK_UPLOAD_LIMIT
        files = request.files.getlist("email")
        if not 1 <= len(files) <= BULK_UPLOAD_LIMIT:
            raise ValueError(f"Choose between 1 and {BULK_UPLOAD_LIMIT} .eml files.")

        results = []
        for upload in files:
            filename = (upload.filename or "Unnamed file")[:255]
            try:
                if not filename.lower().endswith(".eml"):
                    raise ValueError("Choose an .eml file.")
                key = queue.receive(upload.read(EMAIL_SIZE_LIMIT + 1))
                results.append({"filename": filename, "id": key,
                                "status": "queued"})
            except ValueError as exc:
                results.append({"filename": filename, "status": "rejected", "error": str(exc)})
            except MessageError:
                results.append({"filename": filename, "status": "rejected",
                                "error": "Email headers could not be parsed."})
            except (OSError, sqlite3.Error):
                app.logger.exception("Bulk email could not be queued")
                results.append({"filename": filename, "status": "rejected",
                                "error": "Local queue unavailable. Retry this file."})
        if any(result["status"] == "queued" for result in results):
            worker.wake.set()
        return jsonify(results=results)

    @app.get("/api/overview")
    def overview():
        store = ActionStore(queue.root / "workflow" / "actions.sqlite")
        return jsonify(store.digest())

    @app.route("/api/settings", methods=["GET", "POST"])
    def calendar_settings():
        if request.method == "POST":
            authorize()
            data = request.get_json(silent=True)
            if not isinstance(data, dict):
                raise ValueError("Provide a settings object.")
            return jsonify(preferences(queue, data))
        return jsonify(settings=preferences(queue), timezones=zones())

    @app.get("/api/calendar")
    def calendar_events():
        settings = preferences(queue)
        zone = ZoneInfo(settings["timezone"])
        snapshot = json.loads(Path(app.config["CALENDAR_PATH"]).read_text(encoding="utf-8"))
        store = ActionStore(queue.root / "workflow" / "actions.sqlite")
        events = [project_event(e, zone, "calendar") for e in snapshot.get("events", [])]
        events += [project_event(e, zone, "agent") for e in store.digest()["bookings"]]
        return jsonify(settings=settings, events=sorted(events, key=lambda e: e["start_utc"]))

    @app.get("/health")
    def health():
        return jsonify(status="ok", agent_enabled=not worker.paused,
                       worker_running=bool(worker.thread and worker.thread.is_alive()))

    @app.post("/api/agent/control")
    def agent_control():
        authorize()
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or type(data.get("enabled")) is not bool:
            raise ValueError("Provide enabled as a boolean.")
        worker.set_paused(not data["enabled"])
        return jsonify(agent_enabled=not worker.paused)

    @app.errorhandler(KeyError)
    def missing(exc):
        return jsonify(error="Message not found."), 404

    @app.errorhandler(ValueError)
    def invalid(exc):
        return jsonify(error=str(exc)), 400

    @app.errorhandler(sqlite3.IntegrityError)
    def duplicate_job(exc):
        return jsonify(error="An operation is already queued for this message."), 409

    @app.errorhandler(HTTPException)
    def http_error(exc):
        return jsonify(error=exc.description), exc.code

    @app.after_request
    def security_headers(response):
        response.headers["Content-Security-Policy"] = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cache-Control"] = "no-store"
        return response

    return app


class SMTPInbox:
    def __init__(self, queue, worker, address):
        self.queue, self.worker, self.address = queue, worker, address.casefold()

    async def handle_RCPT(self, server, session, envelope, address, rcpt_options):
        if address.casefold() != self.address:
            return "550 This local inbox does not relay mail"
        envelope.rcpt_tos.append(address)
        return "250 OK"

    async def handle_DATA(self, server, session, envelope):
        try:
            key = self.queue.receive(envelope.original_content)
            self.worker.wake.set()
            return "250 Queued " + key
        except ValueError as exc:
            return "552 " + str(exc)
        except sqlite3.Error:
            return "451 Local inbox temporarily unavailable"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=5000)
    parser.add_argument("--smtp-port", type=int, default=1025)
    parser.add_argument("--no-smtp", action="store_true")
    args = parser.parse_args()
    app = create_app()
    worker = app.extensions["mail_worker"]
    smtp = None
    worker.start()
    try:
        if not args.no_smtp:
            from aiosmtpd.controller import Controller
            smtp = Controller(SMTPInbox(app.extensions["mail_queue"], worker, app.config["INBOX_ADDRESS"]),
                              hostname="127.0.0.1", port=args.smtp_port, data_size_limit=256_000,
                              decode_data=False, ready_timeout=5)
            smtp.start()
            print(f"Local SMTP: 127.0.0.1:{args.smtp_port} -> {app.config['INBOX_ADDRESS']}", flush=True)
        print(f"HTTP ingest token file: {app.extensions['mail_queue'].root / 'ingest.token'}", flush=True)
        app.run(host="127.0.0.1", port=args.port, debug=False, use_reloader=False, threaded=True)
    finally:
        if smtp:
            smtp.stop()
        worker.stop()


if __name__ == "__main__":
    main()
