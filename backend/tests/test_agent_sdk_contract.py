"""Exercise the installed Managed Agents SDK without contacting OpenAI."""

import asyncio
import inspect
import json

import httpx2
import openai
from openai.types.beta.agent_session import AgentSession
from openai.types.beta.agent_session_deleted import AgentSessionDeleted
from openai.types.beta.agent_session_requires_action_event import (
    AgentSessionRequiresActionEvent,
)


def test_managed_agents_sdk_contract():
    base = "/v1/agents/sessions"
    session_path = f"{base}/session_test"
    events_path = f"{session_path}/events"
    turn_path = f"{session_path}/turns/turn_test"
    turn = {
        "id": "turn_test",
        "agent_id": "agent_test",
        "session_id": "session_test",
        "object": "agent.session.turn",
        "created_at": 1,
        "status": "cancelled",
    }
    action = {
        "type": "function_call",
        "turn_id": "turn_test",
        "call_id": "call_test",
        "name": "simulate_what_if",
        "arguments": {"overrides": {"monthly_budget_delta": 2000}},
    }
    session = {
        "id": "session_test",
        "agent": {
            "id": "agent_test",
            "model": "synthetic-model",
            "multi_agent": {"enabled": False},
            "reasoning": {},
            "service_tier": "default",
            "text": {},
            "tools": [],
        },
        "created_at": 1,
        "environment": {"type": "none"},
        "last_active_at": 1,
        "metadata": {},
        "object": "agent.session",
        "required_actions": [],
        "spend_control": {},
        "status": "idle",
        "vault_ids": [],
    }
    waiting = {**session, "status": "requires_action", "required_actions": [action]}
    agent = {"name": "Test", "model": "synthetic-model", "instructions": "Test only"}
    message = {
        "type": "agent.session.input.message",
        "input": [
            {"role": "user", "content": [{"type": "input_text", "text": "Test"}]}
        ],
    }
    tool_result = {
        "type": "agent.session.input.tool_result",
        "turn_id": action["turn_id"],
        "call_id": action["call_id"],
        "success": True,
        "output": '{"status":"ok"}',
    }
    cancel = {"type": "agent.session.input.cancel"}
    request_order = iter(
        [
            (
                "POST",
                base,
                {"agent": agent, "environment": {"type": "none"}, "stream": False},
                None,
                session,
            ),
            ("GET", events_path, None, None, "sse"),
            ("POST", events_path, {"events": [message]}, "request-1", None),
            ("POST", events_path, {"events": [tool_result]}, "tool-1", None),
            ("GET", session_path, None, None, waiting),
            (
                "GET",
                f"{session_path}/turns",
                None,
                None,
                {"data": [turn], "has_more": False},
            ),
            ("GET", f"{turn_path}/items", None, None, {"data": [], "has_more": False}),
            ("POST", events_path, {"events": [cancel]}, "cancel-1", None),
            ("GET", turn_path, None, None, turn),
            ("POST", events_path, {"events": [message]}, "request-2", None),
            (
                "DELETE",
                session_path,
                None,
                None,
                {
                    "id": "session_test",
                    "object": "agent.session.deleted",
                    "deleted": True,
                },
            ),
        ]
    )

    def transport(request):
        method, path, body, key, response = next(request_order)
        assert (request.method, request.url.path) == (method, path)
        assert request.headers["OpenAI-Beta"] == "agents=v1"
        assert request.headers.get("Idempotency-Key") == key
        assert (json.loads(request.content) if request.content else None) == body
        if path == f"{session_path}/turns":
            assert request.url.params["order"] == "desc"
        if response == "sse":
            event = {
                "type": "agent.session.requires_action",
                "event_id": "event_test",
                "session": waiting,
            }
            return httpx2.Response(
                200,
                headers={"Content-Type": "text/event-stream"},
                text=f"data: {json.dumps(event)}\n\n",
            )
        if response is None:
            return httpx2.Response(202)
        return httpx2.Response(200, json=response)

    async def exercise():
        http = httpx2.AsyncClient(
            transport=httpx2.MockTransport(transport), trust_env=False
        )
        async with openai.AsyncOpenAI(
            api_key="synthetic-key",
            base_url="https://example.invalid/v1",
            http_client=http,
            max_retries=0,
        ) as client:
            sessions = client.beta.agents.sessions
            assert openai.__version__ == "3.60.0"
            print(f"openai={openai.__version__}")
            transport_parameters = "extra_headers extra_query extra_body timeout"
            expected = [
                (
                    sessions.create,
                    "environment output_type tool_handlers agent agent_id input metadata prompt_cache_options review spend_control stream stream_options vault_ids",
                    "AgentSession | AsyncAgentSessionEventStream[OutputT]",
                ),
                (
                    sessions.events.stream,
                    "session_id include_obfuscation",
                    "AsyncStream[AgentSessionEvent]",
                ),
                (sessions.events.create, "session_id events idempotency_key", "None"),
                (sessions.retrieve, "session_id", "AgentSession"),
                (sessions.turns.retrieve, "turn_id session_id", "Turn"),
                (
                    sessions.turns.list,
                    "session_id after limit order",
                    "AsyncPaginator[Turn, AsyncCursorPage[Turn]]",
                ),
                (
                    sessions.turns.items.list,
                    "turn_id session_id after limit order",
                    "AsyncPaginator[AgentSessionItem, AsyncConversationCursorPage[AgentSessionItem]]",
                ),
                (sessions.delete, "session_id", "AgentSessionDeleted"),
            ]
            for method, parameters, result in expected:
                signature = inspect.signature(method)
                print(method.__qualname__, signature)
                assert (
                    list(signature.parameters)
                    == (parameters + " " + transport_parameters).split()
                )
                assert signature.return_annotation == result
            high_level = inspect.signature(sessions.stream)
            print(sessions.stream.__qualname__, high_level)
            assert (
                list(high_level.parameters)
                == "session_id input output_type tool_handlers on_tool_error idempotency_key extra_headers timeout".split()
            )
            assert high_level.return_annotation == "AsyncAgentSessionStream[OutputT]"
            assert not inspect.iscoroutinefunction(sessions.stream)

            created = await sessions.create(
                environment={"type": "none"}, agent=agent, stream=False
            )
            assert isinstance(created, AgentSession)
            assert created.environment.type == "none"
            async with await sessions.events.stream(created.id) as stream:
                assert (
                    await sessions.events.create(
                        created.id, events=[message], idempotency_key="request-1"
                    )
                    is None
                )
                event = await anext(stream.__aiter__())
                assert isinstance(event, AgentSessionRequiresActionEvent)
                assert event.session.required_actions[0].model_dump() == action
                assert (
                    await sessions.events.create(
                        created.id, events=[tool_result], idempotency_key="tool-1"
                    )
                    is None
                )
            assert (await sessions.retrieve(created.id)).required_actions[
                0
            ].call_id == "call_test"
            assert (await sessions.turns.list(created.id, order="desc")).data[
                0
            ].id == "turn_test"
            assert (
                await sessions.turns.items.list("turn_test", session_id=created.id)
            ).data == []
            assert (
                await sessions.events.create(
                    created.id, events=[cancel], idempotency_key="cancel-1"
                )
                is None
            )
            assert (
                await sessions.turns.retrieve("turn_test", session_id=created.id)
            ).status == "cancelled"
            assert (
                await sessions.events.create(
                    created.id, events=[message], idempotency_key="request-2"
                )
                is None
            )
            deletion = await sessions.delete(created.id)
            assert isinstance(deletion, AgentSessionDeleted)
            assert deletion.id == created.id and deletion.deleted is True
        assert next(request_order, None) is None

    asyncio.run(exercise())
