"""The OpenAI provider, with a stand-in for the OpenAI client (no API key, no cost):  python -m pytest"""
import json
from types import SimpleNamespace as NS

import llm

TOOL = {"name": "report_analysis", "description": "Your analysis.",
        "input_schema": {"type": "object", "properties": {"outcome": {"type": "string"}}}}


class FakeResponses:
    """Stands in for client.responses: returns the prepared outputs one call at a time."""
    def __init__(self, outputs):
        self.outputs, self.calls = list(outputs), []

    def create(self, **kw):
        self.calls.append(kw)
        output = self.outputs.pop(0)
        text = "".join(getattr(item, "text", "") for item in output)
        return NS(usage=NS(input_tokens=100, output_tokens=20), status="completed", incomplete_details=None,
                  output=output, output_text=text)


def provider(*outputs):
    p = llm.OpenAIProvider.__new__(llm.OpenAIProvider)
    p.model, p.max_tokens, p.temperature, p.force_tool, p.debrief_max_tokens = "gpt-test", 1000, None, True, 500
    p.client = NS(responses=FakeResponses(outputs))
    return p


def tool_call(arguments):
    return [NS(type="reasoning"), NS(type="function_call", name="report_analysis", arguments=json.dumps(arguments))]


def test_models_are_matched_to_openai():
    assert llm.guess_provider("gpt-6.2-sol") == "openai"
    assert llm.guess_provider("o4-mini") == "openai"
    assert llm.guess_provider("claude-sonnet-5-5") == "anthropic"


def test_act_returns_the_tool_arguments_and_forces_the_tool():
    p = provider(tool_call({"outcome": "Solved."}))
    action, info = p.act("system", "prompt", TOOL)
    assert action == {"outcome": "Solved."} and info["feil"] is None
    assert info["inn"] == 100 and info["ut"] == 20 and info["kall"] == 1
    call = p.client.responses.calls[0]
    assert call["tool_choice"] == {"type": "function", "name": "report_analysis"}
    assert call["tools"][0]["strict"] is False
    assert call["instructions"] == "system" and call["input"] == "prompt"


def test_act_tries_once_more_when_the_tool_is_not_used():
    p = provider([NS(type="message", text="Let me think.")], tool_call({"outcome": "Failed."}))
    action, info = p.act("system", "prompt", TOOL, reminder="Use the tool.")
    assert action == {"outcome": "Failed."} and info["kall"] == 2
    assert p.client.responses.calls[1]["input"].endswith("Use the tool.")
