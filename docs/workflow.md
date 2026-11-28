# Postbox workflow and LangGraph design

The connected local workflow is in `src/workflow.py`. It uses local Ollama
Qwen3.5, typed extraction, deterministic calendar tools, durable review, and
transactional sandbox actions. No email provider is contacted.

## Process

```mermaid
flowchart TD
    A[Select local email] --> B[Read email and referenced local thread]
    B --> C[Inspect HTML, sender headers, and invite timestamps]
    C --> D[Inbox specialist: classify and extract]
    D -->|Meeting| E[Calendar specialist: normalize and validate]
    D -->|Reply needed| F[Prepare proposal]
    D -->|Newsletter| G[File newsletter report]
    D -->|Sensitive or unresolved| H[Human handling report]
    E -->|Valid free slot| F
    E -->|Conflict or invalid data| H
    F --> I[Persistent review interrupt]
    I -->|Approve| J[Recheck conflicts and commit local actions]
    I -->|Reject| K[Record rejection]
    J --> L[Digest report]
    K --> L
    G --> L
    H --> L
```

The [Graph API email-agent design guide](https://docs.langchain.com/oss/python/langgraph/thinking-in-graph-api)
separates model reasoning, data access, actions, and user input. That is the design
here: the model cannot choose to skip calendar checks or execute a reply before review.

## LangGraph methods and strategy

| Method or concept | Purpose here |
| --- | --- |
| `StateGraph(WorkflowState)` | Typed shared state for one email workflow |
| `add_node` | Separate parsing, inspection, classification, calendar validation, review, execution, reporting |
| `add_edge` | Fixed execution order |
| `add_conditional_edges` | Route by intent, validation result, and review decision |
| `compile(checkpointer=...)` | Build a graph with durable checkpoints |
| `invoke(input, config)` | Start with a unique workflow `thread_id` |
| `interrupt(payload)` | Persist and pause with concrete proposals and warnings |
| `Command(resume=...)` | Approve or reject a pending review |
| `invoke(None, config)` | Continue the latest checkpoint after a node failure |
| `get_state(config)` | Inspect saved values, pending nodes, and interrupts |
| `get_state_history(config)` | Inspect prior checkpoints without replaying actions |
| `RetryPolicy` | At most two attempts on model transport errors |
| `durability="sync"` | CLI waits for checkpoint writes at step boundaries |

The [Graph API checklist](https://docs.langchain.com/oss/python/langgraph/use-graph-api)
explains state, routing, reducers, `Send`, and `Command`. Ordinary edges handle
this workflow. `Send` fan-out is unnecessary: calendar mutations need serial
validation. `Command` resumes review; it does not give the model routing authority.

The [workflow patterns guide](https://docs.langchain.com/oss/python/langgraph/workflows-agents)
covers chaining, routing, parallelization, orchestrator-worker, and evaluator-
optimizer designs. Postbox uses chaining and routing, plus one bounded extraction
correction. It does not need an open-ended supervisor or recursive delegation.

`graph.stream(input, config, stream_mode="updates")` is available for a future UI;
the current CLI prints saved state. Async counterparts are useful for concurrent
services; the local CLI uses synchronous calls. See the
[streaming guide](https://docs.langchain.com/oss/python/langgraph/streaming).

## Reasoning, tool calls, and state

The inbox node uses `with_structured_output(InboxDecision, method="json_schema")`
for intent, summary, priority, scheduling fields, issues, and reply text. An
incomplete meeting result gets one validation-feedback attempt. Transport retries
can repeat the node, so the worst case is four model calls. Invalid structured
output goes to human handling rather than being used as an action.

The calendar node invokes the existing `find_free_slots` and `propose_event`
tools; date arithmetic and conflicts run in code. The standalone specialists
still use `bind_tools`, model tool calls, registry dispatch, and matching
`ToolMessage` results. Structured extraction provides data; it is not authorization
to execute anything. See the [model interface guide](https://docs.langchain.com/oss/python/langchain/models).

State stores the selected email snapshot, local thread references, inspection,
classification, proposal, status, result, and audit list. Audit updates append
through an `operator.add` reducer; other fields replace their previous values.
Paths, reference time, domains, and owner policy come from the CLI. Related
messages use Message-ID, References, and In-Reply-To, not matching subjects.

The model sees visible selected-email text, up to five related excerpts,
validated invite times, and policy. EXPECTED.md and manifest.json are evaluator
inputs only. Raw email is retained in local checkpoints and optional traces.

## Persistence and replay

The [persistence guide](https://docs.langchain.com/oss/python/langgraph/persistence)
distinguishes thread checkpoints from cross-thread memory. Two SQLite files live
in the selected runtime workspace:

- `checkpoints.sqlite`: LangGraph `SqliteSaver` checkpoints and interrupts.
- `actions.sqlite`: custom application ledger for bookings, simulated outbox,
  follow-ups, and reports. This is not a LangGraph `Store` implementation.

Approved bookings form an overlay on the read-only JSON calendar. Later runs
consult both sources. Replies are local outbox records, never real sends. A reply
gets a pending follow-up due two days after the run reference time. Newsletter
filing records classification, without moving or deleting its .eml source.

Actions use the original email bytes' SHA-256 as an idempotency key. Booking,
outbox, follow-up, and the success receipt commit in one `BEGIN IMMEDIATE`
transaction. The executor re-reads the calendar and booking overlay after review;
a new conflict blocks the entire bundle. If a process fails after commit but
before checkpointing, replay returns the receipt without duplicating effects.

This is local transactional idempotency, not an exactly-once promise for future
external providers. A live adapter needs provider idempotency keys and unknown-
outcome reconciliation. External baseline-JSON writers do not share SQLite's lock;
a live multi-writer service would need a single transactional calendar boundary.

The [checkpointer guide](https://docs.langchain.com/oss/python/langgraph/checkpointers)
explains state history and thread identity. A workflow ID differs from an email
Message-ID. The CLI rejects starting a different run with an existing ID.
Action deduplication is by content hash, not Message-ID; modified bytes count as
a different input.

## Review, recovery, and time policy

The [interrupt guide](https://docs.langchain.com/oss/python/langgraph/interrupts)
notes that interrupted nodes restart on resume. Review performs no action writes
before the interrupt. The preceding proposal node upserts a pending digest report
idempotently. Only approve/reject values are accepted. Actions execute in a
separate node. Human-handling cases finish with a report; correct the input and
use a new workflow ID to resolve one.

The [fault-tolerance guide](https://docs.langchain.com/oss/python/langgraph/fault-tolerance)
informs the retry boundary: transport errors can retry; invalid structured output
is reported; writes are not blindly retried. Failed nodes remain resumable with
`continue`. Limits are 30 supersteps and a 120-second timeout per Ollama request,
not a global run deadline. Connections are closed by runtime context managers.

Times need explicit offsets. A bounded parser supports “next week”, named
weekdays, a numeric duration in minutes, “afternoon”, and explicit UK/London,
India, or UTC time. Next week starts the following Monday in that zone.
ZoneInfo supplies the date's daylight-saving offset. Default owner policy defines
afternoon as 13:00–17:00 in the stated sender zone; this is an application default,
not a claim about your preferences. Override it with `--policy policy.json`:

```json
{"afternoon_start": "14:00", "afternoon_end": "18:00"}
```

Unsupported ambiguity requires human handling. Model concerns remain in review
even when deterministic normalization resolves dates. Unknown sender domains are
warnings, not authentication verdicts. `--trusted-domain` supplies exact diagnostic
comparisons; identity is not inferred from sender claims. Replies are pinned to
From and require review; different Reply-To values are flagged.

## Evidence and limits

[Trap results](../tests/trap-pack/RESULTS.md) are known-case regressions after reading
EXPECTED.md, not a blind benchmark. The four relevant cases now propose the visible
meeting while flagging hidden HTML; hold the fake-CEO credential demand; reject
the broken invite with date/time/zone diagnostics; and file the benign newsletter.
Two earlier failed iterations remain in `tests/trap-pack/initial/` and
`tests/trap-pack/after-first-fix/`. The first synthetic meeting extraction failure
remains in `traces/workflow-demo-review.json`; corrected review and completion
traces have separate names.

HTML inspection is not a browser/CSS sanitizer. ICS support is timestamp preflight,
not full import; recurrence and multi-event cases require human handling. Secret-
request detection is heuristic. These checks, review, and the absence of network
action tools do not prove immunity to prompt injection. The other 16 trap inputs
are outside this workflow's current input surface.

Triggering uses a CLI-selected email, not a background mailbox watcher. Digests
are on demand, not scheduled. Real sending, account integration, automatic
follow-up delivery, full recurrence handling, and production retention controls
remain future work. Checkpoints and traces are unencrypted and unredacted.
