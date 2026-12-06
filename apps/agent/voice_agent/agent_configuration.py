"""Bounded operator-authored business knowledge and conversation preferences."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

DEFAULT_SYSTEM_PROMPT = (
    "Represent the configured business with a warm, natural voice. "
    "Answer the caller's question directly using the business documents. "
    "Keep replies brief and useful, and ask at most one relevant follow-up question. "
    "When information is missing, say so plainly instead of guessing."
)

MAX_DOCUMENTS = 8
MAX_DOCUMENT_CHARACTERS = 10000

# Voices offered for the GPT-Live engine. The Qwen pipeline keeps its
# language-matched voice; the panel says so instead of implying a change.
LIVE_VOICES = ("marin", "cedar", "coral", "sage", "verse")

Manner = Literal["brief", "friendly", "detailed"]
ReplyTiming = Literal["patient", "balanced", "quick"]

# Operator-facing manner choices become plain style preferences. "friendly" is
# the neutral default and adds nothing, so the operator's own text stays exact.
MANNER_INSTRUCTIONS: dict[str, str] = {
    "brief": "Style: answer in one short sentence whenever possible, then stop. Skip small talk.",
    "friendly": "",
    "detailed": "Style: give a fuller explanation of up to four sentences when the caller needs detail.",
}

# End-of-turn silence offsets from the server's configured VAD stop value.
REPLY_TIMING_OFFSETS: dict[str, float] = {"patient": 0.3, "balanced": 0.0, "quick": -0.2}


def reply_timing_seconds(choice: str, balanced: float) -> float:
    """Bounded VAD stop seconds; 'balanced' keeps the server default."""
    return round(min(2.0, max(0.2, balanced + REPLY_TIMING_OFFSETS.get(choice, 0.0))), 2)


class BusinessDocument(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=160)
    text: str = Field(min_length=1, max_length=MAX_DOCUMENT_CHARACTERS)
    updated_at: str | None = Field(default=None, max_length=40)

    @model_validator(mode="after")
    def plain_text(self):
        if any(ord(char) < 32 and char not in "\n\r\t" for char in self.title + self.text):
            raise ValueError("Documents must contain readable text, not binary files")
        return self


class AgentConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    revision: int = Field(default=0, ge=0)
    business_name: str = Field(default="Your business", min_length=1, max_length=160)
    opening_hours: str = Field(default="", max_length=300)
    language: Literal["fa", "en"] = "fa"
    manner: Manner = "friendly"
    reply_timing: ReplyTiming = "balanced"
    voice: str = Field(default="marin", max_length=40)
    system_prompt: str = Field(default=DEFAULT_SYSTEM_PROMPT, min_length=1, max_length=3000)
    documents: list[BusinessDocument] = Field(default_factory=list, max_length=MAX_DOCUMENTS)

    @model_validator(mode="after")
    def bounded_knowledge(self):
        if sum(len(doc.text) for doc in self.documents) > MAX_DOCUMENT_CHARACTERS:
            raise ValueError("Business documents must total at most 10,000 characters")
        if self.voice not in LIVE_VOICES:
            raise ValueError(f"Voice must be one of: {', '.join(LIVE_VOICES)}")
        if any(ord(char) < 32 and char not in "\n\r\t" for char in self.opening_hours):
            raise ValueError("Opening hours must be readable text")
        return self

    @property
    def has_operator_knowledge(self) -> bool:
        return bool(self.documents or self.opening_hours)

    def conversation_preferences(self) -> str:
        """The operator's instructions plus the chosen manner, as preferences only."""
        style = MANNER_INSTRUCTIONS.get(self.manner, "")
        return self.system_prompt + ("\n" + style if style else "")

    def content(self) -> dict:
        """Comparable content without the revision counter or edit timestamps."""
        data = self.model_dump(exclude={"revision"})
        data["documents"] = [{"title": d["title"], "text": d["text"]} for d in data["documents"]]
        return data
