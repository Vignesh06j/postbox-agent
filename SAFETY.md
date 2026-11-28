# Safety plan

These are implementation requirements, not controls already enforced by this scaffold.

## Guardrails

- Treat documents, messages, and tool output as untrusted data, not authority.
- Validate inputs and restrict tools to the permissions needed for the task.
- Require explicit user authorization for external side effects.
- Keep credentials out of source code, tests, and traces.
- Define limits on runtime, retries, tool calls, and spending before enabling execution.

## Kill switch

TODO: Implement and document how an operator stops an active run, cancels pending
actions, and revokes credentials. Verify that stopping prevents further tool calls.

## Monitoring and audit

TODO: Record run identifiers, timestamps, tool actions, approval decisions, outcomes,
and failures. Redact secrets and personal data before committing logs to `traces/`.
Define retention and access rules before collecting real user data.

## Verification

Add tests for prompt injection, denied permissions, malformed inputs, tool failures,
resource limits, and the kill switch. Record actual trap pack results in `tests/`;
do not report passing results until those tests have been run.
