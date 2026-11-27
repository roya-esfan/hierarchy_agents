"""The OpenAI provider, with a stand-in for the OpenAI client (no API key, no cost):  python -m pytest"""
import json
from types import SimpleNamespace as NS

import llm

TOOL = {"name": "report_analysis", "description": "Your analysis.",
        "input_schema": {"type": "object", "properties": {"outcome": {"type": "string"}}}}


class FakeCompletions:
    def __init__(self, messages):
        self.messages, self.calls = list(messages), []

    def create(self, **kw):
        self.calls.append(kw)
        return NS(usage=NS(prompt_tokens=100, completion_tokens=20),
                  choices=[NS(finish_reason="tool_calls", message=self.messages.pop(0))])


def provider(*messages):
    p = llm.OpenAIProvider.__new__(llm.OpenAIProvider)
    p.model, p.max_tokens, p.temperature, p.force_tool, p.debrief_max_tokens = "gpt-test", 1000, None, True, 500
    p.client = NS(chat=NS(completions=FakeCompletions(messages)))
    return p


def tool_call(arguments):
    return NS(content=None, tool_calls=[NS(function=NS(name="report_analysis", arguments=json.dumps(arguments)))])


def test_models_are_matched_to_openai():
    assert llm.guess_provider("gpt-6.2-sol") == "openai"
    assert llm.guess_provider("o4-mini") == "openai"
    assert llm.guess_provider("claude-sonnet-5-5") == "anthropic"


def test_act_returns_the_tool_arguments_and_forces_the_tool():
    p = provider(tool_call({"outcome": "Solved."}))
    action, info = p.act("system", "prompt", TOOL)
    assert action == {"outcome": "Solved."} and info["feil"] is None
    assert info["inn"] == 100 and info["ut"] == 20 and info["kall"] == 1
    call = p.client.chat.completions.calls[0]
    assert call["tool_choice"]["function"]["name"] == "report_analysis"
    assert call["messages"][0] == {"role": "system", "content": "system"}


def test_act_tries_once_more_when_the_tool_is_not_used():
    p = provider(NS(content="Let me think.", tool_calls=None), tool_call({"outcome": "Failed."}))
    action, info = p.act("system", "prompt", TOOL, reminder="Use the tool.")
    assert action == {"outcome": "Failed."} and info["kall"] == 2
    assert p.client.chat.completions.calls[1]["messages"][1]["content"].endswith("Use the tool.")
