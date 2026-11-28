# Agent design

## Purpose

Provide separate local inbox and calendar assistants using Qwen3.5 through Ollama.
The connected `src/workflow.py` graph coordinates them through a fixed process:
read, inspect, classify, validate calendar, prepare, review, execute locally, report.
See `docs/workflow.md` for the full design and official documentation references.
The inbox assistant reads MIME emails, performs triage, and proposes reply drafts.
The calendar assistant reads a calendar snapshot, finds availability, and validates
event proposals. The original calculator quickstart remains available.

## Architecture

- Entry point: `uv run python src/agent.py [prompt] [--trace path]`.
- Model: `ChatOllama`, default `qwen3.5:latest`, temperature 0, thinking disabled.
- Orchestration: LangGraph `StateGraph` with model/tool nodes and conditional routing.
- Inputs and outputs: a CLI text prompt and the full printed message exchange.
- State: an append-only message list and model-call count for a single invocation.
- Standalone storage: optional JSON trace; no checkpointer.
- Connected storage: SQLite checkpoints plus a transactional local action ledger.
- Services: local Ollama at `http://127.0.0.1:11434`; optional LangSmith tracing.

Implementation is in `src/agent.py`. Dependencies are declared in `pyproject.toml`
and pinned in `uv.lock`.

The shared `build_agent` factory binds each specialist's tool registry and system
prompt to a separate compiled graph. `src/inbox_agent.py` snapshots a user-selected
`.eml` folder; `src/calendar_agent.py` validates a user-selected JSON calendar.
`src/local_cli.py` handles specialist execution and optional trace output.
Run specialists with `uv run python -m src.inbox_agent` or
`uv run python -m src.calendar_agent`. For coordination, use
`uv run python -m src.workflow run --email PATH --thread ID`. Inbox classification
uses structured output, and calendar validation calls deterministic tools.
There is no open-ended model supervisor.

## Tools and permissions

Each graph has its own registry: calculator (`add`, `multiply`, `divide`), inbox
(`list_messages`, `read_message`, `propose_reply`), or calendar (`list_events`,
`find_free_slots`, `propose_event`). Calls outside a graph's registry return an
error. The CLI selects source paths before invocation. Inbox tools use opaque
snapshot IDs, never model-selected file paths. Drafts and event proposals do not
mutate source files. No tool can send mail, schedule events, browse, or run shell
commands. No API key is required for local Ollama; LangSmith requires one if enabled.

## Execution and evaluation

See `README.md` for setup and commands. Run offline tests with
`uv run python -m unittest discover -s tests -v`. Real arithmetic runs are stored
in `traces/`. Specialist tests validate MIME input, proposals without writes,
timezone-aware availability, conflict blocking, invalid event rejection, and tool
isolation. Tool errors return to the model; connection failures and graph
recursion exhaustion terminate the CLI with an error. Check the Ollama endpoint
and model tag before retrying. No automatic model downloads or server startup occur.

## Track

Inbox & Calendar (T1). Metadata in `.agentware.toml` remains subject to the event's schema.
