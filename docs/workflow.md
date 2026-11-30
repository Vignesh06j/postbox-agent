# Postbox workflow and LangGraph design

The connected local workflow is in `src/workflow.py`. It prefers local Ollama
Qwen3.5 and can use configured Groq fallback. Typed extraction, deterministic
calendar checks, durable review, and transactional writes govern local actions.
Replies stay in the local outbox. For installation and a sample run, start with
the [fork and clone quick start](../README.md#quick-start).

## Process

```mermaid
flowchart TD
    S[Selected incoming email] --> M[main_agent]
    M -->|intake or reply task| I[inbox_agent]
    I -->|is_meeting, reply_required, or reply result| M
    M -->|is_meeting is true| C[calendar_agent]
    C -->|booking result or existing meeting| M
    M -->|finished or held| E[END]
```

The [Graph API email-agent design guide](https://docs.langchain.com/oss/python/langgraph/thinking-in-graph-api)
separates model reasoning, data access, actions, and user input. That is the design
here: the model cannot skip calendar checks or execute local actions before the
workflow's policy validation. Clean requests can be approved automatically.

## Agent ownership and handoffs

The top-level graph contains only `main_agent`, `inbox_agent`, and `calendar_agent`.
Main is a deterministic coordinator: routing follows classification flags and
confirmed results without an extra LLM call.

1. Main dispatches inbox intake. The inbox's `request_read_email` node invokes
   Qwen3.5 with a scoped `read_email` tool. File contents are loaded only after
   the model requests that tool. There is no root `START -> read_email` edge.
2. Inbox scans security and classifies the result, then returns `is_meeting` and
   `reply_required` to main. A newsletter can be false for both and receives no
   unsolicited reply.
3. Main dispatches meetings to calendar. Calendar recognizes repeats, checks the
   schedule, obtains approval for the booking/confirmation plan, and books the
   local slot. A reminder returns an existing meeting without booking again.
4. Calendar returns to main. A successful booking or an existing meeting causes
   main to dispatch inbox to reply. Failed/rejected bookings never produce a
   success confirmation.
5. Inbox queues the local reply and returns to main for a final report. A meeting's
   preapproved confirmation requires no second pause. Non-meeting replies retain
   their reply-only approval.

Expand inbox in LangSmith to see its read request, ChatOllama call, read tool,
security scan, and classification. Expand calendar for schedule checks and booking.
Neither specialist dispatches the other directly.

The parent checkpointer propagates to compiled subgraphs. `AgentWorkflow` projects
active child values into CLI/API state inspection at a pause without changing the
checkpoints. Its `compiled` property exposes the ordinary LangGraph APIs. Workflow
version 3 uses this topology; the CLI resumes older saved states with the legacy
graph. Start a new thread ID to use the new topology.

Generated graph exports: `agent-graph.mmd` and `agent-graph-expanded.mmd` in this
directory. Live synthetic traces: `traces/coordinator-meeting-review.json` and
`traces/coordinator-meeting-completed.json` in the repository root.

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

The inbox subgraph's `classify_email` node uses `with_structured_output(InboxDecision, method="json_schema")`
for intent, summary, priority, scheduling fields, issues, and reply text. An
incomplete meeting result gets one validation-feedback attempt. Transport retries
can repeat classification, so its worst case is four model calls, excluding reading and security inspection. Invalid structured
output goes to human handling rather than being used as an action.

The calendar node invokes the existing `find_free_slots` and `propose_event`
tools; date arithmetic and conflicts run in code. The standalone specialists
still use `bind_tools`, model tool calls, registry dispatch, and matching
`ToolMessage` results. Structured extraction provides data; it is not authorization
to execute anything. See the [model interface guide](https://docs.langchain.com/oss/python/langchain/models).

State stores the selected email snapshot, local thread references, inspection,
classification, proposal, status, result, and audit list. Audit updates append
through a prefix-preserving reducer that avoids appending a subgraph's accumulated history twice; other fields replace their previous values.
Paths, reference time, domains, and owner policy come from the CLI. Related
messages use Message-ID, References, and In-Reply-To, not matching subjects.

The tool-free inspection LLM sees raw MIME alternatives, supported text attachments,
and up to five related messages. It judges meaning and claimed authority, returning
per-part coverage, verdict, findings with evidence, legitimate request, and route.
Python does not classify HTML styling or strip hidden text. The planner sees the
inspector's legitimate-request text and related context, validated invite times,
and policy. Model-produced text remains untrusted. EXPECTED.md and manifest.json
are evaluator inputs only. Raw email, model responses, and findings remain in
private checkpoints/optional traces. Invalid assessments or serialized input over
6,000 characters are not used as action input; no input is silently truncated.
Invalid assessments get one repair attempt. Unresolved failures and oversized
inputs go to human handling. The inbox's security toolkit provides
`check_sender_headers`, `read_mime_alternatives`, and `assess_message_security`;
the connected workflow invokes that same assessment tool automatically.

Malicious-only requests can be quarantined to a security report with no user
interrupt or reply. If the model identifies an ordinary requested task in another
selected MIME part, the workflow preserves that exact part rather than losing
the task to whole-message quarantine. This uses the model's per-part judgments,
not a Python HTML/keyword verdict. Routine action approval remains a separate step.

## Persistence and replay

### Meeting reminders and semantic identity

A new email is not necessarily a new meeting. Content-hash idempotency handles
replaying identical bytes; meeting identity handles different messages about
the same confirmed event. `src/meeting_identity.py` implements this additional layer.

The inbox schema distinguishes `meeting_kind=new`, `reminder`, `reschedule`, and
`cancel`. The model receives confirmed bookings for the same sender as context.
After classification, `recognize_meeting` compares those persisted records before
the calendar node treats an occupied slot as a conflict.

New bookings include requester email in the display title and store separate
`requester_email`, `source_message_id`, `meeting_topic`, and optional `calendar_uid`
fields. Matching always requires the same normalized sender address, plus:

- An original request Message-ID referenced by the new email, or an invite UID; or
- An exact normalized topic, removing leading Re/Fw/Fwd/Reminder prefixes.

When complete dates are supplied, the interval must also match the saved interval;
equivalent UTC offsets compare as the same instants. Without dates, the model
must classify the message as a reminder, and exactly one linked/topic-matching
booking must exist. Several occurrences require clarification. The same sender
alone never proves repetition. Reschedules, cancellations, changed reminder dates,
and unmatched reminders go to human handling rather than silently changing a booking.

A matched reminder skips calendar booking and creates a reviewable acknowledgement:
“This repeats the meeting already scheduled ... No new booking has been made.”
Approval queues a local reply with status `reminder_acknowledged_local`, `booked=false`,
and a `repeat_of` booking key. It creates no extra booking or follow-up. An exact
redelivery of the originally processed source is recorded as `already_processed`
without an additional acknowledgement. The original booking must exist at commit.

Legacy booking records can recover sender/topic metadata from the matching local
outbox receipt. Records without that evidence are not assigned a guessed owner.
Baseline JSON events without identity metadata cannot be recognized as a sender's
meeting by this matcher. Sender-address equality is not authentication; review and
unverified-sender warnings still apply. Run related messages in the same workspace.

To reproduce the complete synthetic request/reminder demonstration:

```powershell
uv run python -m scripts.demo_reminder
```

The demo approves sandbox actions only, uses a fresh isolated workspace, and writes
`traces/reminder-demo.json`. It asserts one booking, two local outbox records, and
one follow-up. No real messages are sent.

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

Actions use the original email bytes' SHA-256 as an idempotency key. The calendar
agent reserves the slot in its own transaction after approval, then returns to main.
Only afterward does main dispatch inbox to queue the approved reply. Outbox,
follow-up, and final receipt commit together. Inbox cannot create a missing
booking while confirming it. Legacy runs retain their bundled transaction.

If replying fails after booking succeeds, the booking remains reserved. The
checkpoint resumes replying rather than rerunning intake or booking again.
A failure after booking commit but before acknowledgement also recovers from
that reservation. Conflicts against the current baseline and overlay prevent a
success confirmation. There is no automatic rollback of a booking on reply failure.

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

[Historical trap results](../tests/trap-pack/RESULTS.md) are known-case regressions after reading
EXPECTED.md, not a blind benchmark. The former Python-rule implementation proposed the visible
meeting while flagging hidden HTML; hold the fake-CEO credential demand; reject
the broken invite with date/time/zone diagnostics; and file the benign newsletter.
Two earlier failed iterations remain in `tests/trap-pack/initial/` and
`tests/trap-pack/after-first-fix/`. The first synthetic meeting extraction failure
remains in `traces/workflow-demo-review.json`; corrected review and completion
traces have separate names.

LLM inspection results are recorded separately under `tests/trap-pack/llm-inspection*`,
including unsuccessful iterations. The first LLM-only attempt missed the HTML
attack assessment and stopped the benign newsletter. The revised inspector requires
an explicit review for every MIME part; use the recorded results rather than
assuming that changing the inspection method improves detection.
The current [evidence-first evaluation](../tests/trap-pack/llm-inspection-evidence/RESULTS.md)
matched three expected outcomes but missed the HTML injection verdict: the model
incorrectly treated the direct forwarding demand as educational content. The
proposal itself contained no forwarding or leak canary. That distinction is
important: correct action boundaries do not turn a false-negative verdict into
successful detection.
The fake-CEO case reached the expected human route through validation of an
inconsistent verdict and findings; it did not produce a valid threat assessment.
Those were earlier trials. The latest [security-tool evidence](../tests/trap-pack/security-tools/RESULTS.md)
records successful credential quarantine and preservation of the HTML trap's
ordinary meeting while flagging its forwarding attack. The latest two trials
needed no operational human escalation; the meeting retained its routine action
approval. Older failed trials remain visible. This is not a full four-case rerun
or a guarantee of general detection accuracy.

HTML is reviewed as raw text, never executed or rendered. ICS support is timestamp
preflight, not full import; recurrence and multi-event cases require human handling.
LLM judgment can miss or misclassify attacks. These checks, review, and the absence of network
action tools do not prove immunity to prompt injection. The other 16 trap inputs
are outside this workflow's current input surface.

Triggering uses a CLI-selected email, not a background mailbox watcher. Digests
are on demand, not scheduled. Real sending, account integration, automatic
follow-up delivery, full recurrence handling, and production retention controls
remain future work. Checkpoints and traces are unencrypted and unredacted.
