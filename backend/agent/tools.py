"""Registry and transport limits for the workbench's local tools."""

import json
from dataclasses import dataclass
from typing import Callable, Literal
from uuid import uuid4

from agent.workbench_context import WorkbenchContext

CARD_BYTES = 48 * 1024
PROJECTION_BYTES = 8 * 1024


@dataclass(frozen=True)
class ToolOutcome:
    status: Literal["ok", "unavailable", "error"]
    data: dict | None = None
    model_data: dict | None = None
    error: dict | None = None


def encode_json(value) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def tool_failure(code, message, *, unavailable=False, retryable=False):
    return ToolOutcome(
        status="unavailable" if unavailable else "error",
        error={"code": code, "message": message, "retryable": retryable},
    )


@dataclass(frozen=True)
class LocalTool:
    name: str
    description: str
    parameters: dict
    execute: Callable[[WorkbenchContext, object], ToolOutcome]

    def definition(self) -> dict:
        return {
            "type": "function",
            "name": self.name,
            "description": self.description,
            "parameters": self.parameters,
        }


@dataclass(frozen=True)
class ToolCall:
    tool_id: str
    tool: str
    turn_id: str
    call_id: str
    outcome: ToolOutcome

    @classmethod
    def from_action(cls, action, outcome, *, tool_id=None):
        return cls(
            tool_id or uuid4().hex, action.name, action.turn_id, action.call_id, outcome
        )

    def browser_card(self) -> dict:
        return {
            "tool": self.tool,
            "tool_id": self.tool_id,
            "status": self.outcome.status,
            "data": self.outcome.data,
            "error": self.outcome.error,
        }

    def upstream_event(self) -> dict:
        event = {
            "type": "agent.session.input.tool_result",
            "turn_id": self.turn_id,
            "call_id": self.call_id,
            "success": self.outcome.status == "ok",
        }
        if self.outcome.status == "ok":
            event["output"] = encode_json(self.outcome.model_data)
        else:
            event["error"] = self.outcome.error["code"]
        return event


def execute_bounded(
    tool: LocalTool, context: WorkbenchContext, arguments: object
) -> ToolOutcome:
    try:
        outcome = tool.execute(context, arguments)
        card = {"status": outcome.status, "data": outcome.data, "error": outcome.error}
        if (
            len(encode_json(card).encode("utf-8")) > CARD_BYTES
            or len(encode_json(outcome.model_data).encode("utf-8")) > PROJECTION_BYTES
        ):
            return tool_failure(
                "RESULT_TOO_LARGE", "The tool result exceeds its size limit."
            )
        return outcome
    except Exception:
        return tool_failure("TOOL_ERROR", "The workbench tool could not finish.")
