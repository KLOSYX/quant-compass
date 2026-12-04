"""Pinned Developer API transport and validated interaction snapshots."""

from copy import deepcopy
from dataclasses import dataclass, field
import json
from types import SimpleNamespace

from google import genai

from agent.turn import BridgeError, ManagedSession

HOST = "https://generativelanguage.googleapis.com"


def gemini_tool_definition(tool):
    definition = tool.definition()
    if tool.name != "simulate_what_if":
        return definition

    # Google checks each required name against the properties of that subschema.
    parameters = deepcopy(definition["parameters"])
    overrides = parameters["properties"]["overrides"]
    budget_conflict = overrides["not"]
    budget_conflict.update(
        type="object",
        properties={
            key: overrides["properties"][key] for key in budget_conflict["required"]
        },
    )
    limits = overrides["properties"]["investment_limits"]
    item = limits["items"]
    alternatives = item.pop("anyOf")
    limits["items"] = {
        "anyOf": [
            {**item, "required": [*item["required"], *alternative["required"]]}
            for alternative in alternatives
        ]
    }
    return {**definition, "parameters": parameters}


def open_interactions(config, *, transport=None):
    options = {"trust_env": bool(getattr(config, "use_system_proxy", False))}
    if transport is not None:
        options["transport"] = transport
    base_url = (getattr(config, "base_url", None) or HOST).rstrip("/")
    client = genai.Client(
        vertexai=False,
        api_key=config.api_key,
        http_options={
            "base_url": base_url,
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
    output_offset: int | None = None
    signatures: dict = field(default_factory=dict)
    submitted_calls: set = field(default_factory=set)
    deleted: bool = False

    def check(self, obj, *, allow_omitted_steps=False):
        if obj.id != self.id or (
            "previous_interaction_id" in obj.model_fields_set
            and obj.previous_interaction_id != self.parent
        ):
            raise invalid()
        if allow_omitted_steps and "steps" not in obj.model_fields_set:
            return
        if obj.status in {"completed", "requires_action"} and not isinstance(
            obj.steps, list
        ):
            raise invalid()

    def position(self, turn, index):
        if type(index) is not int or index < 0:
            raise invalid()
        if index not in self.positions:
            # A child starts after its parent's finalized steps. Keep gaps for
            # earlier steps that may only arrive in the authoritative snapshot.
            if self.output_offset is None:
                self.output_offset = max(turn.item_indices.values(), default=-1) + 1
            position = self.output_offset + index
            if position > 2**53 - 1:  # SSE coordinates must be exact in JavaScript.
                raise invalid()
            self.positions[index] = position
            turn.item_indices[(self.id, index)] = position
        return self.positions[index]

    def replace_texts(self, turn, texts):
        # Apply withdrawals and shrinking replacements first, so the byte limit
        # applies to the confirmed snapshot even when text moves between steps.
        updates = []
        for index in texts:
            self.position(turn, index)
        for index, position in self.positions.items():
            previous = turn.parts.get((position, 0), ("", ""))[1]
            text = texts.get(index, "")
            if previous != text:
                delta = len(text.encode("utf-8")) - len(previous.encode("utf-8"))
                updates.append((delta, position, text))
        for _, position, text in sorted(updates):
            turn.publish_text(position, 0, text, replace=True)

    def snapshot(self, turn, saved):
        self.check(saved)
        if saved.steps is None:
            return
        texts = {
            index: "".join(
                part.text for part in step.content or [] if part.type == "text"
            )
            for index, step in enumerate(saved.steps)
            if step.type == "model_output"
        }
        self.model_steps = set(texts)
        self.replace_texts(turn, texts)

    def event(self, turn, event, *, append):
        cursor = getattr(event, "event_id", None)
        if cursor and cursor in self.seen_events:
            return
        kind = event.event_type
        if kind in {"interaction.created", "interaction.completed"}:
            # A completion notification can omit steps. The stream reader
            # closes the stream and fetches a full snapshot of this bound ID.
            self.check(
                event.interaction, allow_omitted_steps=kind == "interaction.completed"
            )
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
