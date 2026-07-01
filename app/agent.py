"""The agentic loop: streams LLm's reply, executes tool calls, repeats until done.

Yields a sequence of event dicts so the transport layer (FastAPI SSE, a CLI, tests)
can render progress however it likes:

    {"type": "text",      "text": "..."}     # incremental assistant text
    {"type": "tool_use",  "name": "...", "input": {...}}
    {"type": "tool_result","name": "...", "summary": "..."}
    {"type": "done"}
    {"type": "error",     "message": "..."}
"""
from __future__ import annotations

import logging
from collections.abc import Iterator
from functools import lru_cache

import anthropic

from . import ratelimit
from .config import Settings, get_settings
from .prompts import build_system_prompt
from .retriever import context_for_history
from .tools import execute_tool, tool_specs

MAX_TOOL_ROUNDS = 6
logger = logging.getLogger("talent_bot")
_GENERIC_ERROR = "Sorry, something went wrong on my end. Please try again in a moment."


@lru_cache
def _client(api_key: str) -> anthropic.Anthropic:
    return anthropic.Anthropic(api_key=api_key)


def run_agent(
    history: list[dict],
    s: Settings | None = None,
    client_id: str = "anon",
) -> Iterator[dict]:
    """Drive one assistant turn over `history` (list of {role, content}).

    Dispatches to the configured provider. `history` should already include the
    latest user message and is not mutated. `client_id` (IP or session id) scopes
    the abuse guardrails.
    """
    s = s or get_settings()

    # --- Guardrails (apply to both providers and both run modes) ---
    if len(history) > s.max_messages:
        yield {"type": "error", "message": "This conversation is too long — please start a new one."}
        return
    if sum(len(str(m.get("content", ""))) for m in history) > s.max_total_chars:
        yield {"type": "error", "message": "This conversation is too large — please start a new one."}
        return
    last_user = next(
        (m.get("content", "") for m in reversed(history) if m.get("role") == "user"), ""
    )
    if len(last_user) > s.max_input_chars:
        yield {
            "type": "error",
            "message": f"That message is too long (max {s.max_input_chars} characters). "
            "Please shorten it.",
        }
        return
    if not ratelimit.allow_chat(client_id, s):
        yield {
            "type": "error",
            "message": "You're sending messages a little fast — please wait a moment and try again.",
        }
        return

    if s.llm_provider == "gemini":
        from .agent_gemini import run_agent_gemini

        yield from run_agent_gemini(history, s, client_id)
        return
    yield from _run_anthropic(history, s, client_id)


def _run_anthropic(history: list[dict], s: Settings, client_id: str = "anon") -> Iterator[dict]:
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
                result = execute_tool(block.name, dict(block.input), s, client_id)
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
    except anthropic.APIError:
        logger.exception("Anthropic API error")
        yield {"type": "error", "message": _GENERIC_ERROR}
    except Exception:  # pragma: no cover - defensive
        logger.exception("Unexpected agent error")
        yield {"type": "error", "message": _GENERIC_ERROR}
