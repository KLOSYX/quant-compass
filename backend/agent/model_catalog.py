"""Picker-visible choices from the same isolated Codex profile as chat."""

import asyncio
from time import monotonic

from agent.codex_client import CodexClient
from agent.turn import BridgeError


async def read_models(client):
    rows = {}
    cursor = None
    seen = set()
    while True:
        result = await client.rpc(
            "model/list", {"includeHidden": False, "cursor": cursor}
        )
        for item in result["data"]:
            if item.get("hidden"):
                continue
            model = item["model"]
            efforts = list(
                dict.fromkeys(
                    entry["reasoningEffort"]
                    for entry in item["supportedReasoningEfforts"]
                )
            )
            default = item.get("defaultReasoningEffort")
            rows[model] = dict(
                model=model,
                label=item["displayName"] or model,
                efforts=efforts,
                default_effort=default
                if default in efforts
                else next(iter(efforts), None),
                is_default=item["isDefault"],
            )
        cursor = result.get("nextCursor")
        if not cursor:
            return list(rows.values())
        if cursor in seen:
            raise ValueError("Repeated Codex catalog cursor")
        seen.add(cursor)


class ModelCatalog:
    def __init__(self):
        self.lock = asyncio.Lock()
        self.rows = []
        self.expires = 0

    async def load(self):
        async with self.lock:
            if self.rows and monotonic() < self.expires:
                return self.rows
            client = CodexClient(asyncio.Semaphore(1))
            try:
                async with asyncio.timeout(15):
                    await client.start(login_only=True)
                    self.rows = await read_models(client)
                    self.expires = monotonic() + 300
            except Exception:
                self.rows = []
            finally:
                await client.close()
            return self.rows

    def resolve(self, model, effort):
        if model is None and effort is None:
            return None, None
        for row in self.rows:
            if row["model"] == model:
                if effort is None:
                    return model, row["default_effort"]
                if effort in row["efforts"]:
                    return model, effort
        raise BridgeError(
            "INVALID_INPUT", "Invalid model or effort. Refresh Codex choices."
        )
