"""Build the two chat messages sent to the model for one question and one metadata condition.

The system message is the fixed instruction template. The user message contains the
condition's metadata snapshot (canonical JSON) followed by the question text. No question
ID, complexity label, condition name, or reference SQL ever enters the prompt.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from ..files import canonical_json, sha256_bytes

SNAPSHOT_SECTIONS = {"technical_schema", "descriptions", "business_context"}


class PromptError(ValueError):
    pass


@dataclass(frozen=True)
class Message:
    role: str
    content: str


@dataclass(frozen=True)
class Prompt:
    messages: tuple[Message, ...]
    prompt_sha256: str
    template_sha256: str
    snapshot_sha256: str

    def chat_messages(self) -> list[dict]:
        return [{"role": m.role, "content": m.content} for m in self.messages]


def build_prompt(question: str, snapshot_payload: dict, snapshot_sha256: str, template_path: Path) -> Prompt:
    if set(snapshot_payload) != SNAPSHOT_SECTIONS:
        raise PromptError("A snapshot may only contain technical_schema, descriptions, and business_context")
    if len(question) < 10:
        raise PromptError("Question text is missing")
    serialized = canonical_json(snapshot_payload)
    if sha256_bytes(serialized) != snapshot_sha256:
        raise PromptError("Snapshot content does not match its hash")
    template = template_path.read_bytes()
    messages = (
        Message("system", template.decode("utf-8")),
        Message("user", "METADATA CONTEXT\n" + serialized.decode("utf-8") + "\nUSER QUESTION\n" + question
                + "\n\nOUTPUT RULES\nReturn one read-only MySQL SQL query only."),
    )
    encoded = [{"role": m.role, "content": m.content} for m in messages]
    return Prompt(messages, sha256_bytes(canonical_json(encoded)), sha256_bytes(template), snapshot_sha256)
