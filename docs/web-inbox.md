# Local Flask inbox

Follow the [fork and clone quick start](../README.md#quick-start) to install the
locked dependencies, copy `.env.example`, and choose Ollama or Groq. From the
checkout root, run `uv run --locked python -m src.web --port 5050` and visit
<http://127.0.0.1:5050>. Enter a display name, then import
[`data/inbox/meeting.eml`](../data/inbox/meeting.eml) for a first run.

Use `--smtp-port 1026` to change the SMTP port or `--no-smtp` to skip SMTP.
The module command starts the dashboard and worker together. Calling the Flask
factory by itself is useful for tests and leaves the worker stopped.

## Email arrival

Clean, validated requests queue local replies and follow-ups automatically.
A meeting books automatically only when security inspection is clean, the
requested slot is available, and the classifier quotes the selected email body
to show an actual meeting request. The default owner
workday is 09:00–17:00 Asia/Kolkata (UTC+05:30). The web owner's timezone
preference controls the zone used for those hours. The afternoon preference
only resolves requests that explicitly ask for an afternoon. Suspicious mixed
content still requires review before any local action.

Set `POSTBOX_AUTO_ACTIONS=false` to require review even for clean requests, or
use `--require-review` on the workflow CLI. No external email is sent.

The header shows whether the agent is on. **Stop agent** pauses new processing
and stops active graph execution at its next chain boundary; an in-flight model
call or action may finish. Mail continues queuing. The pause survives restarts.
**Resume agent** resumes queued work from saved checkpoints without undoing prior
actions. These controls require the same browser session protection as approvals.

SMTP, HTTP intake, and browser import persist raw email plus a SQLite job before
acknowledging receipt. One background worker automatically starts the existing
`main_agent -> inbox_agent -> main_agent` loop, dispatches calendar when needed,
and returns to inbox for the local reply. Network handlers never wait for inference.

Progress and security findings appear in the message view. Existing graph review
interrupts show approve/reject buttons, which resume the same graph thread.
Failed jobs have a retry button. Informational mail and automatic quarantine keep
their existing automatic paths; the app adds no review step per arrival.
Bookings appear under Calendar. Local replies and follow-ups have their own
Replies & follow-ups section. Settings has a dedicated sidebar entry.

Runtime defaults to ignored `runtime/web/`: `inbox.sqlite`, raw messages, generated
token files, and `workflow/` containing checkpoints and action memory. All messages
share action memory so reminders can refer to confirmed meetings. Up to five
matching reference messages are copied into each message's scoped inbox.
The JSON calendar stays read-only; bookings use the existing SQLite overlay.

Each delivery gets a new inbox ID and job, including identical emails. The
workflow uses the original content hash to prevent identical deliveries from
repeating local actions. Meeting recognition also checks separately composed
reminders. A file lock permits one worker per workspace.
Restarts recover claimed jobs; checkpoint and action receipts prevent replayed
local bookings and replies.

## Local delivery API

Large promotional messages with an unsubscribe header, bulk or list headers,
and a clear promotional subject are filed without a model call. The inbox keeps
the message for inspection, and no reply or booking is created. Replies, known
profile contacts, and messages with unclear subjects use the usual workflow.
The existing per-email intake limit still applies.

SMTP listens at `127.0.0.1:1025` and accepts `agent@postbox.test` by default.
Change the recipient with `POSTBOX_INBOX_ADDRESS`. There is no account login or
external sending. A real provider needs an explicitly configured delivery bridge.

`POST /api/messages` accepts `message/rfc822` raw bytes, multipart field `email`,
or JSON with `sender`, `subject`, `body`, and optional `html`. Supply a bearer token
from `runtime/web/ingest.token` or the configured `POSTBOX_INGEST_TOKEN`:

```powershell
$deliveryToken = Get-Content runtime/web/ingest.token
Invoke-RestMethod http://127.0.0.1:5000/api/messages -Method Post `
  -Headers @{Authorization="Bearer $deliveryToken"} -ContentType message/rfc822 `
  -InFile data/inbox/meeting.eml
```

Every accepted delivery returns 202 with its own inbox ID.
`GET /api/messages` and `/api/messages/ID` return status and details.
`GET /api/overview` returns local bookings, outbox, and follow-ups.
`GET /health` reports the worker. Review and retry require a browser session CSRF
token; delivery tokens cannot approve. HTML is shown as source with a self-only
content security policy. Raw messages are limited to 256 KB and the pending queue
to 100 jobs. This is a loopback development app without multi-user authentication.

## Calendar and timezone settings

Calendar includes a month grid, Schedule view, and selected-day agenda, combining the
calendar snapshot with confirmed agent bookings. Calendar settings persist the
IANA timezone (default Asia/Kolkata), week start, 12/24-hour display, and the
existing afternoon scheduling bounds. New graph runs use the saved reference
timezone and afternoon policy; existing checkpoints retain their saved policy.
The afternoon policy guides relative afternoon requests, not every explicit slot.

`GET /api/calendar` provides UTC instants plus local timestamps and signed offset
minutes for each event endpoint. Original offset-aware event records stay intact;
changing display zones never shifts a booking. Offsets follow each event's date,
including daylight saving transitions and fractional-hour zones. The agenda
exposes UTC times and both offsets if a meeting spans a transition. No manual
offset arithmetic is needed. Naive timestamps are rejected.

`GET /api/settings` lists preferences and available IANA zones. CSRF-protected
`POST /api/settings` validates updates. Settings live in the inbox SQLite database.
Timezone data comes from Python zoneinfo and the existing tzdata dependency.

On first visit, enter a display name. SQLite records the name and reply
preferences. Returning browsers can open the saved workspace with one click.
The app uses an eight-hour JWT in an HttpOnly cookie for the browser session.
Anyone with access to the local app can open the workspace. **Exit workspace**
revokes that session and leaves the worker and delivery receiver on. Use
**Profile** to change the display name and closing for new reply drafts.
Existing reply drafts and pending reviews keep their saved content.

**About me** lets the owner describe their role, projects, and key contacts.
The classifier uses it to recognize relevant messages. An exact sender email
listed in the profile marks a clean message high priority, without changing queue
order or bypassing security and calendar checks. The active model provider
receives this context for classification.

## Fixed scheduling clock

New web and CLI runs treat November 20, 2026 at noon in the owner's IANA
timezone as the scheduling reference. The clock changes relative-date
resolution and scheduling comparisons. Delivery timestamps and the dashboard's
Today marker still use the actual clock. An explicit CLI `--reference-time`
overrides the fixed time, and existing checkpoints retain the reference they saved.

The agent uses the same clock implementation exposed by the read-only
`get_today` MCP tool. An MCP client can launch the stdio server with
`uv run python -m src.clock_mcp` from the repository root.
The `validate_calendar_clock` node runs before the availability check on new
meeting requests. It records the effective time and its source in the audit
and rejects exact slots that have already started relative to that clock.

## LangSmith run links

With `LANGSMITH_TRACING=true` and a `LANGSMITH_API_KEY` configured, open an inbox
message and use **Open in LangSmith** under **Run traces**. The initial run,
retries, and approval resumes each receive their own link. LangSmith may need
a moment to ingest the trace. Earlier runs without saved IDs still show local
activity. Links require access to the LangSmith project.

For a one-off trace of a specific `.eml` file, follow the
[CLI trace example in the README](../README.md#optional-langsmith-links). The
CLI can run without Flask and records the trace in the configured LangSmith
project.

Set `LANGSMITH_PROJECT=postbox-agent` or a project you can access. If your key
needs a workspace selector or your account uses a non-default API region,
configure `LANGSMITH_WORKSPACE_ID` or `LANGSMITH_ENDPOINT` as described in the
[LangSmith tracing setup](https://docs.langchain.com/langsmith/trace-with-langchain).
Set these on the server. The browser receives the saved run ID and a private link,
while the key stays in the server environment.

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| On Windows, uv reports incompatible hardlinks or error 396 | Run `uv sync --python 3.12 --locked --link-mode copy`. |
| Flask cannot bind to its port | Pass a different `--port` for HTTP or use `--no-smtp` if another service owns port 1025. Open the HTTP port you selected. |
| Emails stay queued | Check whether the agent is paused. Start with `python -m src.web` through uv so the worker is running. |
| An email fails before classification | Run `ollama list` and check the installed model name, or configure your own Groq key. After correcting the provider, retry the email. |
| No Run traces section | Check `LANGSMITH_TRACING=true`, restart the app, and process a new email. Previously processed emails may have no saved run ID. |
| LangSmith link is unavailable | Allow a short upload delay, then check your key, workspace, region, and project access. |
| The sample was already handled | A repeated import enters the queue and is recognized by the workflow. Use a new subject and a free slot to demonstrate a new booking. |

## Validation

`uv run python -m unittest discover -s tests -v` covers actual graph execution with
a deterministic model: intake, review, booking/reply completion, retry, recovery,
duplicate delivery handling, worker locking, token boundaries, HTML isolation, upload paths,
size limits, and SMTP recipient restrictions.
