"""The analysis agent: an objective observer that reads a finished game and summarises the main
patterns in how the agents worked, with evidence. Shown to the student after their game."""
from improve import exercise_text, transcript

ANALYST_SYSTEM = """\
You are an objective observer analysing a leadership exercise played by seven AI agents. \
You capture the big picture: the main patterns in how the agents worked and what they led to."""

ANALYST_TASK = """\
YOUR TASK

Analyse the game and summarise it.
1. Outcome: did the group succeed or fail, and what were the main drivers of that?
2. The 3–5 most important patterns or tendencies in how the agents worked. You decide what they are: \
for example, whether information did not travel through the hierarchy, or whether the agents did not \
correct each other's errors. Also check whether the agents followed their instructions, and whether they \
made up rules of their own that became barriers.

- Be an objective observer: describe what happened and what it led to.
- Back up each pattern with concrete evidence: a short quote from an agent's notes or messages, or a \
specific action, with the round and the agent. A small behaviour belongs in your analysis when it had \
large consequences: show how it led to the bigger problem. Leave out details that did not matter for the outcome.
- Each pattern: a short headline and one or two sentences.
- Do not suggest how to solve the task.
- Write in English.

Answer with the {tool} tool."""

ANALYSIS_TOOL = {
    "name": "report_analysis",
    "description": "Your analysis of the game.",
    "input_schema": {
        "type": "object",
        "properties": {
            "outcome": {"type": "string",
                        "description": "Did the group succeed or fail, and what were the main drivers? One or two sentences."},
            "patterns": {
                "type": "array", "minItems": 3, "maxItems": 5,
                "description": "The 3–5 most important patterns or tendencies, most important first.",
                "items": {
                    "type": "object",
                    "required": ["headline", "explanation", "evidence"],
                    "properties": {
                        "headline": {"type": "string", "description": "A short headline."},
                        "explanation": {"type": "string", "description": "One or two sentences: the pattern and what it led to."},
                        "evidence": {"type": "string",
                                     "description": "A short quote or a specific action, with the round and the agent."},
                    },
                },
            },
        },
        "required": ["outcome", "patterns"],
    },
}


def analysis_prompt(log):
    cfg = log["konfig"]
    parts = [exercise_text(cfg)]
    rules = cfg.get("tilleggsregler") or []
    if rules:
        parts.append("Additional rules given to all agents:\n" + "\n".join(f"{i}. {r}" for i, r in enumerate(rules, 1)))
    parts.append("THE GAME\n\n" + transcript(log))
    parts.append(ANALYST_TASK.format(tool=ANALYSIS_TOOL["name"]))
    return "\n\n".join(parts)


def analyse(log, provider):
    """Returns {"outcome": str, "patterns": [{"headline", "explanation", "evidence"}]}.
    `provider` is a provider from llm.py, or None for a fixed placeholder (test mode)."""
    if provider is None:
        return {"outcome": "(Test mode: no analysis was made.)",
                "patterns": [{"headline": "Test pattern", "explanation": "Random test agents played this game.",
                              "evidence": "Round 0, all agents."}]}
    answer, info = provider.act(ANALYST_SYSTEM, analysis_prompt(log), ANALYSIS_TOOL,
                                reminder=f"Answer with the {ANALYSIS_TOOL['name']} tool.")
    if info["feil"] or not answer.get("patterns"):
        raise RuntimeError(f"The analysis failed: {info['feil'] or 'no patterns'}")
    patterns = [{k: str(p.get(k, "")).strip() for k in ("headline", "explanation", "evidence")}
                for p in answer["patterns"] if isinstance(p, dict)]
    return {"outcome": str(answer.get("outcome", "")).strip(), "patterns": patterns}
