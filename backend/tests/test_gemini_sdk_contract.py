"""Offline wire contract for the exact Interactions resource used by production."""

import asyncio
from importlib.metadata import version
import json

import httpx
import pytest

from agent.config import AgentConfig
from agent.gemini_interactions import gemini_tool_definition, open_interactions
from agent.instructions import INSTRUCTIONS
from agent.registry import WORKBENCH_TOOLS


def interaction(identifier, status, steps=(), parent=None):
    return dict(
        id=identifier,
        status=status,
        previous_interaction_id=parent,
        steps=list(steps),
        created="2026-11-30T00:00:00Z",
        updated="2026-11-30T00:00:00Z",
    )


def stream(*events):
    return httpx.Response(
        200,
        headers={"content-type": "text/event-stream"},
        content="".join(
            f"event: {e['event_type']}\ndata: {json.dumps(e)}\n\n" for e in events
        ),
    )


def test_real_sdk_chain_and_single_post_on_ambiguous_errors():
    assert version("google-genai") == "2.8.0"
    assert version("openai") == "3.60.0"
    call = dict(
        type="function_call", id="c1", name="get_workbench_snapshot", arguments={}
    )
    results = [
        {
            "type": "function_result",
            "name": call["name"],
            "call_id": call["id"],
            "result": [{"type": "text", "text": '{"summary":"fixture"}'}],
        }
    ]
    definitions = [gemini_tool_definition(tool) for tool in WORKBENCH_TOOLS]
    base = dict(
        model="fixture-model",
        tools=definitions,
        store=True,
        background=True,
        system_instruction=INSTRUCTIONS,
    )
    prefix = "/v1beta/interactions"
    requests = []

    def transport(req):
        nonlocal requests
        path = req.url.path
        body = json.loads(req.content or "{}")
        requests.append((req.method, path))
        assert req.url.host == "generativelanguage.googleapis.com"
        assert req.headers["x-goog-api-key"] == "synthetic"
        assert req.headers["Api-Revision"] == "2026-05-20"
        if req.method == "DELETE":
            return httpx.Response(204)
        if path.endswith("/cancel"):
            return httpx.Response(200, json=interaction("third", "cancelled"))
        if req.method == "GET":
            if req.url.params.get("stream"):
                assert req.url.params["last_event_id"] == "e1"
                return stream(
                    {
                        "event_type": "step.delta",
                        "index": 0,
                        "delta": {"type": "text", "text": "OK"},
                    }
                )
            return httpx.Response(
                200,
                json=interaction("first", "requires_action", [call])
                if path.endswith("/first")
                else interaction("third", "cancelled"),
            )
        assert path == prefix and req.method == "POST"
        assert set(body) <= set(base) | {"input", "previous_interaction_id", "stream"}
        assert all(body[k] == v for k, v in base.items())
        if body.get("stream"):
            return stream(
                {
                    "event_type": "interaction.created",
                    "interaction": interaction("sync", "in_progress"),
                }
            )
        if body["input"] == "503" or body.get("previous_interaction_id") == "ambiguous":
            return httpx.Response(503, json={"error": {"message": "synthetic"}})
        if body["input"] == "timeout":
            raise httpx.ReadTimeout("synthetic", request=req)
        parent = body.get("previous_interaction_id")
        if parent == "first":
            assert body["input"] == results
        return httpx.Response(
            200,
            json=interaction(
                {None: "first", "first": "second", "second": "third"}[parent],
                "in_progress",
                parent=parent,
            ),
        )

    async def exercise():
        client, api = open_interactions(
            AgentConfig("fixture-model", "synthetic"),
            transport=httpx.MockTransport(transport),
        )
        try:
            assert (
                list(client.interactions.create(**base, input="sync", stream=True))[
                    0
                ].interaction.id
                == "sync"
            )
            first = await api.create(**base, input="start")
            assert (await api.get(first.id)).steps[0].id == "c1"
            second = await api.create(
                **base, input=results, previous_interaction_id=first.id
            )
            async with await api.get(
                second.id, stream=True, last_event_id="e1"
            ) as events:
                assert [event.delta.text async for event in events] == ["OK"]
            third = await api.create(
                **base, input="follow", previous_interaction_id=second.id
            )
            assert (
                (await api.cancel(third.id)).status
                == (await api.get(third.id)).status
                == "cancelled"
            )
            for obj in (third, second, first):
                assert (await api.with_raw_response.delete(obj.id)).status_code == 204
            assert requests[-3:] == [
                ("DELETE", prefix + "/" + i) for i in ("third", "second", "first")
            ]
            for args in (
                {"input": "503"},
                {"input": results, "previous_interaction_id": "ambiguous"},
                {"input": "timeout"},
            ):
                count = len(requests)
                with pytest.raises(Exception) as exc:
                    await api.create(**base, **args)
                assert (
                    getattr(exc.value, "status_code", None) == 503
                    or "Timeout" in type(exc.value).__name__
                )
                assert requests[count:] == [("POST", prefix)]
        finally:
            await client.aio.aclose()
            client.close()

    asyncio.run(exercise())
