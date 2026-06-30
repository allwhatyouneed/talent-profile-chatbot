"""Gemini implementation of the agent loop.
Yields the same event dicts as the Anthropic agent (text / tool_use / tool_result /
done / error), so the API and UI are provider-agnostic. The only things that differ
from the Claude path are the SDK calls and the tool/function wire format — the tool
*execution* (app.tools.execute_tool), RAG, and calendar code are shared, unchanged.
"""
from __future__ import annotations

from collections.abc import Iterator
from functools import lru_cache

from google import genai
from google.genai import types
from .config import Settings, get_settings
from .prompts import build_system_prompt
from .retriever import context_for_history
from .tools import execute_tool, tool_specs

MAX_TOOL_ROUNDS = 6

_TYPE_MAP = {
    "string": types.Type.STRING,
    "integer": types.Type.INTEGER,
    "number": types.Type.NUMBER,
    "boolean": types.Type.BOOLEAN,
    "object": types.Type.OBJECT,
    "array": types.Type.ARRAY,
}


@lru_cache
def _client(api_key: str) -> genai.Client:
    return genai.Client(api_key=api_key)


def _json_schema_to_gemini(node: dict) -> types.Schema:
    """Convert an Anthropic/JSON-Schema dict into a Gemini types.Schema."""
    jtype = node.get("type", "string")
    kwargs: dict = {"type": _TYPE_MAP.get(jtype, types.Type.STRING)}
    if "description" in node:
        kwargs["description"] = node["description"]
    if "enum" in node:
        kwargs["enum"] = [str(e) for e in node["enum"]]
    if jtype == "object":
        props = node.get("properties", {})
        kwargs["properties"] = {k: _json_schema_to_gemini(v) for k, v in props.items()}
        required = node.get("required") or []
        if required:
            kwargs["required"] = required
    if jtype == "array" and "items" in node:
        kwargs["items"] = _json_schema_to_gemini(node["items"])
    return types.Schema(**kwargs)


def _gemini_tools(s: Settings) -> list[types.Tool]:
    declarations = [
        types.FunctionDeclaration(
            name=spec["name"],
            description=spec["description"],
            parameters=_json_schema_to_gemini(spec["input_schema"]),
        )
        for spec in tool_specs(s)
    ]
    return [types.Tool(function_declarations=declarations)]


def _history_to_contents(history: list[dict]) -> list[types.Content]:
    contents: list[types.Content] = []
    for msg in history:
        role = "model" if msg["role"] == "assistant" else "user"
        contents.append(types.Content(role=role, parts=[types.Part(text=msg["content"])]))
    return contents


def run_agent_gemini(history: list[dict], s: Settings | None = None) -> Iterator[dict]:
    s = s or get_settings()
    if not s.gemini_api_key:
        yield {"type": "error", "message": "GEMINI_API_KEY is not set."}
        return

    client = _client(s.gemini_api_key)
    config = types.GenerateContentConfig(
        system_instruction=build_system_prompt(s, context_for_history(history, s)),
        tools=_gemini_tools(s),
        # Disable auto-execution — we run tools ourselves to emit progress events.
        automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        max_output_tokens=s.max_tokens,
    )
    contents = _history_to_contents(history)

    try:
        for _ in range(MAX_TOOL_ROUNDS):
            text_buf = ""
            function_calls = []

            stream = client.models.generate_content_stream(
                model=s.gemini_model, contents=contents, config=config
            )
            for chunk in stream:
                for cand in chunk.candidates or []:
                    if not cand.content:
                        continue
                    for part in cand.content.parts or []:
                        if getattr(part, "text", None):
                            text_buf += part.text
                            yield {"type": "text", "text": part.text}
                        if getattr(part, "function_call", None):
                            function_calls.append(part.function_call)

            # Rebuild the model turn so the conversation stays coherent.
            model_parts: list[types.Part] = []
            if text_buf:
                model_parts.append(types.Part(text=text_buf))
            for fc in function_calls:
                model_parts.append(types.Part(function_call=fc))
            if model_parts:
                contents.append(types.Content(role="model", parts=model_parts))

            if not function_calls:
                yield {"type": "done"}
                return

            response_parts: list[types.Part] = []
            for fc in function_calls:
                args = dict(fc.args or {})
                yield {"type": "tool_use", "name": fc.name, "input": args}
                result = execute_tool(fc.name, args, s)
                yield {"type": "tool_result", "name": fc.name, "summary": result[:300]}
                response_parts.append(
                    types.Part(
                        function_response=types.FunctionResponse(
                            name=fc.name, response={"result": result}
                        )
                    )
                )
            contents.append(types.Content(role="user", parts=response_parts))

        yield {
            "type": "text",
            "text": "\n\n_(I wasn't able to finish that — could you rephrase?)_",
        }
        yield {"type": "done"}
    except Exception as exc:  # pragma: no cover - network/SDK errors
        yield {"type": "error", "message": f"Gemini error: {exc}"}
