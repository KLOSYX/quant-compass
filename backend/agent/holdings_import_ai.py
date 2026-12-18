"""Optional cloud AI helper for unstructured text extraction and anonymized CSV disambiguation."""

from __future__ import annotations

import asyncio
import json
import math
import os
import re
import ssl
from typing import Any, Sequence

import certifi
import httpx
from google import genai
from google.genai import types as genai_types

from agent.config import AgentConfig
from core.classification import ASSET_CATEGORIES

AI_IMPORT_TIMEOUT = 30.0
_JSON_FENCE = re.compile(r"```(?:json)?\s*([\s\S]*?)```", re.IGNORECASE)
_VALID_BUCKETS = frozenset({"fund", "risk_free", "cash", "exclude"})


def _reject_non_finite(_token: str):
    raise ValueError("Non-finite JSON constant is not allowed.")


def _parse_json_payload(raw_text: str) -> Any:
    text = str(raw_text or "").strip()
    match = _JSON_FENCE.search(text)
    if match:
        text = match.group(1).strip()
    return json.loads(text, parse_constant=_reject_non_finite)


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


async def _ask_json(
    provider: str, config: AgentConfig, system_prompt: str, user_prompt: str
) -> Any:
    if provider == "gemini":
        http_options, httpx_async_client = gemini_http_options(
            config, timeout_ms=int(AI_IMPORT_TIMEOUT * 1000)
        )
        client = genai.Client(
            vertexai=False, api_key=config.api_key, http_options=http_options
        )
        try:
            response = await asyncio.wait_for(
                client.aio.models.generate_content(
                    model=config.model,
                    contents=user_prompt,
                    config=genai_types.GenerateContentConfig(
                        system_instruction=system_prompt,
                        temperature=0.0,
                        response_mime_type="application/json",
                    ),
                ),
                timeout=AI_IMPORT_TIMEOUT,
            )
            return _parse_json_payload(response.text or "")
        finally:
            try:
                await client.aio.aclose()
            finally:
                try:
                    await httpx_async_client.aclose()
                finally:
                    client.close()

    client = config.client()
    try:
        response = await asyncio.wait_for(
            client.chat.completions.create(
                model=config.model,
                temperature=0.0,
                response_format={"type": "json_object"},
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            ),
            timeout=AI_IMPORT_TIMEOUT,
        )
        content = response.choices[0].message.content or ""
        return _parse_json_payload(content)
    finally:
        await client.close()


async def extract_rows_from_text(
    raw_text: str, provider: str = "gemini", *, caller=None
) -> tuple[list[dict[str, Any]], str]:
    """Extract structured holding rows from pasted free-form text via configured AI."""
    config = AgentConfig.from_environment(provider)
    if caller is None and not config.configured:
        return [], "unconfigured"
    system_prompt = (
        "You extract household fund/cash holdings from user-pasted text into strict JSON. "
        "NEVER invent 6-digit fund codes that are not explicitly written in the text. "
        'Return {"rows":[{"raw_name":string,"category":string,"channel":string,'
        '"role":string,"amount":number}]} with non-negative finite amounts.'
    )
    user_prompt = (
        "Extract every asset holding or cash balance from the following text:\n"
        f"{raw_text[:12000]}"
    )
    try:
        payload = await (
            caller(system_prompt, user_prompt)
            if caller is not None
            else _ask_json(provider, config, system_prompt, user_prompt)
        )
        raw_rows = payload.get("rows") if isinstance(payload, dict) else None
        if not isinstance(raw_rows, list):
            return [], "failed_fallback"
        rows = []
        for idx, item in enumerate(raw_rows[:200], start=1):
            if not isinstance(item, dict):
                continue
            name = str(item.get("raw_name") or item.get("name") or "").strip()
            amount = item.get("amount")
            if (
                not name
                or isinstance(amount, bool)
                or not isinstance(amount, (int, float))
                or not math.isfinite(amount)
                or amount < 0
                or amount > 1e12
            ):
                continue
            rows.append(
                {
                    "row_id": f"ai{idx}",
                    "raw_name": name[:120],
                    "category": str(item.get("category") or "")[:40],
                    "channel": str(item.get("channel") or "")[:40],
                    "role": str(item.get("role") or "")[:40],
                    "amount": round(float(amount), 2),
                    "updated_at": "",
                }
            )
        return rows, "applied"
    except Exception:
        return [], "failed_fallback"


async def disambiguate_ambiguous_groups(
    groups: Sequence[dict[str, Any]],
    provider: str = "gemini",
    *,
    caller=None,
) -> tuple[dict[str, dict[str, Any]], str]:
    """Recommend candidate matches for ambiguous rows WITHOUT sending monetary amounts."""
    ambiguous = [item for item in groups if item.get("status") == "needs_review"]
    if not ambiguous:
        return {}, "not_needed"
    config = AgentConfig.from_environment(provider)
    if caller is None and not config.configured:
        return {}, "unconfigured"

    # Strictly strip amounts and source balances so monetary ledger stays local.
    anonymized = [
        {
            "group_id": item["group_id"],
            "raw_name": item["raw_name"],
            "category_label": item.get("category_label") or "",
            "channels": sorted(
                {
                    r.get("channel")
                    for r in item.get("source_rows", [])
                    if r.get("channel")
                }
            ),
            "warning": item.get("warning"),
            "candidates": [
                {
                    "code": c["code"],
                    "name": c["name"],
                    "in_workbench": c["in_workbench"],
                }
                for c in item.get("candidates", [])[:5]
            ],
        }
        for item in ambiguous[:30]
    ]
    system_prompt = (
        "You disambiguate household fund names using ONLY the supplied verified candidate list. "
        "NEVER invent a fund code outside `candidates`. If share class (A vs C) is uncertain, "
        "set suggested_code to null and explain why in `reason`. "
        'Return {"suggestions":[{"group_id":string,"suggested_code":string|null,'
        '"suggested_bucket":"fund"|"risk_free"|"cash"|"exclude",'
        '"suggested_category":"equity"|"bond"|"commodity"|"gold"|"money_market"|"cash_equivalent"|"other",'
        '"confidence":"high"|"medium"|"low","reason":string}]}.'
    )
    user_prompt = json.dumps({"ambiguous_items": anonymized}, ensure_ascii=False)
    allowed_by_group = {
        item["group_id"]: {c["code"] for c in item.get("candidates", [])}
        for item in ambiguous
    }
    try:
        payload = await (
            caller(system_prompt, user_prompt)
            if caller is not None
            else _ask_json(provider, config, system_prompt, user_prompt)
        )
        raw_items = payload.get("suggestions") if isinstance(payload, dict) else None
        if not isinstance(raw_items, list):
            return {}, "failed_fallback"
        verified: dict[str, dict[str, Any]] = {}
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            gid = str(item.get("group_id") or "")
            if gid not in allowed_by_group:
                continue
            code = item.get("suggested_code")
            if code is not None and str(code) not in allowed_by_group[gid]:
                # Reject any hallucinated code not in the verified candidate whitelist.
                code = None
            bucket = str(item.get("suggested_bucket") or "fund")
            if bucket not in _VALID_BUCKETS:
                bucket = "fund"
            category = str(item.get("suggested_category") or "other")
            if category not in ASSET_CATEGORIES:
                category = "other"
            confidence = str(item.get("confidence") or "low")
            if confidence not in {"high", "medium", "low"}:
                confidence = "low"
            verified[gid] = {
                "suggested_code": str(code) if code else None,
                "suggested_bucket": bucket,
                "suggested_category": category,
                "confidence": confidence,
                "reason": str(item.get("reason") or "")[:240],
            }
        return verified, "applied"
    except Exception:
        return {}, "failed_fallback"
