"""Offline checks for graph control flow, tool execution, and error handling."""

import unittest

from langchain.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.errors import GraphRecursionError

from src.agent import build_agent


class ScriptedModel:
    def __init__(self, responses):
        self.responses = iter(responses)

    def bind_tools(self, tools):
        return self

    def invoke(self, messages):
        return next(self.responses)


def tool_call(name, args, call_id="call-1"):
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": call_id}])


class AgentTests(unittest.TestCase):
    def run_graph(self, responses):
        return build_agent(ScriptedModel(responses)).invoke(
            {"messages": [HumanMessage(content="Calculate.")], "llm_calls": 0}
        )

    def test_tool_loop_preserves_messages_and_counts_calls(self):
        result = self.run_graph([
            tool_call("add", {"a": 3, "b": 4}),
            tool_call("multiply", {"a": 7, "b": 2}, "call-2"),
            tool_call("divide", {"a": 14, "b": 4}, "call-3"),
            AIMessage(content="3.5"),
        ])
        self.assertEqual(result["llm_calls"], 4)
        observations = [m for m in result["messages"] if isinstance(m, ToolMessage)]
        self.assertEqual([m.content for m in observations], ["7", "14", "3.5"])
        self.assertEqual([m.tool_call_id for m in observations], ["call-1", "call-2", "call-3"])
        self.assertEqual(len(result["messages"]), 8)

    def test_no_tool_call_ends_immediately(self):
        result = self.run_graph([AIMessage(content="Hello.")])
        self.assertEqual(result["llm_calls"], 1)
        self.assertEqual(len(result["messages"]), 2)

    def test_tool_errors_return_to_model(self):
        for name, args in [("divide", {"a": 1, "b": 0}),
                           ("unknown", {}), ("add", {"a": "bad", "b": 2})]:
            with self.subTest(name=name):
                result = self.run_graph([tool_call(name, args), AIMessage(content="Cannot calculate.")])
                self.assertEqual(result["messages"][2].status, "error")
                self.assertEqual(result["llm_calls"], 2)

    def test_recursion_limit_stops_repeated_tool_calls(self):
        graph = build_agent(ScriptedModel(
            [tool_call("add", {"a": 1, "b": 1}) for _ in range(10)]
        ))
        with self.assertRaises(GraphRecursionError):
            graph.invoke({"messages": [HumanMessage(content="Calculate.")], "llm_calls": 0},
                         config={"recursion_limit": 4})


if __name__ == "__main__":
    unittest.main()
