"""Common CLI runner for local specialist agents."""

import argparse
import json
from pathlib import Path

from langchain.messages import HumanMessage


def run_cli(name, description, source_flag, default_source, default_prompt, factory):
    parser = argparse.ArgumentParser(prog=name, description=description)
    parser.add_argument("prompt", nargs="?", default=default_prompt)
    parser.add_argument(source_flag, type=Path, default=Path(default_source), dest="source")
    parser.add_argument("--trace", type=Path, help="Save a full local JSON trace (not redacted).")
    args = parser.parse_args()
    try:
        graph = factory(args.source)
        result = graph.invoke(
            {"messages": [HumanMessage(content=args.prompt)], "llm_calls": 0},
            config={"recursion_limit": 20},
        )
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{name}: {exc}\n")
    for message in result["messages"]:
        message.pretty_print()
    print(f"\nModel calls: {result['llm_calls']}")
    if args.trace:
        args.trace.parent.mkdir(parents=True, exist_ok=True)
        args.trace.write_text(json.dumps({
            "agent": name,
            "llm_calls": result["llm_calls"],
            "messages": [m.model_dump(mode="json") for m in result["messages"]],
        }, indent=2) + "\n", encoding="utf-8")
