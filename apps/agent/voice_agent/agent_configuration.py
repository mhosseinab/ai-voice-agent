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


class BusinessDocument(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=160)
    text: str = Field(min_length=1, max_length=10000)

    @model_validator(mode="after")
    def plain_text(self):
        if any(ord(char) < 32 and char not in "\n\r\t" for char in self.title + self.text):
            raise ValueError("Documents must contain readable text, not binary files")
        return self


class AgentConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    revision: int = Field(default=0, ge=0)
    business_name: str = Field(default="Your business", min_length=1, max_length=160)
    language: Literal["fa", "en"] = "fa"
    system_prompt: str = Field(default=DEFAULT_SYSTEM_PROMPT, min_length=1, max_length=3000)
    documents: list[BusinessDocument] = Field(default_factory=list, max_length=8)

    @model_validator(mode="after")
    def bounded_knowledge(self):
        if sum(len(doc.text) for doc in self.documents) > 10000:
            raise ValueError("Business documents must total at most 10,000 characters")
        return self
