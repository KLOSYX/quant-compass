import asyncio
import os
import httpx
import pytest
from agent import codex_client
from agent.codex_client import WorkbenchMCP, TOOLS
from agent.service import ManagedSession
from tests.agent_fixtures import common_recommendation as recommendation
from uuid import uuid4

common_recommendation = recommendation


@pytest.mark.skipif(
    not os.getenv("QC_TEST_CODEX"), reason="requires installed Codex CLI"
)
def test_real_codex_discovery(tmp_path, monkeypatch, common_recommendation):
    monkeypatch.setattr(codex_client, "home", lambda: tmp_path)

    async def check():
        client = codex_client.CodexClient(asyncio.Semaphore(1))
        try:
            async with asyncio.timeout(40):
                await client.start()
                from agent.codex_client import read_models

                models = await read_models(client)
                assert models and all(m["model"] and m["label"] for m in models)
                result = await client.rpc("mcpServerStatus/list", {})
                assert {row["name"]: set(row["tools"]) for row in result["data"]} == {
                    "quant_compass": set(TOOLS)
                }
                thread = await client.rpc(
                    "thread/start",
                    dict(
                        ephemeral=True,
                        approvalPolicy="never",
                        sandbox="read-only",
                        developerInstructions=codex_client.INSTRUCTIONS,
                    ),
                )
                turn = ManagedSession().reserve(uuid4(), common_recommendation[3])
                client.mcp.turn = turn
                turn.status = "running"
                reply = await client.rpc(
                    "mcpServer/tool/call",
                    dict(
                        threadId=thread["thread"]["id"],
                        server="quant_compass",
                        tool="get_workbench_snapshot",
                        arguments={},
                    ),
                )
                assert not reply.get("isError")
                assert turn.events[-1][0] == "tool_result"
        finally:
            await client.close()

    asyncio.run(check())


def test_mcp_is_private_and_turn_bound(common_recommendation):
    async def check():
        mcp = WorkbenchMCP(asyncio.Semaphore(1))
        url = await mcp.start()
        try:
            async with httpx.AsyncClient(trust_env=False) as client:
                body = dict(
                    jsonrpc="2.0",
                    id=1,
                    method="tools/call",
                    params={"name": "get_workbench_snapshot"},
                )
                assert (await client.post(url, json=body)).status_code == 403
                client.headers["Authorization"] = "Bearer " + mcp.token
                assert (
                    await client.post(
                        url, json=body, headers={"Origin": "https://example.org"}
                    )
                ).status_code == 403
                assert (await client.post(url, json=body)).json()["result"]["isError"]
                turn = ManagedSession().reserve(uuid4(), common_recommendation[3])
                mcp.turn = turn
                turn.status = "running"
                assert not (await client.post(url, json=body)).json()["result"][
                    "isError"
                ]
                assert [e for e, _ in turn.events] == ["tool_start", "tool_result"]
                body["params"]["name"] = "run_python_analysis"
                assert (await client.post(url, json=body)).json()["result"]["isError"]
        finally:
            await mcp.runner.cleanup()

    asyncio.run(check())


@pytest.mark.skipif(
    not os.getenv("QC_TEST_CODEX"), reason="requires installed Codex CLI"
)
def test_real_codex_turns_with_loopback_model(
    tmp_path, monkeypatch, common_recommendation
):
    import json
    from aiohttp import web

    monkeypatch.setattr(codex_client, "home", lambda: tmp_path)
    captured = []

    async def respond(request):
        payload = await request.json()
        captured.append(payload)
        number = len(captured) - 1
        item = dict(
            id=f"msg_{number}",
            type="message",
            role="assistant",
            content=[dict(type="output_text", text=f"Answer {number}")],
        )
        if not number:
            item = dict(
                id="fc_1",
                type="function_call",
                call_id="call_1",
                namespace="mcp__quant_compass",
                name="get_workbench_snapshot",
                arguments="{}",
            )
        events = [
            dict(type="response.created", response={"id": f"resp_{number}"}),
            dict(type="response.output_item.added", item={**item, "content": []}),
            dict(type="response.output_text.delta", delta="Answer "),
            dict(type="response.output_item.done", item=item),
            dict(
                type="response.completed",
                response={
                    "id": f"resp_{number}",
                    "status": "completed",
                    "output": [item],
                    "usage": {
                        "input_tokens": 100,
                        "output_tokens": 10,
                        "total_tokens": 110,
                    },
                },
            ),
        ]
        if not number:
            events[1]["item"] = item
            del events[2]
        return web.Response(
            content_type="text/event-stream",
            text="".join("data: " + json.dumps(e) + "\n\n" for e in events),
        )

    async def check():
        app = web.Application()
        app.router.add_post("/v1/responses", respond)
        runner = web.AppRunner(app)
        await runner.setup()
        await web.TCPSite(runner, "127.0.0.1", 0).start()
        port = runner.addresses[0][1]
        (tmp_path / "config.toml").write_text(
            f"""model_provider="fixture"
model="gpt-5.4"
[model_providers.fixture]
name="fixture"
base_url="http://127.0.0.1:{port}/v1"
wire_api="responses"
""",
            encoding="utf-8",
        )
        client = codex_client.CodexClient(asyncio.Semaphore(1))
        session = ManagedSession()
        try:
            async with asyncio.timeout(50):
                for index in (1, 2):
                    turn = session.reserve(uuid4(), common_recommendation[3])
                    turn.status = "running"
                    turn.model = "gpt-5.4" if index == 1 else "gpt-5.5"
                    turn.effort = "low" if index == 1 else "high"
                    await client.run(turn, f"question {index}")
                    assert turn.events[0][1]["model"] == turn.model
                    assert turn.events[0][1]["effort"] == turn.effort
                    assert any(
                        data.get("tokens") == 110
                        for event, data in turn.events
                        if event == "codex"
                    )
                    assert turn.parts[0, 0][1] == f"Answer {index}"
                    session.finish(turn, "completed")
                assert [(x["model"], x["reasoning"]["effort"]) for x in captured] == [
                    ("gpt-5.4", "low"),
                    ("gpt-5.4", "low"),
                    ("gpt-5.5", "high"),
                ]
                assert any(t.tool_calls for t in session.turns.values())
                assert "function_call_output" in json.dumps(captured[1]["input"])
                assert "question 1" in json.dumps(captured[2]["input"])
                assert "question 2" in json.dumps(captured[2]["input"])
                assert not {
                    "shell",
                    "exec_command",
                    "apply_patch",
                    "web_search",
                    "view_image",
                    "goals",
                } & {t.get("name", t["type"]) for t in captured[0]["tools"]}
        finally:
            await client.close()
            await runner.cleanup()

    asyncio.run(check())


def test_model_catalog_visibility_pagination_and_validation():
    from agent.codex_client import read_models, ModelCatalog
    from agent.workbench_context import BridgeError

    class Catalog:
        async def rpc(self, method, params):
            assert method == "model/list" and not params["includeHidden"]
            if params["cursor"] is None:
                return {
                    "data": [{"hidden": True, "model": "hidden"}],
                    "nextCursor": "next",
                }
            assert params["cursor"] == "next"
            return {
                "data": [
                    dict(
                        model="visible",
                        displayName="Visible",
                        defaultReasoningEffort="high",
                        isDefault=True,
                        supportedReasoningEfforts=[
                            {"reasoningEffort": "high"},
                            {"reasoningEffort": "future"},
                        ],
                    )
                ]
            }

    catalog = ModelCatalog()
    catalog.rows = asyncio.run(read_models(Catalog()))
    assert [m["model"] for m in catalog.rows] == ["visible"]
    assert catalog.resolve("visible", None) == ("visible", "high")
    assert catalog.resolve("visible", "future") == ("visible", "future")
    for model, effort in [("hidden", "high"), ("visible", "low"), (None, "high")]:
        with pytest.raises(BridgeError, match="Invalid model"):
            catalog.resolve(model, effort)
