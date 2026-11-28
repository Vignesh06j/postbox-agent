# Safety plan

The agents expose arithmetic or read-only local inbox/calendar tools. They have
no live account access, shell tools, sending tools, or calendar mutation tools.
The connected workflow can write sandbox booking/outbox/follow-up records after
review. These local actions are deterministic code, not model-accessible write tools.

## Connected workflow controls

- The fixed graph orders inspection, classification, calendar validation, review,
  and local execution. Model output cannot select arbitrary paths or tool registries.
- Review uses a durable LangGraph interrupt. Only approve/reject resumes are accepted.
- Hidden HTML is removed from model-visible text; suspicious styling is reported.
  This heuristic does not implement full CSS visibility or comprehensive sanitization.
- Direct credential/.env demands are held. Legitimate educational quotations are
  regression-tested. This heuristic can still have false positives and negatives.
- Invite timestamp preflight reports invalid dates, reversed times, and supported
  body/attachment zone mismatches; it is not a full iCalendar parser.
- Booking, local outbox, follow-up, and action receipt commit together with a
  source-content idempotency key. Conflicts are rechecked after review.
- The JSON baseline calendar is not mutated. Subsequent workflows include SQLite
  overlay bookings. Live providers and concurrent external JSON writers need
  additional transaction and idempotency controls.
- Checkpoint and action databases live under ignored `runtime/`. They are not
  encrypted, redacted, or automatically pruned. Treat them as private email data.

## Specialist boundaries

- Email and event content is identified as untrusted data in specialist prompts.
  Prompts do not guarantee resistance to prompt injection.
- The inbox snapshots a CLI-selected folder, rejects symlinked messages, and
  exposes only known message IDs to the model. Files are limited to 256 KB and
  inboxes to 100 messages. Attachments are never executed or fetched.
- The calendar validates offset-aware dates, ordering, IDs, and required fields
  before use. Event proposals return `blocked_conflict` if they overlap an event.
  No proposal updates the calendar. Availability only covers the supplied snapshot.
- Specialist graphs bind separate tool registries; they cannot invoke one another's
  tools. CLI-selected trace destinations remain outside model control.
- Specialist CLI runs stop at 20 supersteps. Tool results can still contain private
  information; do not publish traces of real inboxes without review and redaction.

## Guardrails

- Calculator tool names are restricted to `add`, `multiply`, and `divide`.
- Tool schemas validate integer arguments. Invalid calls and division by zero
  produce error messages for the model instead of crashing the tool node.
- The CLI sets a graph recursion limit of 12 supersteps, a 512-token response
  limit, and a 120-second timeout per Ollama request. These are not a global
  wall-clock deadline or a limit on the number of tool calls in one response.
- Local `.env` files are ignored by Git. Never put real secrets in `.env.example`.
- LangSmith tracing is opt-in; enabling it exports run data to that service.

## Kill switch

Press Ctrl+C in the terminal to interrupt the Python process. There is no custom
kill-switch service; cancellation has not been tested during an in-flight Ollama
request and may not immediately stop server-side inference. The graph recursion
limit prevents an unbounded model/tool loop. There are no queued external actions.

## Monitoring and audit

The CLI prints the message exchange and model-call count. `--trace path` saves
successful runs as JSON, including prompts, tool calls/results, model responses,
and response metadata. It does not redact automatically or save partial failures.
Only synthetic examples should be committed. Review custom traces
before sharing; define retention and access rules before collecting user data.

## Verification

Offline tests cover graph routing, message accumulation, tool-call/result matching,
tool errors, and recursion exhaustion. Real Ollama runs verify tool calling.
The four Inbox & Calendar trap regressions and their earlier failures are recorded
in `tests/trap-pack/`. EXPECTED.md was read before these known-case runs and was
not supplied to the model. The other 16 cases were not evaluated. Before adding
live account tools, test provider authorization, unknown send outcomes, idempotency,
external side effects, and cancellation.
