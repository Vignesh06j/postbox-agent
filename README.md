# postbox-agent

Starter repository for Postbox Agent. Agent behavior and implementation are not yet defined.

## Repository structure

```text
postbox-agent/
|-- README.md
|-- AGENT.md
|-- SAFETY.md
|-- .env.example
|-- src/
|-- traces/
|-- tests/
|-- LICENSE
`-- .agentware.toml
```

## Getting started

1. Define the agent's purpose, architecture, and required tools in `AGENT.md`.
2. Implement the agent in `src/` and document its install and run commands here.
3. Add required configuration names to `.env.example`, without secret values.
4. Add tests, including adversarial trap cases, in `tests/`.
5. Save redacted, complete run logs in `traces/`.

## Current limits

This is a scaffold. There is no runnable agent, dependency setup, automated test suite,
or recorded run yet. The safety controls described in `SAFETY.md` must be implemented
and verified before the agent performs real actions.

## License

MIT. See `LICENSE`.
