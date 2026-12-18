"""Minimal Codex App Server stdio client. One ephemeral thread per drawer session."""

import asyncio
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from agent.context_summary import format_context_header
from agent.instructions import INSTRUCTIONS
from agent.turn import BridgeError
from agent.workbench_mcp import WorkbenchMCP


def home():
    return Path.home() / ".quant-compass" / "codex"


def executable():
    return shutil.which("codex.exe" if os.name == "nt" else "codex")


def status():
    installed = bool(executable())
    return dict(
        enabled=installed, configured=installed and (home() / "auth.json").is_file()
    )


class CodexClient:
    def __init__(self, slots):
        self.mcp = WorkbenchMCP(slots)
        self.process = None
        self.directory = None
        self.thread = None
        self.sequence = 0

    async def start(self, *, login_only=False):
        url = None if login_only else await self.mcp.start()
        home().mkdir(mode=0o700, parents=True, exist_ok=True)
        self.directory = tempfile.TemporaryDirectory(prefix="qc-assistant-")
        env = {
            k: v
            for k, v in os.environ.items()
            if k.upper()
            in {
                "PATH",
                "HOME",
                "USERPROFILE",
                "LOCALAPPDATA",
                "APPDATA",
                "SYSTEMROOT",
                "WINDIR",
                "TEMP",
                "TMP",
                "TMPDIR",
                "LANG",
                "HTTP_PROXY",
                "HTTPS_PROXY",
                "NO_PROXY",
                "SSL_CERT_FILE",
            }
        }
        env["NO_PROXY"] = "127.0.0.1,localhost," + env.get("NO_PROXY", "")
        env["CODEX_HOME"] = str(home())
        args = [executable(), "app-server", "--stdio"]
        for flag in (
            "view_image",
            "image_generation",
            "goals",
            "apps",
            "plugins",
            "multi_agent",
            "shell_tool",
            "unified_exec",
            "shell_snapshot",
        ):
            args.extend(["--disable", flag])
        for override in (
            'web_search="disabled"',
            'sandbox_mode="read-only"',
            'approval_policy="never"',
            'cli_auth_credentials_store="file"',
        ):
            args.extend(["-c", override])
        if url:
            env["QC_MCP_TOKEN"] = self.mcp.token
            args.extend(
                [
                    "-c",
                    f'mcp_servers.quant_compass.url="{url}"',
                    "-c",
                    'mcp_servers.quant_compass.bearer_token_env_var="QC_MCP_TOKEN"',
                    "-c",
                    "mcp_servers.quant_compass.required=true",
                ]
            )
        # Popen also works on Windows uvicorn's SelectorEventLoop.
        self.process = subprocess.Popen(
            args,
            cwd=self.directory.name,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        await self.rpc(
            "initialize",
            {
                "clientInfo": {
                    "name": "quant_compass",
                    "title": "Quant Compass",
                    "version": "1.0.0",
                }
            },
        )
        await self.write({"method": "initialized"})

    async def write(self, body):
        data = (json.dumps(body) + "\n").encode()

        def send():
            self.process.stdin.write(data)
            self.process.stdin.flush()

        await asyncio.to_thread(send)

    async def read(self):
        while True:
            line = await asyncio.to_thread(
                self.process.stdout.readline, 4 * 1024 * 1024
            )
            if not line or not line.endswith(b"\n"):
                raise BridgeError("UPSTREAM_ERROR", "Codex disconnected.")
            event = json.loads(line)
            if "id" in event and "method" in event:
                await self.write(
                    {
                        "id": event["id"],
                        "error": {"code": -32601, "message": "Unsupported request"},
                    }
                )
                continue
            return event

    async def rpc(self, method, params):
        self.sequence += 1
        await self.write(dict(id=self.sequence, method=method, params=params))
        while True:
            msg = await self.read()
            if msg.get("id") == self.sequence:
                if "error" in msg:
                    raise BridgeError("UPSTREAM_ERROR", f"Codex rejected {method}.")
                return msg["result"]

    async def run(self, turn, message):
        if not self.process:
            await self.start()
            result = await self.rpc(
                "thread/start",
                dict(
                    ephemeral=True,
                    model=turn.model,
                    approvalPolicy="never",
                    sandbox="read-only",
                    developerInstructions=INSTRUCTIONS,
                ),
            )
            self.thread = result["thread"]["id"]
            self.model = result["model"]
            self.effort = result.get("reasoningEffort")
        options = {}
        if turn.model:
            options = {"model": turn.model, "effort": turn.effort}
        self.mcp.turn = turn
        try:
            result = await self.rpc(
                "turn/start",
                {
                    "threadId": self.thread,
                    **options,
                    "input": [
                        {
                            "type": "text",
                            "text": format_context_header(turn.context)
                            + "\n"
                            + message,
                        }
                    ],
                },
            )
            if options:
                self.model, self.effort = turn.model, turn.effort
            turn.emit("codex", model=self.model, effort=self.effort)
            await self.stream(turn, result["turn"]["id"])
        finally:
            self.mcp.turn = None

    async def stream(self, turn, turn_id):
        indexes = {}
        while True:
            event = await self.read()
            data = event.get("params") or {}
            if data.get("threadId") != self.thread:
                continue
            method = event.get("method")
            if method == "turn/completed" and data["turn"]["id"] == turn_id:
                result = data["turn"]
                if result["status"] == "completed":
                    return
                info = (result.get("error") or {}).get("codexErrorInfo")
                code = {
                    "unauthorized": "UPSTREAM_AUTH",
                    "usageLimitExceeded": "UPSTREAM_LIMIT",
                }.get(str(info), "UPSTREAM_ERROR")
                raise BridgeError(code, "Codex could not complete this request.")
            if data.get("turnId") != turn_id:
                continue
            if method == "thread/tokenUsage/updated":
                tokens = data["tokenUsage"]["last"]["totalTokens"]
                turn.emit("codex", model=self.model, effort=self.effort, tokens=tokens)
            elif method == "item/agentMessage/delta":
                idx = indexes.setdefault(data["itemId"], len(indexes))
                turn.publish_text(idx, 0, data["delta"], replace=False)
            elif method == "item/completed" and data["item"]["type"] == "agentMessage":
                item = data["item"]
                idx = indexes.setdefault(item["id"], len(indexes))
                turn.publish_text(idx, 0, item["text"], replace=True)

    async def close(self):
        self.mcp.turn = None
        if self.process:
            proc = self.process
            if proc.poll() is None:
                proc.kill()
            await asyncio.to_thread(proc.wait)
            proc.stdin.close()
            proc.stdout.close()
        await self.mcp.runner.cleanup()
        if self.directory:
            self.directory.cleanup()
