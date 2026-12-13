"""Drive one local turn across stored Gemini interactions without replaying POSTs."""

import asyncio

from agent.bridge import MAX_TOOLS, ToolBridge
from agent.gemini_interactions import (
    Node,
    gemini_tool_definition,
    invalid,
    open_interactions,
)
from agent.instructions import INSTRUCTIONS
from agent.registry import WORKBENCH_TOOLS
from agent.tools import encode_json
from agent.turn import BridgeError, TERMINAL_STATES


def safe_error(exc):
    if isinstance(exc, BridgeError):
        return exc
    status = getattr(exc, "status_code", None)
    if isinstance(exc, TimeoutError) or "Timeout" in type(exc).__name__:
        return BridgeError(
            "UPSTREAM_TIMEOUT",
            "Google did not confirm the request in time.",
            retryable=True,
        )
    if status in {401, 403}:
        return BridgeError(
            "UPSTREAM_AUTH", "The Google project did not authorize the request."
        )
    if status == 429:
        return BridgeError(
            "UPSTREAM_LIMIT", "The Google project limit was reached.", retryable=True
        )
    return BridgeError(
        "UPSTREAM_ERROR", "Google could not confirm the interaction.", retryable=True
    )


class GeminiBridge(ToolBridge):
    def __init__(
        self, config, *, worker_slots=None, transport=None, tools=WORKBENCH_TOOLS
    ):
        super().__init__(config.model, tools, worker_slots)
        self._declarations = [
            gemini_tool_definition(tool) for tool in self._tools.values()
        ]
        self.client, self.api = open_interactions(config, transport=transport)

    async def close(self):
        try:
            await self.client.aio.aclose()
        finally:
            self.client.close()

    async def _create(self, session, turn, payload, parent, batch=()):
        # No await between checking ownership, recording ambiguous submission, and POST.
        if turn.cancel_requested or session.active is not turn:
            return None
        turn.submitted = True
        turn.upstream_id = None
        session.creation_uncertain = True
        if batch:
            session.nodes[parent].submitted_calls.update(
                action.call_id for action in batch
            )
        try:
            saved = await self.api.create(
                model=self._model,
                input=payload,
                system_instruction=INSTRUCTIONS,
                tools=self._declarations,
                background=True,
                store=True,
                **({"previous_interaction_id": parent} if parent else {}),
            )
        except Exception as exc:
            if getattr(exc, "status_code", None) in {400, 401, 403, 404, 429}:
                session.creation_uncertain = False
                turn.emit("error", **safe_error(exc).details())
                session.finish(turn, "failed")
                return None
            raise
        if not saved.id or saved.id in session.nodes:
            raise invalid()
        node = Node(saved.id, parent)
        node.check(saved)
        session.nodes[node.id] = node
        session.creation_uncertain = False
        turn.upstream_id = node.id
        return node

    async def _get(self, node):
        saved = await self.api.get(node.id, include_input=False)
        node.check(saved)
        return saved

    async def _observe(self, node, turn, *, recovering):
        saved = await self._get(node)
        if saved.status != "in_progress" or turn.cancel_requested:
            return saved
        cursor = node.cursor
        if recovering and not cursor:
            node.snapshot(turn, saved)
        try:
            stream = await self.api.get(
                node.id,
                stream=True,
                include_input=False,
                **({"last_event_id": cursor} if cursor else {}),
            )
        except Exception as exc:
            if not cursor or getattr(exc, "status_code", None) not in {400, 410, 422}:
                raise
            node.cursor = None
            return await self._observe(node, turn, recovering=True)
        try:
            async for event in stream:
                if turn.status in TERMINAL_STATES or turn.cancel_requested:
                    break
                node.event(turn, event, append=bool(cursor) or not recovering)
                if event.event_type in {"interaction.completed", "error"} or (
                    event.event_type == "interaction.status_update"
                    and event.status != "in_progress"
                ):
                    break
        finally:
            await stream.close()
        return await self._get(node)

    def _finish(self, session, turn, node, saved):
        if session.active is not turn:
            return True
        node.check(saved)
        state = saved.status
        if state not in {
            "cancelled",
            "completed",
            "failed",
            "incomplete",
            "budget_exceeded",
        }:
            return False
        if state == "completed" and node.actions(saved):
            return False
        try:
            node.snapshot(turn, saved)
        except BridgeError as exc:
            if exc.code != "RESULT_TOO_LARGE":
                raise
            node.replace_texts(turn, {})
            turn.emit("error", **exc.details())
        if state == "completed":
            session.remote_id = node.id
        elif state != "cancelled":
            turn.emit(
                "error",
                **BridgeError(
                    "UPSTREAM_ERROR",
                    "Google reported an incomplete or failed interaction.",
                ).details(),
            )
            state = "failed"
        if session.active is turn:
            session.finish(turn, state)
            if turn.task is not asyncio.current_task() and not turn.task.done():
                turn.task.cancel()
        return True

    async def _follow(self, session, turn, node, *, recovering):
        while session.active is turn and node is not None:
            if turn.cancel_requested:
                await self.cancel(session, turn.request_id)
                return
            try:
                saved = await self._observe(node, turn, recovering=recovering)
            except Exception as exc:
                if isinstance(exc, BridgeError):
                    raise
                saved = await self._get(node)
            if session.active is not turn:
                return
            if turn.cancel_requested:
                await self.cancel(session, turn.request_id)
                return
            if self._finish(session, turn, node, saved):
                return
            if saved.status != "in_progress" or not node.cursor:
                node.snapshot(turn, saved)
            if saved.status not in {"completed", "requires_action"}:
                raise invalid()
            batch = node.actions(saved)
            if not batch:
                raise invalid()
            if (
                len(turn.tool_calls.keys() | {(node.id, a.call_id) for a in batch})
                > MAX_TOOLS
            ):
                raise BridgeError(
                    "TOOL_LIMIT", "The turn exceeded its local tool limit."
                )
            results = []
            for action in batch:
                if turn.cancel_requested or session.active is not turn:
                    break
                call = await self.local_call(turn, action)
                outcome = call.outcome
                ok = outcome.status == "ok"
                results.append(
                    {
                        "type": "function_result",
                        "name": call.tool,
                        "call_id": call.call_id,
                        "result": [
                            {
                                "type": "text",
                                "text": encode_json(
                                    outcome.model_data
                                    if ok
                                    else {"code": outcome.error["code"]}
                                ),
                            }
                        ],
                        **({} if ok else {"is_error": True}),
                    }
                )
            if turn.cancel_requested:
                await self.cancel(session, turn.request_id)
                return
            node = await self._create(session, turn, results, node.id, batch)
            recovering = False

    async def _drive(self, session, turn, message):
        if session.active is not turn:
            return
        error = None
        try:
            async with asyncio.timeout_at(turn.deadline):
                turn.status = "running"
                if message is not None:
                    ctx = turn.context
                    text = f"Workbench language: {ctx.language}; stage: {ctx.stage}; plan: {ctx.plan.status}.\n{message}"
                    node = await self._create(
                        session, turn, text, session.remote_id or None
                    )
                else:
                    node = session.nodes.get(turn.upstream_id)
                await self._follow(session, turn, node, recovering=message is None)
        except Exception as exc:
            error = safe_error(exc)
            if (
                session.active is turn
                and turn.upstream_id
                and error.code in {"TOOL_LIMIT", "RESULT_TOO_LARGE", "UPSTREAM_TIMEOUT"}
            ):
                turn.emit("error", **error.details())
                try:
                    await self.cancel(session, turn.request_id)
                except BridgeError:
                    pass
        if session.active is turn:
            if not turn.events or turn.events[-1][0] != "error":
                turn.emit("error", **(error or invalid()).details())
            session.finish(turn, "unconfirmed")

    def recover(self, session, request_id):
        turn = session.turns.get(request_id)
        if turn is None:
            raise BridgeError("TURN_NOT_FOUND", "The requested turn is unavailable.")
        if turn.status == "unconfirmed" and turn.upstream_id and turn.task.done():
            if asyncio.get_running_loop().time() >= turn.deadline:
                turn.cancel_requested = True
                turn.deadline = asyncio.get_running_loop().time() + 10
            turn.status = "recovering"
            turn.task = asyncio.create_task(self._drive(session, turn, None))
        return turn

    async def cancel(self, session, request_id):
        turn = session.turns.get(request_id)
        if turn is None or (session.active is not None and session.active is not turn):
            raise BridgeError(
                "TURN_MISMATCH", "The request does not match the active turn."
            )
        if turn.status in TERMINAL_STATES:
            return turn.status
        turn.cancel_requested = True
        if not turn.submitted:
            session.finish(turn, "cancelled")
            return turn.status
        if not turn.upstream_id:
            return "cancelling"
        try:
            async with asyncio.timeout(10), session.control:
                if session.active is not turn:
                    return turn.status
                node = session.nodes[turn.upstream_id]
                saved = await self._get(node)
                if not self._finish(session, turn, node, saved):
                    if not turn.cancel_sent:
                        reply = await self.api.cancel(node.id)
                        node.check(reply)
                        turn.cancel_sent = True
                    saved = await self._get(node)
                    self._finish(session, turn, node, saved)
                return turn.status if turn.status in TERMINAL_STATES else "cancelling"
        except Exception as exc:
            raise safe_error(exc) from None

    async def delete(self, session):
        if session.active or session.deleting:
            raise BridgeError(
                "TURN_ACTIVE", "Confirm the active turn before clearing the session."
            )
        session.deleting = session.delete_attempted = True
        try:
            async with asyncio.timeout(10), session.control:
                if session.creation_uncertain:
                    raise invalid()
                for node in reversed(session.nodes.values()):
                    if not node.deleted:
                        response = await self.api.with_raw_response.delete(node.id)
                        if response.status_code not in {200, 204}:
                            raise invalid()
                        node.deleted = True
        except Exception as exc:
            raise safe_error(exc) from None
        finally:
            session.deleting = False
