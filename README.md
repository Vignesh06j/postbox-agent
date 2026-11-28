# postbox-agent

Local inbox and calendar agents built on the [LangGraph Python quickstart](https://docs.langchain.com/oss/python/langgraph/quickstart),
using [ChatOllama](https://docs.langchain.com/oss/python/integrations/chat/ollama)
and `qwen3.5:latest`. The calculator tutorial remains available in `src/agent.py`.

## Inbox and calendar agents

Start the connected, persistent workflow:

```powershell
uv sync --python 3.12 --locked
uv run python -m src.workflow run --email data/inbox/meeting.eml --thread meeting-001
uv run python -m src.workflow status --thread meeting-001
# Review the displayed proposal before approving local sandbox actions.
uv run python -m src.workflow resume --thread meeting-001 --decision approve
uv run python -m src.workflow digest
uv run python -m src.workflow history --thread meeting-001
```

The graph connects email/thread reading, triage, calendar checks, persistent
review, local booking, simulated reply outbox, follow-up filing, and digest reports.
SQLite checkpoints survive restarts; transactional receipts prevent replay
duplicates. The JSON calendar stays read-only; bookings use a SQLite overlay.
Nothing is sent through a real email provider. Runtime data defaults to ignored
`runtime/default/`.

Read [the workflow guide](docs/workflow.md) for its diagram, LangGraph methods,
state, tools, persistence, recovery, policy, and limits. Read [trap regression
results](tests/trap-pack/RESULTS.md) for four evaluated cases and preserved failures.
EXPECTED.md was read before evaluation and is never supplied to the model.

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
| Inbox | List messages, read MIME email, propose reply | `src/inbox_agent.py` |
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

The 22 offline tests exercise graph routing, arithmetic, message accumulation,
call counting, tool errors, recursion limits, MIME parsing, reply proposals,
calendar validation, availability, conflicts, specialist tool isolation, persistent
review, restart recovery, lost-acknowledgement replay, relative dates, and newsletter handling.
Reproduce known-case trap runs with:

```powershell
uv run python -m scripts.evaluate_traps --trusted-domain quillfeather.example.com
```

That domain is explicit fixture configuration, not inferred company identity.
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
