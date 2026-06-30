"""The agentic loop: streams Claude's reply, executes tool calls, repeats until done.

Yields a sequence of event dicts so the transport layer (FastAPI SSE, a CLI, tests)
can render progress however it likes:

    {"type": "text",      "text": "..."}     # incremental assistant text
    {"type": "tool_use",  "name": "...", "input": {...}}
    {"type": "tool_result","name": "...", "summary": "..."}
    {"type": "done"}
    {"type": "error",     "message": "..."}
"""
from __future__ import annotations

from collections.abc import Iterator
from functools import lru_cache

import anthropic

from .config import Settings, get_settings
from .prompts import build_system_prompt
from .retriever import context_for_history
from .tools import execute_tool, tool_specs

MAX_TOOL_ROUNDS = 6


@lru_cache
def _client(api_key: str) -> anthropic.Anthropic:
    return anthropic.Anthropic(api_key=api_key)


def run_agent(
    history: list[dict],
    s: Settings | None = None,
) -> Iterator[dict]:
    """Drive one assistant turn over `history` (list of {role, content}).

    Dispatches to the configured provider. `history` should already include the
    latest user message and is not mutated.
    """
    s = s or get_settings()
    if s.llm_provider == "gemini":
        from .agent_gemini import run_agent_gemini

        yield from run_agent_gemini(history, s)
        return
    yield from _run_anthropic(history, s)


def _run_anthropic(history: list[dict], s: Settings) -> Iterator[dict]:
    if not s.anthropic_api_key:
        yield {"type": "error", "message": "ANTHROPIC_API_KEY is not set."}
        return

    client = _client(s.anthropic_api_key)
    system = build_system_prompt(s, context_for_history(history, s))
    tools = tool_specs(s)
    messages = list(history)

    try:
        for _ in range(MAX_TOOL_ROUNDS):
            with client.messages.stream(
                model=s.model,
                max_tokens=s.max_tokens,
                system=system,
                tools=tools,
                messages=messages,
            ) as stream:
                for text in stream.text_stream:
                    yield {"type": "text", "text": text}
                final = stream.get_final_message()

            messages.append({"role": "assistant", "content": final.content})

            if final.stop_reason != "tool_use":
                yield {"type": "done"}
                return

            tool_results = []
            for block in final.content:
                if block.type != "tool_use":
                    continue
                yield {"type": "tool_use", "name": block.name, "input": block.input}
                result = execute_tool(block.name, dict(block.input), s)
                yield {
                    "type": "tool_result",
                    "name": block.name,
                    "summary": result[:300],
                }
                tool_results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": result,
                    }
                )
            messages.append({"role": "user", "content": tool_results})

        # Exhausted tool rounds without a final answer.
        yield {
            "type": "text",
            "text": "\n\n_(I wasn't able to finish that — could you rephrase?)_",
        }
        yield {"type": "done"}
    except anthropic.APIError as exc:
        yield {"type": "error", "message": f"LLM error: {exc}"}
    except Exception as exc:  # pragma: no cover - defensive
        yield {"type": "error", "message": f"Unexpected error: {exc}"}
