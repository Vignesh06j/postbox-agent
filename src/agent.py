"""LangGraph Graph API quickstart adapted to local Ollama Qwen3.5."""

import argparse
import json
import operator
import os
from pathlib import Path
from typing import Annotated, Literal, TypedDict

from dotenv import load_dotenv
from langchain.messages import AIMessage, AnyMessage, HumanMessage, SystemMessage, ToolMessage
from langchain.tools import tool
from langchain_ollama import ChatOllama
from langgraph.graph import END, START, StateGraph


# 1. Define tools and model. Only pure arithmetic tools are exposed.
@tool
def multiply(a: int, b: int) -> int:
    """Multiply two integers."""
    return a * b


@tool
def add(a: int, b: int) -> int:
    """Add two integers."""
    return a + b


@tool
def divide(a: int, b: int) -> float:
    """Divide integer a by nonzero integer b."""
    return a / b


tools = [add, multiply, divide]
tools_by_name = {item.name: item for item in tools}


def create_model() -> ChatOllama:
    """Connect to the existing server; never pull or start a model automatically."""
    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    return ChatOllama(
        model=os.getenv("OLLAMA_MODEL", "qwen3.5:latest"),
        base_url=os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434"),
        temperature=0,
        reasoning=False,
        num_predict=512,
        client_kwargs={"timeout": 120.0},
    )


# 2. Define state. New messages append; the call count is replaced each turn.
class MessagesState(TypedDict):
    messages: Annotated[list[AnyMessage], operator.add]
    llm_calls: int


# 4. Define tool node.
def execute_tools(state: MessagesState, registry: dict) -> dict:
    results = []
    last_message = state["messages"][-1]
    if not isinstance(last_message, AIMessage):
        raise TypeError("The tool node requires an AI message.")
    for call in last_message.tool_calls:
        try:
            selected_tool = registry[call["name"]]
            observation = selected_tool.invoke(call["args"])
            results.append(ToolMessage(content=str(observation), tool_call_id=call["id"]))
        except (KeyError, ValueError, TypeError, ZeroDivisionError) as exc:
            results.append(
                ToolMessage(
                    content=f"Tool error: {exc}",
                    tool_call_id=call["id"],
                    status="error",
                )
            )
    return {"messages": results}


def tool_node(state: MessagesState) -> dict:
    return execute_tools(state, tools_by_name)


# 5. Define end logic.
def should_continue(state: MessagesState) -> Literal["tool_node", "__end__"]:
    last_message = state["messages"][-1]
    if isinstance(last_message, AIMessage) and last_message.tool_calls:
        return "tool_node"
    return END


def build_agent(model=None, *, agent_tools=None, system_prompt=None):
    """Build a fresh graph; accept a model substitute for offline tests."""
    selected_tools = tools if agent_tools is None else agent_tools
    registry = {item.name: item for item in selected_tools}
    model_with_tools = (model if model is not None else create_model()).bind_tools(selected_tools)
    instruction = system_prompt or (
        "You are a helpful assistant tasked with performing arithmetic on a set "
        "of inputs. Use the supplied tools for calculations. If a tool reports "
        "an error, explain it; do not repeat the same failing call."
    )

    # 3. Define model node.
    def llm_call(state: MessagesState) -> dict:
        response = model_with_tools.invoke(
            [SystemMessage(content=instruction)]
            + state["messages"]
        )
        return {"messages": [response], "llm_calls": state.get("llm_calls", 0) + 1}

    # 6. Build and compile the agent.
    builder = StateGraph(MessagesState)
    builder.add_node("llm_call", llm_call)
    builder.add_node("tool_node", lambda state: execute_tools(state, registry))
    builder.add_edge(START, "llm_call")
    builder.add_conditional_edges("llm_call", should_continue, ["tool_node", END])
    builder.add_edge("tool_node", "llm_call")
    return builder.compile()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("prompt", nargs="?", default="Add 3 and 4.")
    parser.add_argument("--trace", type=Path, help="Save messages and model-call count as JSON.")
    args = parser.parse_args()

    # 7. Optional LangSmith tracing is configured through .env/environment variables.
    # 8. Run the agent and print the complete message exchange.
    agent = build_agent()
    result = agent.invoke(
        {"messages": [HumanMessage(content=args.prompt)], "llm_calls": 0},
        config={"recursion_limit": 12},
    )
    for message in result["messages"]:
        message.pretty_print()
    print(f"\nModel calls: {result['llm_calls']}")
    if args.trace:
        args.trace.parent.mkdir(parents=True, exist_ok=True)
        args.trace.write_text(
            json.dumps(
                {"llm_calls": result["llm_calls"],
                 "messages": [m.model_dump(mode="json") for m in result["messages"]]},
                indent=2,
            ) + "\n",
            encoding="utf-8",
        )


if __name__ == "__main__":
    main()
