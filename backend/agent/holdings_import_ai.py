"""Optional cloud AI helper for unstructured text extraction and anonymized CSV disambiguation."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import json
import math
import os
from pathlib import Path
import re
import ssl
from typing import Any, Sequence

import certifi
import httpx
from google import genai
from google.genai import types as genai_types
from openai import AsyncOpenAI, DefaultAsyncHttpxClient

from core.domain import ASSET_CATEGORIES

AI_IMPORT_TIMEOUT = 30.0
_JSON_FENCE = re.compile(r"```(?:json)?\s*([\s\S]*?)```", re.IGNORECASE)
_VALID_BUCKETS = frozenset({"fund", "risk_free", "cash", "exclude"})
_DEFAULTS = {
    "gemini": (
        "gemini-2.5-flash",
        "GEMINI_API_KEY",
        "QUANT_COMPASS_GEMINI_MODEL",
        "QUANT_COMPASS_GEMINI_BASE_URL",
    ),
    "openai": (
        "gpt-5.4-mini",
        "OPENAI_API_KEY",
        "QUANT_COMPASS_AGENT_MODEL",
        "QUANT_COMPASS_OPENAI_BASE_URL",
    ),
}


@dataclass(frozen=True)
class AgentConfig:
    model: str | None
    api_key: str | None = field(repr=False)
    base_url: str | None = None
    use_system_proxy: bool = False
    provider: str = "gemini"

    @property
    def configured(self) -> bool:
        return bool(self.api_key and self.model)

    @classmethod
    def from_environment(cls, provider: str = "gemini") -> AgentConfig:
        default_model, key_env, model_env, url_env = _DEFAULTS.get(
            provider, _DEFAULTS["gemini"]
        )
        stored: dict[str, Any] = {}
        path = Path(
            os.environ.get("QUANT_COMPASS_AGENT_SETTINGS_PATH")
            or (Path(__file__).resolve().parents[1] / "data" / "agent_settings.json")
        )
        if path.is_file():
            try:
                stored = (
                    json.loads(path.read_text(encoding="utf-8")).get("providers") or {}
                ).get(provider) or {}
            except Exception:
                stored = {}
        api_key = os.environ.get(key_env) or stored.get("api_key") or None
        model = os.environ.get(model_env) or stored.get("model") or default_model
        base_url = (
            os.environ.get(url_env) or stored.get("base_url") or ""
        ).strip().rstrip("/") or None
        return cls(
            model=model,
            api_key=api_key,
            base_url=base_url,
            use_system_proxy=bool(stored.get("use_system_proxy")),
            provider=provider,
        )

    def client(self) -> AsyncOpenAI:
        http_client = DefaultAsyncHttpxClient(trust_env=self.use_system_proxy)
        return AsyncOpenAI(
            api_key=self.api_key, base_url=self.base_url, http_client=http_client
        )


def _parse_json_payload(raw_text: str) -> Any:
    text = str(raw_text or "").strip()
    if m := _JSON_FENCE.search(text):
        text = m.group(1).strip()
    return json.loads(
        text,
        parse_constant=lambda _: (_ for _ in ()).throw(ValueError("Non-finite JSON")),
    )


def gemini_http_options(
    config: AgentConfig, *, timeout_ms: int = 90000, transport=None
) -> tuple[dict[str, Any], httpx.AsyncClient]:
    """Pin Gemini SDK async transport to httpx so trust_env respects config.use_system_proxy."""
    ssl_ctx = ssl.create_default_context(
        cafile=os.environ.get("SSL_CERT_FILE", certifi.where()),
        capath=os.environ.get("SSL_CERT_DIR"),
    )
    kw: dict[str, Any] = {
        "trust_env": bool(config.use_system_proxy),
        "verify": ssl_ctx,
        "timeout": timeout_ms / 1000.0,
    }
    if transport is not None:
        kw["transport"] = transport
    client = httpx.AsyncClient(**kw)
    opts: dict[str, Any] = {
        "timeout": timeout_ms,
        "client_args": {"trust_env": bool(config.use_system_proxy), "verify": ssl_ctx},
        "httpx_async_client": client,
    }
    if config.base_url:
        opts["base_url"] = config.base_url.rstrip("/")
    return opts, client


async def _ask_json(
    provider: str, config: AgentConfig, system_prompt: str, user_prompt: str
) -> Any:
    if provider == "gemini":
        http_options, http_client = gemini_http_options(
            config, timeout_ms=int(AI_IMPORT_TIMEOUT * 1000)
        )
        client = genai.Client(
            vertexai=False, api_key=config.api_key, http_options=http_options
        )
        try:
            resp = await asyncio.wait_for(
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
            return _parse_json_payload(resp.text or "")
        finally:
            try:
                await client.aio.aclose()
            finally:
                try:
                    await http_client.aclose()
                finally:
                    client.close()
    client = config.client()
    try:
        resp = await asyncio.wait_for(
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
        return _parse_json_payload(resp.choices[0].message.content or "")
    finally:
        await client.close()


async def extract_rows_from_text(
    raw_text: str, provider: str = "gemini", *, caller=None
) -> tuple[list[dict[str, Any]], str]:
    config = AgentConfig.from_environment(provider)
    if caller is None and not config.configured:
        return [], "unconfigured"
    system_prompt = (
        "You extract household fund/cash holdings from user-pasted text into strict JSON. "
        "NEVER invent 6-digit fund codes that are not explicitly written in the text. "
        'Return {"rows":[{"raw_name":string,"category":string,"channel":string,"role":string,"amount":number}]} with non-negative finite amounts.'
    )
    user_prompt = f"Extract every asset holding or cash balance from the following text:\n{raw_text[:12000]}"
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
        for idx, item in enumerate(raw_rows[:200], 1):
            if not isinstance(item, dict):
                continue
            name, amt = (
                str(item.get("raw_name") or item.get("name") or "").strip(),
                item.get("amount"),
            )
            if (
                not name
                or isinstance(amt, bool)
                or not isinstance(amt, (int, float))
                or not math.isfinite(amt)
                or not (0 <= amt <= 1e12)
            ):
                continue
            rows.append(
                {
                    "row_id": f"ai{idx}",
                    "raw_name": name[:120],
                    "category": str(item.get("category") or "")[:40],
                    "channel": str(item.get("channel") or "")[:40],
                    "role": str(item.get("role") or "")[:40],
                    "amount": round(float(amt), 2),
                    "updated_at": "",
                }
            )
        return rows, "applied"
    except Exception:
        return [], "failed_fallback"


async def disambiguate_ambiguous_groups(
    groups: Sequence[dict[str, Any]], provider: str = "gemini", *, caller=None
) -> tuple[dict[str, dict[str, Any]], str]:
    ambiguous = [it for it in groups if it.get("status") == "needs_review"]
    if not ambiguous:
        return {}, "not_needed"
    config = AgentConfig.from_environment(provider)
    if caller is None and not config.configured:
        return {}, "unconfigured"
    anonymized = [
        {
            "group_id": it["group_id"],
            "raw_name": it["raw_name"],
            "category_label": it.get("category_label") or "",
            "channels": sorted(
                {
                    r.get("channel")
                    for r in it.get("source_rows", [])
                    if r.get("channel")
                }
            ),
            "warning": it.get("warning"),
            "candidates": [
                {
                    "code": c["code"],
                    "name": c["name"],
                    "in_workbench": c["in_workbench"],
                }
                for c in it.get("candidates", [])[:5]
            ],
        }
        for it in ambiguous[:30]
    ]
    system_prompt = (
        "You disambiguate household fund names using ONLY the supplied verified candidate list. "
        "NEVER invent a fund code outside `candidates`. If share class (A vs C) is uncertain, set suggested_code to null and explain why in `reason`. "
        'Return {"suggestions":[{"group_id":string,"suggested_code":string|null,"suggested_bucket":"fund"|"risk_free"|"cash"|"exclude",'
        '"suggested_category":"equity"|"bond"|"commodity"|"gold"|"money_market"|"cash_equivalent"|"other","confidence":"high"|"medium"|"low","reason":string}]}.'
    )
    allowed_by_group = {
        it["group_id"]: {c["code"] for c in it.get("candidates", [])}
        for it in ambiguous
    }
    try:
        payload = await (
            caller(
                system_prompt,
                json.dumps({"ambiguous_items": anonymized}, ensure_ascii=False),
            )
            if caller is not None
            else _ask_json(
                provider,
                config,
                system_prompt,
                json.dumps({"ambiguous_items": anonymized}, ensure_ascii=False),
            )
        )
        raw_items = payload.get("suggestions") if isinstance(payload, dict) else None
        if not isinstance(raw_items, list):
            return {}, "failed_fallback"
        verified: dict[str, dict[str, Any]] = {}
        for item in raw_items:
            if (
                not isinstance(item, dict)
                or (gid := str(item.get("group_id") or "")) not in allowed_by_group
            ):
                continue
            code = item.get("suggested_code")
            if code is not None and str(code) not in allowed_by_group[gid]:
                code = None
            bucket = str(item.get("suggested_bucket") or "fund")
            cat = str(item.get("suggested_category") or "other")
            conf = str(item.get("confidence") or "low")
            verified[gid] = {
                "suggested_code": str(code) if code else None,
                "suggested_bucket": bucket if bucket in _VALID_BUCKETS else "fund",
                "suggested_category": cat if cat in ASSET_CATEGORIES else "other",
                "confidence": conf if conf in {"high", "medium", "low"} else "low",
                "reason": str(item.get("reason") or "")[:240],
            }
        return verified, "applied"
    except Exception:
        return {}, "failed_fallback"
