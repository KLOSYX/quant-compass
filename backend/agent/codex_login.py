"""Local ChatGPT OAuth via Codex. The app never handles callback credentials."""

import asyncio
from urllib.parse import urlsplit
from uuid import uuid4

from agent import codex_client
from agent.turn import BridgeError


class BrowserLogin:
    def __init__(self):
        self.owner = None
        self.id = None
        self.task = None
        self.state = "idle"
        self.url = None

    @property
    def busy(self):
        return self.task is not None and not self.task.done()

    def pending(self, owner):
        return (
            self.id
            if owner and owner == self.owner and self.state == "waiting"
            else None
        )

    def check(self, owner, identifier):
        if not owner or self.owner != owner or self.id != identifier:
            raise BridgeError("SESSION_NOT_FOUND", "Login unavailable.")
        return dict(id=self.id, state=self.state, auth_url=self.url)

    async def start(self, owner):
        if self.busy:
            if self.pending(owner):
                return self.check(owner, self.id)
            raise BridgeError("TURN_ACTIVE", "A login is already in progress.")
        if not codex_client.executable():
            raise BridgeError("AGENT_UNAVAILABLE", "Codex CLI not found.")
        self.owner, self.id = owner, uuid4()
        self.state = "starting"
        ready = asyncio.Event()
        self.task = asyncio.create_task(self._run(ready))
        await ready.wait()
        if self.state not in {"waiting", "completed"}:
            raise BridgeError("UPSTREAM_AUTH", "Could not start ChatGPT login.")
        return self.check(owner, self.id)

    async def _run(self, ready):
        client = codex_client.CodexClient(asyncio.Semaphore(1))
        try:
            async with asyncio.timeout(20):
                await client.start(login_only=True)
                result = await client.rpc("account/login/start", {"type": "chatgpt"})
                parsed = urlsplit(result["authUrl"])
                if (
                    result["type"] != "chatgpt"
                    or parsed.scheme != "https"
                    or parsed.netloc != "auth.openai.com"
                    or not result["loginId"]
                ):
                    raise ValueError("Unexpected authorization endpoint")
            self.url = result["authUrl"]
            self.state = "waiting"
            ready.set()
            async with asyncio.timeout(300):
                while True:
                    event = await client.read()
                    if event.get("method") != "account/login/completed":
                        continue
                    params = event["params"]
                    if params.get("loginId") != result["loginId"]:
                        continue
                    self.state = (
                        "completed"
                        if params.get("success") is True
                        and codex_client.status()["configured"]
                        else "failed"
                    )
                    return
        except asyncio.CancelledError:
            self.state = "cancelled"
        except TimeoutError:
            self.state = "expired"
        except Exception:
            self.state = "failed"
        finally:
            self.url = None
            ready.set()
            await client.close()

    async def close(self):
        if self.busy:
            if self.state in {"starting", "waiting"}:
                self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
