"""Local in-process turn and session state, independent of any cloud agent runtime."""

import asyncio
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID, uuid4

from agent.tools import ToolCall
from agent.workbench_context import WorkbenchContext

TERMINAL_STATES = frozenset({"completed", "cancelled", "failed"})
MAX_TEXT_BYTES = 32 * 1024


class BridgeError(RuntimeError):
    def __init__(self, code: str, message: str, *, retryable=False):
        super().__init__(message)
        self.code = code
        self.retryable = retryable

    def details(self) -> dict:
        return {"code": self.code, "message": str(self), "retryable": self.retryable}


@dataclass
class ManagedTurn:
    request_id: UUID
    context: WorkbenchContext
    deadline: float = 0.0
    cancel_requested: bool = False
    status: str = "starting"
    tool_calls: dict[tuple[str, str], ToolCall] = field(default_factory=dict)
    parts: dict[tuple[int, int], tuple[str, str]] = field(default_factory=dict)
    events: list[tuple[str, dict]] = field(default_factory=list, repr=False)
    changed: asyncio.Event = field(default_factory=asyncio.Event, repr=False)
    task: asyncio.Task | None = field(default=None, repr=False)

    def emit(self, name: str, **data) -> None:
        self.events.append((name, data))
        self.changed.set()
        self.changed = asyncio.Event()

    def publish_text(
        self, output_index: int, content_index: int, text: str, *, replace: bool
    ):
        if min(output_index, content_index) < 0:
            raise BridgeError("UPSTREAM_ERROR", "Invalid assistant text coordinates.")
        index = (output_index, content_index)
        part_id, previous = self.parts.get(index, ("", ""))
        updated = text if replace else previous + text
        if updated == previous:
            return
        total_bytes = sum(
            len(value.encode("utf-8")) for _, value in self.parts.values()
        )
        if (
            total_bytes - len(previous.encode("utf-8")) + len(updated.encode("utf-8"))
            > MAX_TEXT_BYTES
        ):
            raise BridgeError(
                "RESULT_TOO_LARGE", "The assistant reply exceeds its size limit."
            )
        part_id = part_id or uuid4().hex
        self.parts[index] = (part_id, updated)
        self.emit(
            "text_delta",
            part_id=part_id,
            output_index=output_index,
            content_index=content_index,
            op="replace" if replace else "append",
            text=text,
        )


@dataclass
class ManagedSession:
    provider: str = "openai"
    remote_id: str = field(default="", repr=False)
    delete_attempted: bool = False
    deleting: bool = False
    session_id: UUID = field(default_factory=uuid4)
    history: list[dict[str, Any]] = field(default_factory=list, repr=False)
    active: ManagedTurn | None = field(default=None, repr=False)
    turns: dict[UUID, ManagedTurn] = field(default_factory=dict, repr=False)
    control: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False)

    def reserve(self, request_id: UUID, context: WorkbenchContext) -> ManagedTurn:
        if self.deleting:
            raise BridgeError("TURN_ACTIVE", "Finish clearing this session first.")
        if request_id in self.turns:
            raise BridgeError(
                "DUPLICATE_REQUEST", "Recover the existing submitted turn."
            )
        if self.active is not None:
            raise BridgeError("TURN_ACTIVE", "The previous turn is still active.")
        turn = ManagedTurn(request_id, context.model_copy(deep=True))
        turn.deadline = asyncio.get_running_loop().time() + 240
        self.turns[request_id] = turn
        self.active = turn
        return turn

    def finish(self, turn: ManagedTurn, status: str) -> None:
        turn.status = status
        if self.active is turn and status in TERMINAL_STATES:
            self.active = None
        turn.emit("done", status=status)
