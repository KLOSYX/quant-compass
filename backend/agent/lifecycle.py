"""Confirm recovery, cancellation and deletion against the same remote root turn."""

import asyncio
from uuid import UUID

from agent.turn import BridgeError, TERMINAL_STATES


class SessionLifecycle:
    async def _restore_items(self, session, turn):
        page = await self._sessions.turns.items.list(
            turn.upstream_id, session_id=session.remote_id, order="asc", limit=100
        )
        index = 0
        while True:
            for item in page.data:
                if (
                    getattr(item, "turn_id", None) != turn.upstream_id
                    or getattr(item, "role", None) == "user"
                ):
                    continue
                if item.type == "message" and item.role == "assistant":
                    position = turn.item_indices.get(item.id, index)
                    for content_index, part in enumerate(item.content):
                        if part.type == "output_text":
                            turn.publish_text(
                                position, content_index, part.text, replace=True
                            )
                index += 1
            if not getattr(page, "has_more", False):
                break
            page = await page.get_next_page()

    async def _reconcile(self, session, turn):
        if turn.upstream_id is None:
            await self._bind_root(session, turn)
        if turn.upstream_id is None:
            return
        saved = await self._sessions.turns.retrieve(
            turn.upstream_id, session_id=session.remote_id
        )
        if saved.session_id != session.remote_id or saved.id != turn.upstream_id:
            return
        await self._restore_items(session, turn)
        if saved.status in TERMINAL_STATES:
            self._set_terminal(session, turn, saved.status)
            return
        if turn.cancel_requested:
            await self._cancel_known(session, turn)
            return
        state = await self._sessions.retrieve(session.remote_id)
        if state.id == session.remote_id and state.required_actions:
            await self._handle_actions(
                session, turn, state.required_actions, reconcile=True
            )

    async def _resume(self, session, turn):
        turn.resumed = True
        try:
            stream = await self._sessions.events.stream(session.remote_id)
        except Exception:
            await self._reconcile(session, turn)
            if turn.status in TERMINAL_STATES:
                return
            raise
        async with stream:
            await self._reconcile(session, turn)
            if turn.status in TERMINAL_STATES:
                return
            async for event in stream:
                await self._handle_event(session, turn, event)
                if turn.status in TERMINAL_STATES:
                    return
            await self._reconcile(session, turn)

    def recover(self, session, request_id: UUID):
        turn = session.turns.get(request_id)
        if turn is None:
            raise BridgeError("TURN_NOT_FOUND", "The requested turn is unavailable.")
        if turn.status == "unconfirmed" and (turn.task is None or turn.task.done()):
            if turn.deadline <= asyncio.get_running_loop().time():
                turn.cancel_requested = True
                turn.deadline = asyncio.get_running_loop().time() + 10
            turn.status = "recovering"
            turn.task = asyncio.create_task(self._drive(session, turn, None))
        return turn

    async def cancel(self, session, request_id: UUID):
        turn = session.turns.get(request_id)
        if turn is None or (session.active is not None and session.active is not turn):
            raise BridgeError(
                "TURN_MISMATCH", "The request does not match the active turn."
            )
        if turn.status in TERMINAL_STATES:
            return turn.status
        turn.cancel_requested = True
        try:
            async with asyncio.timeout(10):
                return await self._cancel_known(session, turn)
        except TimeoutError:
            return turn.status if turn.status in TERMINAL_STATES else "cancelling"

    async def _cancel_known(self, session, turn):
        async with session.control:
            if turn.status in TERMINAL_STATES:
                return turn.status
            if session.active is not turn:
                raise BridgeError(
                    "TURN_MISMATCH", "The requested turn is no longer active."
                )
            if not session.remote_id or not turn.submitted:
                return "cancelling"
            if turn.upstream_id is None:
                await self._bind_root(session, turn)
            if turn.upstream_id is None:
                return "cancelling"
            saved = await self._sessions.turns.retrieve(
                turn.upstream_id, session_id=session.remote_id
            )
            if saved.id != turn.upstream_id or saved.session_id != session.remote_id:
                return "cancelling"
            if saved.status not in TERMINAL_STATES and session.active is turn:
                if not turn.cancel_sent:
                    await self._sessions.events.create(
                        session.remote_id,
                        events=[{"type": "agent.session.input.cancel"}],
                        idempotency_key=f"cancel-{turn.request_id}",
                    )
                    turn.cancel_sent = True
                saved = await self._sessions.turns.retrieve(
                    turn.upstream_id, session_id=session.remote_id
                )
            if saved.id == turn.upstream_id and saved.session_id == session.remote_id:
                self._set_terminal(session, turn, saved.status)
            return turn.status if turn.status in TERMINAL_STATES else "cancelling"

    async def delete(self, session):
        if session.active is not None or session.deleting:
            raise BridgeError(
                "TURN_ACTIVE", "Confirm the active turn before clearing the session."
            )
        session.deleting = True
        try:
            async with asyncio.timeout(10), session.control:
                if not session.remote_id:
                    if session.creation_uncertain:
                        raise BridgeError(
                            "UPSTREAM_ERROR",
                            "Remote session creation could not be confirmed.",
                        )
                    return
                session.delete_attempted = True
                confirmation = await self._sessions.delete(session.remote_id)
                if (
                    confirmation.id != session.remote_id
                    or confirmation.deleted is not True
                ):
                    raise BridgeError(
                        "UPSTREAM_ERROR",
                        "Remote session deletion was not confirmed.",
                        retryable=True,
                    )
        finally:
            session.deleting = False
