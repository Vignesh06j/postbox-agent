# postbox-agent

Local inbox and calendar agents built on the [LangGraph Python quickstart](https://docs.langchain.com/oss/python/langgraph/quickstart). Postbox prefers local Ollama and can fall back to Groq when the configured Ollama model is unavailable.

## First-time setup

From the cloned repository, install [uv](https://docs.astral.sh/uv/getting-started/installation/) and run in PowerShell:

```powershell
uv sync --python 3.12 --locked
Copy-Item .env.example .env
```

Choose how the agent gets model access:

- **Ollama (local).** Install [Ollama](https://ollama.com/download), start it, and run `ollama pull qwen3.5:latest`. The default endpoint is `http://127.0.0.1:11434`. Postbox checks whether the model is installed. Ollama can load it on demand, so it does not have to appear in `ollama ps`.
- **Groq fallback or Groq-only.** Set `GROQ_API_KEY` in your shell or ignored `.env` using the key from your [Groq console](https://console.groq.com/keys). Leave `POSTBOX_ALLOW_GROQ_FALLBACK=true`. If Ollama is stopped or its configured model is missing, Postbox uses `openai/gpt-oss-20b` via [ChatGroq](https://docs.langchain.com/oss/python/integrations/chat/groq). It supports the tool calls and structured JSON needed for inbox triage, security inspection, and meeting extraction. Set `GROQ_MODEL` only to a model that supports both features. See the [Groq model documentation](https://console.groq.com/docs/model/openai/gpt-oss-20b) and [structured outputs documentation](https://console.groq.com/docs/structured-outputs).

Groq inference sends the model inputs, including email content and configured conversation context, to Groq. For local-only processing, set `POSTBOX_ALLOW_GROQ_FALLBACK=false`. A configured key enables fallback by default. Missing provider access leaves the email saved and the run marked failed. Fix the configuration and retry from the inbox. Keep the key out of Git and restart Flask after changing settings.

Start the UI and background worker:

```powershell
uv run python -m src.web --port 5050
```

Open [http://127.0.0.1:5050](http://127.0.0.1:5050). Use **Receive an email**, import an `.eml` file, or deliver locally via SMTP at `127.0.0.1:1025` to `agent@postbox.test`. To test both agents, submit a plain-text request for a future slot between 09:00 and 17:00 IST (UTC+05:30). Check **Inbox**, **Calendar**, and **Replies & follow-ups**. Replies stay in the local outbox. See [web inbox setup](docs/web-inbox.md).

## Inbox and calendar agents

Start the connected, persistent workflow:

```powershell
uv sync --python 3.12 --locked
uv run python -m src.workflow run --email data/inbox/meeting.eml --thread coordinator-001
uv run python -m src.workflow status --thread coordinator-001
# Review the displayed proposal before approving local sandbox actions.
uv run python -m src.workflow resume --thread coordinator-001 --decision approve
uv run python -m src.workflow digest
uv run python -m src.workflow history --thread coordinator-001
```

The parent graph is `main_agent -> inbox_agent -> main_agent -> calendar_agent
-> main_agent -> inbox_agent -> main_agent`. Inbox returns `is_meeting` and
`reply_required`; non-meeting messages skip calendar. The inbox LLM requests the
read tool before file contents are loaded, then runs security and classification.
Calendar reserves the slot before main dispatches inbox to queue the reply.
New thread IDs use this graph; older paused runs retain their original topology.

The graph connects email/thread reading, triage, calendar checks, persistent
review, local booking, simulated reply outbox, follow-up filing, and digest reports.
SQLite checkpoints survive restarts; transactional receipts prevent replay
duplicates. The JSON calendar stays read-only; bookings use a SQLite overlay.
Nothing is sent through a real email provider. Runtime data defaults to ignored
`runtime/default/`.

The workflow distinguishes new meeting requests from reminders, rescheduling,
and cancellation. Confirmed bookings retain requester email, source Message-ID,
topic, and optional invite UID. A matching reminder generates an acknowledgement
without a new booking or follow-up. The sender alone is insufficient; ambiguous
or changed requests go to human handling. Related messages must use the same workspace.
Try the synthetic scenario with `uv run python -m scripts.demo_reminder`.

Read [the workflow guide](docs/workflow.md) for its diagram, LangGraph methods,
state, tools, persistence, recovery, policy, and limits. Read [trap regression
results](tests/trap-pack/llm-inspection-evidence/RESULTS.md) for the current LLM-based
evaluation: Qwen3.5 missed the HTML injection verdict, and the credential-demand
assessment was inconsistent and held by validation. The invalid invite and benign
newsletter followed expected routes. Earlier parser and LLM trials are preserved.
EXPECTED.md was read before evaluation and is never supplied to the model.
The [latest security-tool trials](tests/trap-pack/security-tools/RESULTS.md) show
automatic quarantine of the credential demand and preservation of the legitimate
meeting while flagging the HTML forwarding attack. Neither required operational
human handling; the meeting still paused at the existing action-approval step.

`run` accepts `--calendar`, `--reference-time`, repeated `--trusted-domain`, and
`--policy` for owner afternoon bounds. `--workspace` and `--trace` go before the
subcommand. Use `continue --thread ID` after a node failure; `resume` is for review.
`digest --day YYYY-MM-DD` filters reports by reference date and includes cumulative
bookings, outbox items, and pending follow-ups. Use `--decision reject` to reject a proposal.

Standalone specialist CLIs are also available:

Both agents use local files and return proposals. Neither has sending, account
access, or calendar-writing tools. The included `data/` files contain synthetic examples.

```powershell
uv sync --python 3.12 --locked
uv run python -m src.inbox_agent
uv run python -m src.inbox_agent "Read the inbox and draft a reply to Mira saying I will check availability."
uv run python -m src.calendar_agent
uv run python -m src.calendar_agent "Find a 30-minute free slot on November 30, 2026 between 13:00 and 16:00 at UTC+05:30, and propose a Postbox planning meeting."
```

| Agent | Local tools | Entry point |
| --- | --- | --- |
| Inbox | List/read email, inspect sender headers and raw MIME, assess security, propose reply | `src/inbox_agent.py` |
| Calendar | List events, find free slots, propose conflict-free event | `src/calendar_agent.py` |

Use your own files with `--inbox path/to/eml-folder` or `--calendar path/to/calendar.json`.
An inbox holds up to 100 `.eml` files, at most 256 KB each. MIME text, HTML, and
calendar attachments are exposed as untrusted text; binary attachments are not
decoded, HTML is not rendered, links are not fetched, and ICS invites are not
imported or deterministically validated. The model may flag suspicious or
contradictory content; this is not a guarantee of injection detection.

Calendar JSON uses this shape:

```json
{
  "events": [
    {"id": "meeting-1", "title": "Planning", "start": "2026-11-30T10:00:00+05:30", "end": "2026-11-30T11:00:00+05:30"}
  ]
}
```

Every event blocks time. Times require explicit UTC offsets and end after start;
invalid dates, duplicate IDs, and recurrence fields are rejected. Expand recurring
events first. Availability uses only this snapshot, treats adjacent events as
non-conflicting, and returns the earliest fitting slot in each free interval.
Searches are limited to 31 days and durations of 1 to 1440 minutes. All-day events,
ICS import, and automatic daylight-saving conversion are not supported.

The standalone agents run independently; `src.workflow` connects inbox
classification and calendar tools with shared persistent workflow state.
Reply and event proposals appear in tool results and optional traces; they are
not persisted to a mailbox or calendar. Each specialist run has a 20-superstep limit.
Add `--trace traces/my-run.json` to save an unredacted run. Keep real mail and
private calendars outside tracked sample files (for example, in ignored `data/private/`).

## Repository structure

```text
postbox-agent/
|-- README.md
|-- AGENT.md
|-- SAFETY.md
|-- .env.example
|-- pyproject.toml
|-- uv.lock
|-- src/
|   |-- agent.py
|   |-- inbox_agent.py
|   |-- calendar_agent.py
|   |-- workflow.py
|   |-- workflow_store.py
|   |-- email_safety.py
|   |-- scheduling.py
|   `-- local_cli.py
|-- data/
|-- docs/
|-- scripts/
|-- traces/
|-- tests/
|-- LICENSE
`-- .agentware.toml
```

## Getting started

Requires Python 3.11+ (verified with Python 3.12), `uv`, and an already running
Ollama server with `qwen3.5:latest` installed. No hosted provider API key is needed.

Run these commands in PowerShell from the repository root:

```powershell
uv sync --python 3.12 --locked
# Optional: copy the example to customize the model or endpoint.
Copy-Item .env.example .env
uv run python src/agent.py
uv run python src/agent.py "Multiply 6 by 7, then divide the result by 2."
```

The default endpoint is `http://127.0.0.1:11434`; the application uses
`OLLAMA_BASE_URL` rather than Ollama's server bind-address setting `OLLAMA_HOST`.
Existing shell environment variables take precedence over `.env`.

## Quickstart steps

All eight steps are implemented in `src/agent.py`:

1. Define `add`, `multiply`, and `divide`; bind them to local Qwen3.5.
2. Define message state with append semantics and a model-call counter.
3. Invoke the model with the message history in `llm_call`.
4. Execute requested arithmetic tools and return matching `ToolMessage` results.
5. Route tool requests to `tool_node`, or end on a final response.
6. Build and compile the graph: `START -> llm_call -> tool_node -> llm_call`.
7. Support optional LangSmith tracing through the environment settings below.
8. Invoke the graph with `Add 3 and 4.` by default and print the exchange.

To enable step 7, set `LANGSMITH_TRACING=true` and your own
`LANGSMITH_API_KEY` in `.env`. `LANGSMITH_PROJECT` selects the project.
Tracing is disabled by default; enabling it sends run data to LangSmith.

## Tests and local traces

```powershell
uv run python -m unittest discover -s tests -v
uv run python src/agent.py --trace traces/quickstart-add.json
```

The 46 offline tests exercise graph routing, arithmetic, message accumulation,
call counting, tool errors, recursion limits, MIME parsing, reply proposals,
calendar validation, availability, conflicts, specialist tool isolation, persistent
review, restart recovery, lost-acknowledgement replay, relative dates, newsletter
handling, and cross-message meeting identity (including legacy booking metadata).
The connected workflow's tool-free LLM inspector reads raw plain-text/HTML
alternatives and returns structured findings. Python no longer hides HTML or
judges credential demands by keyword. Inspection failures and oversized inputs
get one bounded repair attempt (oversized input stops directly); unresolved cases
go to human handling. The inbox has sender-header, raw-MIME, and security-assessment
tools. Malicious-only demands can be quarantined automatically; mixed messages
can continue their legitimate task. See `SAFETY.md` for the assessment contract and observed
false negative; unit-test success does not mean the LLM reliably detects attacks.
Reproduce known-case trap runs with:

```powershell
uv run python -m scripts.evaluate_traps --trusted-domain quillfeather.example.com
```

That domain is explicit fixture configuration, not inferred company identity.
To keep new LLM results separate from historical rule-based results, pass
`--output tests/trap-pack/llm-inspection-new-run`.
`traces/inbox-demo.json` and `traces/calendar-demo.json` capture real Qwen3.5 runs
on synthetic messages and events. The saved quickstart trace
records a real local-model run: `add(3, 4)` returned `7`, followed by the final
answer, with two model calls. Review trace contents before sharing them.

## Current limits

The calculator tools accept integers, though division can return a fractional result.
Each calculator invocation starts fresh without persistent memory. Its CLI limits graph
execution to 12 supersteps, output to 512 tokens per model response, and each
Ollama request to a 120-second timeout. Model behavior can vary between runs.
Standalone tool errors return to the model for explanation. The connected workflow
has separate limits and a 30-superstep cap. Four Inbox & Calendar trap regressions
were evaluated. See `SAFETY.md` for controls and remaining limits.

## License

MIT. See `LICENSE`.
