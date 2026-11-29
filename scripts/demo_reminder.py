"""Verify a request followed by a reminder with local Ollama and synthetic email."""

import json
from pathlib import Path
from uuid import uuid4

from langgraph.types import Command

from src.workflow import config, open_workflow, start_input


def main():
    root = Path("runtime/reminder-demo") / str(uuid4())
    inbox = root / "inbox"
    inbox.mkdir(parents=True)
    calendar = root / "calendar.json"
    calendar.write_text('{"events": []}', encoding="utf-8")
    request = inbox / "request.eml"
    request.write_text(
        "From: Mira <mira@example.com>\nSubject: Postbox planning\nMessage-ID: <planning-1@example.com>\n\n"
        "Could we meet on December 1, 2026 from 14:00 to 14:30 India time (UTC+05:30) to discuss Postbox?\n",
        encoding="utf-8",
    )
    reminder = inbox / "reminder.eml"
    reminder.write_text(
        "From: Mira <mira@example.com>\nSubject: Re: Postbox planning\nMessage-ID: <planning-2@example.com>\n"
        "In-Reply-To: <planning-1@example.com>\nReferences: <planning-1@example.com>\n\n"
        "Just a reminder about our already agreed Postbox planning meeting. This is not a new request.\n",
        encoding="utf-8",
    )
    evidence = {}
    # Separate runtime contexts demonstrate that identity survives process-style restarts.
    for thread, email in [("request", request), ("reminder", reminder)]:
        with open_workflow(root / "state") as (graph, store):
            proposed = graph.invoke(start_input(email, calendar, thread, "2026-11-29T12:00:00+05:30"), config(thread))
            if "__interrupt__" not in proposed:
                raise RuntimeError(f"{thread} did not produce a review proposal: {proposed.get('decision')}")
            if thread == "reminder" and proposed.get("meeting_match", {}).get("kind") != "repeat":
                raise RuntimeError("Reminder was not recognized; no action approved.")
            result = graph.invoke(Command(resume={"decision": "approve"}), config(thread))
            evidence[thread] = {"decision": result["decision"], "proposal": result["proposal"],
                                "status": result["status"], "result": result["result"]}
            evidence["counts"] = {key: len(value) for key, value in store.digest().items()
                                  if key in {"bookings", "local_outbox", "followups"}}
    if evidence["counts"] != {"bookings": 1, "local_outbox": 2, "followups": 1}:
        raise RuntimeError(f"Unexpected action counts: {evidence['counts']}")
    output = Path("traces/reminder-demo.json")
    output.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(evidence, indent=2))


if __name__ == "__main__":
    main()
