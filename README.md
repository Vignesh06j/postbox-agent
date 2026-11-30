<div align="center">
  <p><img src="src/static/postbox.svg" alt="Postbox mailbox logo" width="96" /></p>
  <h1>Postbox Agent</h1>
  <p><strong>A local inbox and calendar workspace powered by LangGraph</strong></p>
  <p>
    <a href="https://github.com/calebjubal/postbox-agent/stargazers"><img src="https://img.shields.io/github/stars/calebjubal/postbox-agent" alt="GitHub stars" /></a>
    <a href="https://github.com/calebjubal/postbox-agent/graphs/contributors"><img src="https://img.shields.io/github/contributors/calebjubal/postbox-agent" alt="GitHub contributors" /></a>
    <a href="pyproject.toml"><img src="https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&amp;logoColor=white" alt="Python 3.11 or newer" /></a>
    <a href="docs/workflow.md"><img src="https://img.shields.io/badge/Workflow-LangGraph-225690" alt="LangGraph workflow" /></a>
    <a href="LICENSE"><img src="https://img.shields.io/badge/License-Apache%202.0-blue.svg" alt="Apache License 2.0" /></a>
  </p>
  <p>Import email, check availability, and turn clean meeting requests into bookings, reply drafts, and follow-ups.</p>
</div>

## Quick start

Install Git and [uv](https://docs.astral.sh/uv/getting-started/installation/). On GitHub, select **Fork**, then use the HTTPS URL from **Code** on your fork. In the commands below, replace `YOUR_GITHUB_USER` with your username. To run the upstream repo without forking, use `calebjubal` instead. These commands use PowerShell and Python 3.12.

~~~powershell
git clone https://github.com/YOUR_GITHUB_USER/postbox-agent.git
cd postbox-agent
uv sync --python 3.12 --locked --link-mode copy
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
~~~

Copy mode avoids hardlink errors on some Windows filesystems. On macOS or Linux,
use `[ -f .env ] || cp .env.example .env` in place of the PowerShell copy command.

Choose a model provider:

- **Ollama.** Install and start [Ollama](https://ollama.com/download), then run `ollama pull qwen3.5:latest`. Postbox checks that the model is installed and Ollama loads it on demand.
- **Groq fallback.** Set `GROQ_API_KEY` in your shell or ignored `.env` using a key from the [Groq console](https://console.groq.com/keys). If the configured Ollama model is unavailable, Postbox uses [GPT-OSS 20B](https://console.groq.com/docs/model/openai/gpt-oss-20b) for tool calling and structured output. Set `POSTBOX_ALLOW_GROQ_FALLBACK=false` for local-only inference.

~~~powershell
uv run --locked python -m src.web --port 5050
~~~

Open <http://127.0.0.1:5050>, enter your display name, and choose **Open workspace**. Under **Receive an email**, import the included [meeting request](data/inbox/meeting.eml). It requests November 30, 2026 at 14:00 IST, which is after the app's fixed November 20, 2026 demo clock. Check **Inbox** for the result, then **Calendar** and **Replies & follow-ups**. Keep the Flask terminal open while you use the app. Press Ctrl+C there to stop it.

> Groq inference sends email content and relevant profile context to Groq. Keep keys in your shell or ignored `.env`. If neither provider is available, the email stays saved. Fix the configuration and retry it from the inbox.

### Optional LangSmith links

The app runs without a LangSmith account. To see traces for new executions, use your own LangSmith key and set the following in the ignored `.env`:

~~~dotenv
LANGSMITH_TRACING=true
LANGSMITH_API_KEY=replace_with_your_key
LANGSMITH_PROJECT=postbox-agent
~~~

Restart Flask and process an email. In its detail view, select **Run traces → Open in LangSmith**. Initial runs, retries, and approval resumes have separate links. If the trace is still uploading, try again shortly. LangSmith access is governed by your workspace permissions, and traces can include email content and model inputs. See the [LangSmith setup guide](https://docs.langchain.com/langsmith/trace-with-langchain) and [Postbox troubleshooting](docs/web-inbox.md#troubleshooting).

To generate a trace for a particular email without starting Flask, run this from the repository root after enabling tracing in `.env`:

~~~powershell
uv run --env-file .env python -m src.workflow run --email data/inbox/trace-meeting.eml --thread langsmith-test-008
~~~

Replace `--email` with the file you want to trace and choose a fresh `--thread` value for each new run. Open the configured LangSmith project and match the run's input `thread_id` to the value you passed. CLI runs use a separate workspace and appear in LangSmith rather than in the Postbox inbox.

## How the local workflow works

~~~text
Browser import / HTTP / SMTP
             ↓
     Durable SQLite queue → one email at a time
             ↓
     Main → Inbox: read, inspect, classify
             ↓
     Main → Calendar: check identity and availability
             ↓
     Main → Inbox: queue local reply and follow-up
~~~

- **Inbox** shows progress, security findings, and per-email results. Non-meeting mail skips the calendar.
- **Calendar** combines the read-only calendar snapshot with local bookings. Settings control the IANA display timezone, week start, and afternoon preference.
- **Automatic booking** requires a clean security assessment, an available slot within the workday, and an actual meeting request grounded in the email body. Recognized reminders reuse the existing booking.
- **Profile** stores the owner's reply closing and optional context about projects and important contacts. A listed sender address can raise priority. Security and availability checks still apply.
- **Stop agent** pauses processing while new deliveries remain queued. SQLite checkpoints support restart recovery, and local action receipts protect against duplicate bookings and replies.

Replies remain in the local outbox. See [the workflow guide](docs/workflow.md), [web inbox setup](docs/web-inbox.md), and [safety controls and limits](SAFETY.md).

### Web command

| Flag | Default | Purpose |
| --- | --- | --- |
| `--port <port>` | `5000` | Local dashboard HTTP port |
| `--smtp-port <port>` | `1025` | Local SMTP port for `agent@postbox.test` |
| `--no-smtp` | Off | Start with browser and HTTP intake only |

Use a different port if the terminal reports that one is occupied. SMTP accepts the configured local inbox address and does not relay email.

### Workflow CLI

The CLI uses a separate default workspace. For a reproducible sample, set the reference time before the fixture's meeting date:

~~~powershell
uv run python -m src.workflow run --email data/inbox/meeting.eml --thread sample-001 --reference-time "2026-11-29T12:00:00+05:30" --require-review
uv run python -m src.workflow status --thread sample-001
uv run python -m src.workflow resume --thread sample-001 --decision approve
uv run python -m src.workflow digest
~~~

Use a new thread ID for a new run, `continue --thread <id>` after a failed step, or `history --thread <id>` to inspect checkpoints. The standalone specialist commands are `uv run python -m src.inbox_agent` and `uv run python -m src.calendar_agent`.

## Configuration and storage

Copy [`.env.example`](.env.example) on first setup. Shell environment variables take precedence. Restart Flask after changing configuration.

| Setting | Default or purpose |
| --- | --- |
| `OLLAMA_BASE_URL` | `http://127.0.0.1:11434` |
| `OLLAMA_MODEL` | `qwen3.5:latest` |
| `GROQ_API_KEY` | Optional hosted fallback credential |
| `GROQ_MODEL` | `openai/gpt-oss-20b` |
| `POSTBOX_ALLOW_GROQ_FALLBACK` | `true`. Set to `false` to keep inference local |
| `POSTBOX_MAIL_ROOT` | `runtime/web`, the dashboard's persistent workspace |
| `POSTBOX_CALENDAR` | `data/calendar.json`, the read-only availability snapshot |
| `POSTBOX_INBOX_ADDRESS` | `agent@postbox.test` |
| `POSTBOX_AUTO_ACTIONS` | `true`. Set to `false` to review clean local actions |
| `POSTBOX_INGEST_TOKEN` | Optional HTTP delivery token. Generated locally when unset |
| `LANGSMITH_TRACING` | `false`. When enabled, run data is sent to LangSmith |
| `LANGSMITH_API_KEY` | Required only to send traces or resolve LangSmith links |
| `LANGSMITH_PROJECT` | `postbox-agent` |

The web workspace holds raw emails, queue entries, the owner account, profile preferences, checkpoints, and local actions. The workflow CLI stores its data in `runtime/default/` unless you pass `--workspace`. Keep real mail, private calendars, and unredacted traces out of Git.

## Tools and documentation

### Application stack

| Tool | Used for | Documentation |
| --- | --- | --- |
| Python and uv | Runtime, dependency installation, and lockfile | [Python](https://docs.python.org/3/), [uv](https://docs.astral.sh/uv/) |
| LangGraph and `langgraph-checkpoint-sqlite` | Agent routing, review interrupts, and SQLite checkpoints | [Graph API](https://docs.langchain.com/oss/python/langgraph/graph-api), [Persistence](https://docs.langchain.com/oss/python/langgraph/persistence) |
| LangChain and Pydantic | Model tool calls, security middleware, and structured output validation | [Tools](https://docs.langchain.com/oss/python/langchain/tools), [Guardrails](https://docs.langchain.com/oss/python/langchain/guardrails), [Pydantic](https://docs.pydantic.dev/latest/) |
| Ollama and `langchain-ollama` | Preferred local inference with Qwen3.5 | [Ollama](https://docs.ollama.com/), [ChatOllama](https://docs.langchain.com/oss/python/integrations/chat/ollama) |
| Groq and `langchain-groq` | Optional hosted inference fallback with GPT-OSS 20B | [Groq](https://console.groq.com/docs/overview), [ChatGroq](https://docs.langchain.com/oss/python/integrations/chat/groq) |
| HTTPX and python-dotenv | Ollama availability probe and local environment loading | [HTTPX](https://www.python-httpx.org/), [python-dotenv](https://bbc2.github.io/python-dotenv/) |
| Flask, Jinja, HTML, CSS, and JavaScript | Dashboard, HTTP API, templates, and browser interactions | [Flask](https://flask.palletsprojects.com/en/stable/), [Jinja](https://jinja.palletsprojects.com/en/stable/), [Web platform](https://developer.mozilla.org/en-US/docs/Web) |
| aiosmtpd and Python `email` | Local SMTP intake and MIME parsing | [aiosmtpd](https://aiosmtpd.aio-libs.org/en/latest/), [MIME parsing](https://docs.python.org/3/library/email.parser.html) |
| PyJWT | Signed local browser sessions | [PyJWT](https://pyjwt.readthedocs.io/en/stable/) |
| SQLite and Python `sqlite3` | Durable mail queue, account and profile storage, and local action records | [SQLite](https://www.sqlite.org/docs.html), [Python sqlite3](https://docs.python.org/3/library/sqlite3.html) |
| Python `zoneinfo` and `tzdata` | IANA timezone conversion, including daylight saving changes | [zoneinfo and its data sources](https://docs.python.org/3/library/zoneinfo.html) |
| LangSmith | Optional workflow tracing | [LangSmith](https://docs.langchain.com/langsmith/home) |
| MCP Python SDK | Read-only fixed scheduling clock | [MCP server guide](https://modelcontextprotocol.io/docs/develop/build-server) |
| Python `unittest` | Regression tests | [unittest](https://docs.python.org/3/library/unittest.html) |

### Agent tool inventory

| Area | Tool | What it does |
| --- | --- | --- |
| Connected inbox | `read_email` | Reads the single email selected by the workflow. |
| Standalone inbox | `list_messages` | Lists local message IDs and headers. |
| Standalone inbox | `read_message` | Reads a known message ID and supported MIME content. |
| Standalone inbox | `propose_reply` | Creates an unsent reply proposal for a known email. |
| Inbox security | `check_sender_headers` | Reports configured-domain and Reply-To discrepancies. |
| Inbox security | `read_mime_alternatives` | Returns plain text, HTML, and supported decoded text attachments as untrusted evidence. |
| Inbox security | `assess_message_security` | Inspects the selected email and recommends continuing, quarantining, or seeking review. |
| Calendar | `list_events` | Lists events from the local snapshot. |
| Calendar | `find_free_slots` | Finds fitting intervals within a requested window. |
| Calendar | `propose_event` | Validates an event against existing bookings and returns a proposal. |
| Calculator quickstart | `add`, `multiply`, `divide` | Demonstrate tool calling in the standalone LangGraph example. |

The connected workflow writes bookings, reply drafts, and follow-ups through local action handlers after validation. See the [agent design](AGENT.md), [workflow guide](docs/workflow.md), [web inbox guide](docs/web-inbox.md), and [safety controls](SAFETY.md) for setup, implementation details, and limits.

## Test and inspect

~~~powershell
uv run python -m unittest discover -s tests -v
~~~

Tests cover email intake, queue recovery, calendar routing, timezone handling, approvals, sessions, and model selection. The [security trial results](tests/trap-pack/security-tools/RESULTS.md) record known cases and observed model behavior. They are useful for checking regressions, but model inspection can miss attacks.

| Path | What to look for |
| --- | --- |
| [`src/`](src/) | Flask UI, LangGraph orchestration, security tools, and specialists |
| [`data/`](data/) | Synthetic inbox fixtures and calendar snapshot |
| [`docs/`](docs/) | Setup, workflow, and graph diagrams |
| [`tests/`](tests/) | Regression tests and security trial results |

## Contributors

<table>
  <tr>
    <td align="center">
      <a href="https://github.com/calebjubal">
        <img src="https://avatars.githubusercontent.com/u/85286527?v=4&amp;s=128" width="72" height="72" alt="calebjubal's GitHub avatar" /><br />
        <strong>calebjubal</strong>
      </a>
    </td>
    <td align="center">
      <a href="https://github.com/Vignesh06j">
        <img src="https://avatars.githubusercontent.com/u/342167472?v=4&amp;s=128" width="72" height="72" alt="Vignesh06j's GitHub avatar" /><br />
        <strong>Vignesh06j</strong>
      </a>
    </td>
  </tr>
</table>

[View contribution history](https://github.com/calebjubal/postbox-agent/graphs/contributors)

## Star history

[![Star history for Postbox](https://api.star-history.com/svg?repos=calebjubal/postbox-agent&type=date)](https://www.star-history.com/?repos=calebjubal%2Fpostbox-agent&type=date)

## License

Postbox is licensed under the OSI-approved [Apache License 2.0](LICENSE).

