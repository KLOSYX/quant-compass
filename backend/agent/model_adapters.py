"""Stateless model adapters for OpenAI-compatible Chat Completions and Gemini GenerateContent."""

from __future__ import annotations

import json
import os
import ssl
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any, Callable, Sequence
from uuid import uuid4

import certifi
import httpx
from google import genai
from google.genai import types as genai_types
from openai import (
    APIConnectionError,
    APITimeoutError,
    AuthenticationError,
    PermissionDeniedError,
    RateLimitError,
)

from agent.config import AgentConfig
from agent.tools import LocalTool
from agent.turn import BridgeError

GEMINI_HOST = "https://generativelanguage.googleapis.com"


@dataclass(frozen=True)
class ToolAction:
    call_id: str
    name: str
    arguments: Any
    turn_id: str = "local"
    upstream_id: str | None = None


@dataclass
class StepOutcome:
    text: str = ""
    tool_calls: list[ToolAction] = field(default_factory=list)
    assistant_record: dict[str, Any] = field(default_factory=dict)


def upstream_error(error: Exception) -> BridgeError:
    if isinstance(error, BridgeError):
        return error
    if (
        isinstance(error, (APITimeoutError, TimeoutError, httpx.TimeoutException))
        or "Timeout" in type(error).__name__
    ):
        return BridgeError(
            "UPSTREAM_TIMEOUT", "The model request timed out.", retryable=True
        )
    raw_status = getattr(error, "status_code", None)
    if raw_status is None:
        raw_status = getattr(error, "code", None)
    status = (
        raw_status
        if isinstance(raw_status, int) and not isinstance(raw_status, bool)
        else None
    )
    if isinstance(error, (AuthenticationError, PermissionDeniedError)) or status in {
        401,
        403,
    }:
        return BridgeError(
            "UPSTREAM_AUTH", "The API provider did not authorize the request."
        )
    if isinstance(error, RateLimitError) or status == 429:
        return BridgeError(
            "UPSTREAM_LIMIT", "The API provider rate limit was reached.", retryable=True
        )
    if isinstance(error, (APIConnectionError, httpx.HTTPError)):
        return BridgeError(
            "UPSTREAM_ERROR",
            "Could not reach the model API endpoint. Check network, Base URL, or system proxy settings.",
            retryable=True,
        )
    if status == 404:
        return BridgeError(
            "UPSTREAM_ERROR",
            "The configured model or endpoint was not found (HTTP 404). Check the model ID and Base URL.",
            retryable=False,
        )
    if status == 400:
        return BridgeError(
            "UPSTREAM_ERROR",
            "The model provider rejected the request (HTTP 400). Check the model ID or request configuration.",
            retryable=False,
        )
    if status in {500, 502, 503, 504}:
        return BridgeError(
            "UPSTREAM_ERROR",
            f"The model provider returned a temporary server error (HTTP {status}). Please retry.",
            retryable=True,
        )
    if status is not None and 400 <= status < 600:
        return BridgeError(
            "UPSTREAM_ERROR",
            f"The model provider returned HTTP {status}.",
            retryable=status >= 500,
        )
    return BridgeError(
        "UPSTREAM_ERROR",
        "The local assistant runtime encountered an unexpected error while processing the model response.",
        retryable=False,
    )


def _default_ssl_context() -> ssl.SSLContext:
    return ssl.create_default_context(
        cafile=os.environ.get("SSL_CERT_FILE", certifi.where()),
        capath=os.environ.get("SSL_CERT_DIR"),
    )


def gemini_http_options(
    config: AgentConfig, *, timeout_ms: int = 90000, transport=None
) -> tuple[dict[str, Any], httpx.AsyncClient]:
    """Build Gemini SDK `http_options` pinned to httpx for async calls.

    google-genai 2.8.0 selects aiohttp when `httpx_async_client` is omitted,
    which crashes `generate_content_stream` on aiohttp 3.12.x (`max_line_length`)
    and hardcodes `trust_env=True` regardless of `config.use_system_proxy`.
    """
    ssl_ctx = _default_ssl_context()
    async_kwargs: dict[str, Any] = {
        "trust_env": bool(config.use_system_proxy),
        "verify": ssl_ctx,
        "timeout": timeout_ms / 1000.0,
    }
    if transport is not None:
        async_kwargs["transport"] = transport
    httpx_async_client = httpx.AsyncClient(**async_kwargs)
    http_options: dict[str, Any] = {
        "timeout": timeout_ms,
        "client_args": {
            "trust_env": bool(config.use_system_proxy),
            "verify": ssl_ctx,
        },
        "httpx_async_client": httpx_async_client,
    }
    if config.base_url:
        http_options["base_url"] = config.base_url.rstrip("/")
    return http_options, httpx_async_client


def _openai_tool_schema(tool: LocalTool) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": tool.name,
            "description": tool.description,
            "parameters": tool.parameters,
        },
    }


def _gemini_tool_declaration(tool: LocalTool) -> genai_types.FunctionDeclaration:
    parameters = deepcopy(tool.parameters)
    if tool.name == "simulate_what_if":
        overrides = parameters["properties"]["overrides"]
        budget_conflict = overrides.get("not")
        if isinstance(budget_conflict, dict) and "required" in budget_conflict:
            budget_conflict.update(
                type="object",
                properties={
                    key: overrides["properties"][key]
                    for key in budget_conflict["required"]
                },
            )
        limits = overrides["properties"]["investment_limits"]
        item = limits["items"]
        if "anyOf" in item:
            alternatives = item.pop("anyOf")
            limits["items"] = {
                "anyOf": [
                    {**item, "required": [*item["required"], *alternative["required"]]}
                    for alternative in alternatives
                ]
            }
    return genai_types.FunctionDeclaration(
        name=tool.name,
        description=tool.description,
        parameters_json_schema=parameters,
    )


def _parse_json_arguments(raw: str) -> Any:
    text = (raw or "").strip()
    if not text:
        return {}
    try:
        return json.loads(text)
    except ValueError:
        return "__INVALID_JSON_ARGUMENTS__"


class OpenAIChatAdapter:
    """Stateless adapter over standard OpenAI-compatible /chat/completions streaming."""

    provider = "openai"

    def __init__(self, client, model: str):
        self._client = client
        self._model = model

    @classmethod
    def from_config(cls, config: AgentConfig) -> "OpenAIChatAdapter":
        return cls(config.client(), config.model)

    async def close(self) -> None:
        await self._client.close()

    @staticmethod
    def _to_messages(
        instructions: str, history: Sequence[dict[str, Any]]
    ) -> list[dict]:
        messages: list[dict[str, Any]] = [{"role": "system", "content": instructions}]
        for item in history:
            role = item["role"]
            if role == "user":
                messages.append({"role": "user", "content": item["content"]})
            elif role == "assistant":
                msg: dict[str, Any] = {"role": "assistant"}
                if item.get("content"):
                    msg["content"] = item["content"]
                else:
                    msg["content"] = None
                if item.get("tool_calls"):
                    msg["tool_calls"] = [
                        {
                            "id": call["call_id"],
                            "type": "function",
                            "function": {
                                "name": call["name"],
                                "arguments": call["raw_arguments"],
                            },
                        }
                        for call in item["tool_calls"]
                    ]
                messages.append(msg)
            elif role == "tool":
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": item["call_id"],
                        "content": item["content"],
                    }
                )
        return messages

    async def stream_step(
        self,
        history: Sequence[dict[str, Any]],
        *,
        instructions: str,
        tools: Sequence[LocalTool],
        on_text: Callable[[str], None],
    ) -> StepOutcome:
        messages = self._to_messages(instructions, history)
        tool_defs = [_openai_tool_schema(tool) for tool in tools]
        stream = await self._client.chat.completions.create(
            model=self._model,
            messages=messages,
            tools=tool_defs or None,
            stream=True,
        )
        text_parts: list[str] = []
        raw_calls: dict[int, dict[str, str]] = {}
        try:
            async for chunk in stream:
                choices = getattr(chunk, "choices", None) or []
                if not choices:
                    continue
                delta = getattr(choices[0], "delta", None)
                if delta is None:
                    continue
                content = getattr(delta, "content", None)
                if content:
                    text_parts.append(content)
                    on_text(content)
                for tc in getattr(delta, "tool_calls", None) or []:
                    idx = getattr(tc, "index", None)
                    if idx is None:
                        idx = len(raw_calls)
                    entry = raw_calls.setdefault(
                        int(idx), {"id": "", "name": "", "arguments": ""}
                    )
                    if getattr(tc, "id", None):
                        entry["id"] = str(tc.id)
                    fn = getattr(tc, "function", None)
                    if fn is not None:
                        if getattr(fn, "name", None):
                            entry["name"] += str(fn.name)
                        if getattr(fn, "arguments", None):
                            entry["arguments"] += str(fn.arguments)
        finally:
            closer = getattr(stream, "close", None) or getattr(stream, "aclose", None)
            if callable(closer):
                maybe = closer()
                if hasattr(maybe, "__await__"):
                    await maybe

        full_text = "".join(text_parts)
        actions: list[ToolAction] = []
        call_records: list[dict[str, Any]] = []
        for idx in sorted(raw_calls):
            entry = raw_calls[idx]
            call_id = entry["id"] or f"call_{uuid4().hex[:12]}"
            raw_args = entry["arguments"] or "{}"
            parsed_args = _parse_json_arguments(raw_args)
            actions.append(
                ToolAction(call_id=call_id, name=entry["name"], arguments=parsed_args)
            )
            call_records.append(
                {
                    "call_id": call_id,
                    "name": entry["name"],
                    "arguments": parsed_args,
                    "raw_arguments": raw_args,
                }
            )
        return StepOutcome(
            text=full_text,
            tool_calls=actions,
            assistant_record={
                "role": "assistant",
                "content": full_text,
                "tool_calls": call_records,
            },
        )


class GeminiGenerateAdapter:
    """Stateless adapter over standard Google Gemini generate_content_stream API."""

    provider = "gemini"

    def __init__(
        self, client, model: str, *, httpx_async_client: httpx.AsyncClient | None = None
    ):
        self._client = client
        self._model = model
        self._httpx_async_client = httpx_async_client

    @classmethod
    def from_config(
        cls, config: AgentConfig, *, transport=None
    ) -> "GeminiGenerateAdapter":
        http_options, httpx_async_client = gemini_http_options(
            config, timeout_ms=90000, transport=transport
        )
        client = genai.Client(
            vertexai=False, api_key=config.api_key, http_options=http_options
        )
        return cls(client, config.model, httpx_async_client=httpx_async_client)

    async def close(self) -> None:
        try:
            await self._client.aio.aclose()
        finally:
            try:
                if self._httpx_async_client is not None:
                    await self._httpx_async_client.aclose()
            finally:
                self._client.close()

    @staticmethod
    def _to_contents(history: Sequence[dict[str, Any]]) -> list[genai_types.Content]:
        contents: list[genai_types.Content] = []
        idx = 0
        while idx < len(history):
            item = history[idx]
            role = item["role"]
            if role == "user":
                contents.append(
                    genai_types.Content(
                        role="user",
                        parts=[genai_types.Part(text=item["content"])],
                    )
                )
                idx += 1
            elif role == "assistant":
                raw_parts = item.get("gemini_parts")
                if raw_parts:
                    contents.append(
                        genai_types.Content(role="model", parts=list(raw_parts))
                    )
                else:
                    parts: list[genai_types.Part] = []
                    if item.get("content"):
                        parts.append(genai_types.Part(text=item["content"]))
                    for call in item.get("tool_calls") or []:
                        parts.append(
                            genai_types.Part(
                                function_call=genai_types.FunctionCall(
                                    id=call["call_id"],
                                    name=call["name"],
                                    args=(
                                        call["arguments"]
                                        if isinstance(call["arguments"], dict)
                                        else {}
                                    ),
                                ),
                                thought_signature=call.get("thought_signature"),
                            )
                        )
                    if parts:
                        contents.append(genai_types.Content(role="model", parts=parts))
                idx += 1
            elif role == "tool":
                # Batch contiguous tool responses into a single user turn per Gemini spec.
                resp_parts: list[genai_types.Part] = []
                while idx < len(history) and history[idx]["role"] == "tool":
                    t_item = history[idx]
                    try:
                        parsed = json.loads(t_item["content"])
                        response_obj = (
                            parsed if isinstance(parsed, dict) else {"result": parsed}
                        )
                    except ValueError:
                        response_obj = {"result": t_item["content"]}
                    fn_resp_kwargs: dict[str, Any] = {
                        "name": t_item["name"],
                        "response": response_obj,
                    }
                    if t_item.get("upstream_id"):
                        fn_resp_kwargs["id"] = t_item["upstream_id"]
                    resp_parts.append(
                        genai_types.Part(
                            function_response=genai_types.FunctionResponse(
                                **fn_resp_kwargs
                            )
                        )
                    )
                    idx += 1
                contents.append(genai_types.Content(role="user", parts=resp_parts))
            else:
                idx += 1
        return contents

    async def stream_step(
        self,
        history: Sequence[dict[str, Any]],
        *,
        instructions: str,
        tools: Sequence[LocalTool],
        on_text: Callable[[str], None],
    ) -> StepOutcome:
        contents = self._to_contents(history)
        declarations = [_gemini_tool_declaration(tool) for tool in tools]
        config = genai_types.GenerateContentConfig(
            system_instruction=instructions,
            tools=[genai_types.Tool(function_declarations=declarations)]
            if declarations
            else None,
            automatic_function_calling=genai_types.AutomaticFunctionCallingConfig(
                disable=True
            ),
        )
        stream = await self._client.aio.models.generate_content_stream(
            model=self._model,
            contents=contents,
            config=config,
        )
        text_parts: list[str] = []
        actions: list[ToolAction] = []
        call_records: list[dict[str, Any]] = []
        preserved_parts: list[genai_types.Part] = []

        try:
            async for chunk in stream:
                candidates = getattr(chunk, "candidates", None) or []
                if not candidates:
                    continue
                content = getattr(candidates[0], "content", None)
                parts = getattr(content, "parts", None) or []
                for part in parts:
                    is_thought = bool(getattr(part, "thought", False))
                    part_text = getattr(part, "text", None)
                    fn_call = getattr(part, "function_call", None)
                    if part_text and not is_thought:
                        text_parts.append(part_text)
                        on_text(part_text)
                        preserved_parts.append(part)
                    elif fn_call is not None:
                        raw_id = getattr(fn_call, "id", None)
                        upstream_id = str(raw_id) if raw_id else None
                        call_id = upstream_id or f"call_{uuid4().hex[:12]}"
                        args = dict(getattr(fn_call, "args", None) or {})
                        sig = getattr(part, "thought_signature", None)
                        actions.append(
                            ToolAction(
                                call_id=call_id,
                                name=str(fn_call.name),
                                arguments=args,
                                upstream_id=upstream_id,
                            )
                        )
                        call_records.append(
                            {
                                "call_id": call_id,
                                "upstream_id": upstream_id,
                                "name": str(fn_call.name),
                                "arguments": args,
                                "raw_arguments": json.dumps(args, ensure_ascii=False),
                                "thought_signature": sig,
                            }
                        )
                        preserved_parts.append(part)
                    elif is_thought and getattr(part, "thought_signature", None):
                        preserved_parts.append(part)
        finally:
            closer = getattr(stream, "aclose", None) or getattr(stream, "close", None)
            if callable(closer):
                maybe = closer()
                if hasattr(maybe, "__await__"):
                    await maybe

        full_text = "".join(text_parts)
        return StepOutcome(
            text=full_text,
            tool_calls=actions,
            assistant_record={
                "role": "assistant",
                "content": full_text,
                "tool_calls": call_records,
                "gemini_parts": preserved_parts,
            },
        )
