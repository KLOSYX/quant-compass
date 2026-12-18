"""Session-local, stateless Streamable HTTP MCP endpoint for Codex."""

import asyncio
import secrets
from uuid import uuid4

from aiohttp import web

from agent.registry import WORKBENCH_TOOLS
from agent.tools import ToolCall, encode_json, execute_bounded, tool_failure

TOOLS = {t.name: t for t in WORKBENCH_TOOLS}
VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26")


class WorkbenchMCP:
    def __init__(self, slots):
        self.token = secrets.token_urlsafe(32)
        self.slots = slots
        self.turn = None
        app = web.Application(client_max_size=65536)
        app.router.add_post("/mcp", self.handle)
        self.runner = web.AppRunner(app, access_log=None, shutdown_timeout=1)

    async def start(self):
        await self.runner.setup()
        await web.TCPSite(self.runner, "127.0.0.1", 0).start()
        self.host = f"127.0.0.1:{self.runner.addresses[0][1]}"
        return f"http://{self.host}/mcp"

    async def handle(self, request):
        if (
            request.host != self.host
            or "Origin" in request.headers
            or not secrets.compare_digest(
                request.headers.get("Authorization", "").encode(),
                f"Bearer {self.token}".encode(),
            )
        ):
            raise web.HTTPForbidden()
        if request.content_type != "application/json":
            raise web.HTTPUnsupportedMediaType()
        try:
            body = await request.json()
        except ValueError:
            raise web.HTTPBadRequest() from None
        if not isinstance(body, dict) or body.get("jsonrpc") != "2.0":
            raise web.HTTPBadRequest()
        if "id" not in body:
            return web.Response(status=202)
        method = body.get("method")
        params = body.get("params") or {}
        if not isinstance(params, dict):
            raise web.HTTPBadRequest()
        reply = {"jsonrpc": "2.0", "id": body["id"]}
        if method == "initialize":
            version = params.get("protocolVersion")
            reply["result"] = dict(
                protocolVersion=version if version in VERSIONS else VERSIONS[0],
                capabilities={"tools": {}},
                serverInfo={"name": "quant_compass", "version": "1"},
            )
        elif method == "ping":
            reply["result"] = {}
        elif method == "tools/list":
            reply["result"] = {
                "tools": [
                    dict(
                        name=t.name,
                        description=t.description,
                        inputSchema=t.parameters,
                        annotations={"readOnlyHint": True, "destructiveHint": False},
                    )
                    for t in TOOLS.values()
                ]
            }
        elif method == "tools/call" and isinstance(params.get("name"), str):
            reply["result"] = await self.call(
                params["name"], params.get("arguments", {})
            )
        else:
            reply["error"] = {"code": -32601, "message": "Unknown method"}
        return web.json_response(reply, dumps=encode_json)

    async def call(self, name, arguments):
        turn = self.turn
        tool = TOOLS.get(name)
        if (
            not tool
            or not turn
            or turn.status != "running"
            or not isinstance(arguments, dict)
        ):
            return {
                "isError": True,
                "content": [{"type": "text", "text": "TOOL_UNAVAILABLE"}],
            }
        identifier = uuid4().hex
        turn.emit("tool_start", tool=name, tool_id=identifier)
        try:
            async with asyncio.timeout(30):
                await self.slots.acquire()
                worker = asyncio.create_task(
                    asyncio.to_thread(execute_bounded, tool, turn.context, arguments)
                )
                worker.add_done_callback(lambda _: self.slots.release())
                outcome = await asyncio.shield(worker)
        except TimeoutError:
            outcome = tool_failure(
                "TOOL_TIMEOUT", "Local tool timed out.", retryable=True
            )
        if turn is not self.turn or turn.status != "running":
            raise web.HTTPGone()
        call = ToolCall(identifier, name, str(turn.request_id), identifier, outcome)
        turn.tool_calls[name, identifier] = call
        turn.emit("tool_result", **call.browser_card())
        ok = outcome.status == "ok"
        return {
            "isError": not ok,
            "content": [
                {
                    "type": "text",
                    "text": encode_json(
                        outcome.model_data if ok else {"code": outcome.error["code"]}
                    ),
                }
            ],
        }
