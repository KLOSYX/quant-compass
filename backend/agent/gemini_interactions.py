"""Pinned Developer API transport and validated interaction snapshots."""

from dataclasses import dataclass, field
import json
from types import SimpleNamespace

from google import genai

from agent.turn import BridgeError, ManagedSession

HOST = "https://generativelanguage.googleapis.com"


def open_interactions(config, *, transport=None):
    options = {"trust_env": False}
    if transport is not None:
        options["transport"] = transport
    client = genai.Client(
        vertexai=False,
        api_key=config.api_key,
        http_options={
            "base_url": HOST,
            "api_version": "v1beta",
            "timeout": 90000,
            "client_args": options,
            "async_client_args": options,
        },
    )
    # In 2.8.0 retry_options.attempts=0 still replays an ambiguous POST.
    resource = client.aio.interactions._client.with_options(max_retries=0).interactions
    return client, resource


def invalid():
    return BridgeError(
        "UPSTREAM_ERROR", "The interaction evidence could not be verified."
    )


@dataclass
class Node:
    id: str
    parent: str | None
    cursor: str | None = None
    seen_events: set = field(default_factory=set)
    model_steps: set = field(default_factory=set)
    positions: dict = field(default_factory=dict)
    signatures: dict = field(default_factory=dict)
    submitted_calls: set = field(default_factory=set)
    deleted: bool = False

    def check(self, obj):
        parent = getattr(obj, "previous_interaction_id", None)
        if obj.id != self.id or (parent is not None and parent != self.parent):
            raise invalid()
        if obj.status in {"completed", "requires_action"} and not isinstance(
            obj.steps, list
        ):
            raise invalid()

    def position(self, turn, index):
        if type(index) is not int or index < 0:
            raise invalid()
        if index not in self.positions:
            self.positions[index] = len(turn.item_indices)
            turn.item_indices[(self.id, index)] = self.positions[index]
        return self.positions[index]

    def snapshot(self, turn, saved):
        self.check(saved)
        for index, step in enumerate(saved.steps or []):
            if step.type == "model_output":
                self.model_steps.add(index)
                text = "".join(
                    part.text for part in step.content or [] if part.type == "text"
                )
                turn.publish_text(self.position(turn, index), 0, text, replace=True)

    def event(self, turn, event, *, append):
        cursor = getattr(event, "event_id", None)
        if cursor and cursor in self.seen_events:
            return
        kind = event.event_type
        if kind in {"interaction.created", "interaction.completed"}:
            self.check(event.interaction)
        elif kind == "step.start":
            if event.step.type == "model_output":
                self.model_steps.add(event.index)
            else:
                self.model_steps.discard(event.index)
        elif kind == "step.stop":
            self.model_steps.discard(event.index)
        elif (
            kind == "step.delta"
            and append
            and event.index in self.model_steps
            and event.delta.type == "text"
        ):
            turn.publish_text(
                self.position(turn, event.index), 0, event.delta.text, replace=False
            )
        if cursor:
            self.cursor = cursor
            self.seen_events.add(cursor)

    def actions(self, saved):
        steps = saved.steps or []
        answered = {s.call_id for s in steps if s.type == "function_result"}
        batch = {}
        for step in steps:
            if step.type != "function_call":
                continue
            if (
                not isinstance(step.id, str)
                or not step.id
                or not isinstance(step.name, str)
                or not step.name
                or not isinstance(step.arguments, dict)
            ):
                raise invalid()
            signature = (
                step.name,
                json.dumps(step.arguments, sort_keys=True, allow_nan=False),
            )
            if self.signatures.setdefault(step.id, signature) != signature:
                raise invalid()
            if step.id not in answered and step.id not in self.submitted_calls:
                batch[step.id] = SimpleNamespace(
                    turn_id=self.id,
                    call_id=step.id,
                    name=step.name,
                    arguments=step.arguments,
                )
        return list(batch.values())


@dataclass
class GeminiSession(ManagedSession):
    provider: str = "gemini"
    nodes: dict[str, Node] = field(default_factory=dict, repr=False)
