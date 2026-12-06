"""The two narrow, typed business operations for this MVP."""

from __future__ import annotations

import json
import re
import uuid
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator, model_validator

from .store import Store


class CallbackArguments(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=100)
    contact: str = Field(min_length=5, max_length=254)
    reason: str = Field(min_length=3, max_length=1000)
    confirmed: StrictBool

    @field_validator("name", "contact", "reason")
    @classmethod
    def no_control_characters(cls, value: str) -> str:
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
            raise ValueError("Callback details cannot contain control characters")
        return value

    @field_validator("contact")
    @classmethod
    def contact_format(cls, value: str) -> str:
        if "@" in value:
            if not re.fullmatch(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?\.[A-Za-z]{2,63}", value):
                raise ValueError("Provide a complete email address or a phone number with country code")
            local, domain = value.rsplit("@", 1)
            if len(local) > 64 or ".." in value or local.startswith(".") or local.endswith("."):
                raise ValueError("Email address is invalid")
            return local + "@" + domain.lower()
        number = re.sub(r"[ ()-]", "", value)
        if not re.fullmatch(r"\+[1-9][0-9]{6,14}", number):
            raise ValueError("Phone number needs an explicit country code, for example +43123456789")
        return number

    @model_validator(mode="after")
    def require_confirmation(self) -> "CallbackArguments":
        if self.confirmed is not True:
            raise ValueError("Ask the caller to confirm the name, contact and reason before creating a callback")
        return self


class BusinessTools:
    def __init__(self, store: Store, business_path: str | Path):
        self.store = store
        self.business_path = Path(business_path)
        with self.business_path.open(encoding="utf-8") as handle:
            self.info = json.load(handle)
        if not isinstance(self.info, dict) or not isinstance(self.info.get("name"), str):
            raise ValueError("Business JSON must be an object with a name")

    def get_business_info(self, topic: str) -> dict:
        if not isinstance(topic, str) or not 1 <= len(topic.strip()) <= 100:
            raise ValueError("Topic must be 1–100 characters")
        normalized = re.sub(r"[^\w]+", "_", topic.strip().lower().replace("ي", "ی").replace("ك", "ک")).strip("_")
        aliases = {
            "opening_hours": "hours", "business_hours": "hours", "opening": "hours",
            "hour": "hours", "service": "services", "offerings": "services",
            "faq": "faqs", "frequently_asked_questions": "faqs", "contact_details": "contact",
            "location": "contact", "address": "contact", "phone": "contact",
            "about": "description", "callback_policy": "callback", "callback_request": "callback",
            "prices": "pricing", "price": "pricing", "cost": "pricing",
            "خدمات": "services", "ساعات_کاری": "hours", "ساعت_کاری": "hours",
            "قیمت": "pricing", "قیمت_ها": "pricing", "تعرفه": "pricing",
            "تماس": "contact", "آدرس": "contact", "نشانی": "contact", "معرفی": "description",
        }
        normalized = aliases.get(normalized, normalized)
        topics = [k for k in self.info if k not in {"sample_data", "schema_version"}]
        if normalized == "overview":
            return {"known": True, "business": self.info["name"], "topic": "overview",
                    "information": json.loads(json.dumps(self.info)), "source": str(self.business_path),
                    "sample_data": self.info.get("sample_data", False)}
        if normalized in self.info and normalized in topics:
            return {"known": True, "business": self.info["name"], "topic": normalized, "information": self.info[normalized], "sample_data": self.info.get("sample_data", False)}
        faqs = self.info.get("faqs", {})
        if isinstance(faqs, dict) and normalized in faqs:
            return {"known": True, "business": self.info["name"], "topic": normalized, "information": faqs[normalized], "sample_data": self.info.get("sample_data", False)}
        answer = self._taught_answer(topic)
        if answer is not None:
            return {"known": True, "business": self.info["name"], "topic": topic, "information": answer["answer"],
                    "source": answer["title"], "sample_data": self.info.get("sample_data", False)}
        return {"known": False, "business": self.info["name"], "topic": topic, "information": None, "available_topics": topics, "message": "The approved information does not answer this topic. Say what is missing and offer a callback."}

    @staticmethod
    def _question_key(text: str) -> str:
        return " ".join(re.sub(r"[^\w\s]", " ", text.lower().replace("ي", "ی").replace("ك", "ک")).split())

    def _taught_answer(self, topic: str) -> dict | None:
        """Exact match of an operator-taught 'Q: … / A: …' pair; partial matches are never treated as known."""
        key = self._question_key(topic)
        for document in self.info.get("documents") or []:
            text = document.get("text", "") if isinstance(document, dict) else ""
            for match in re.finditer(r"^Q:[ \t]*(.+?)[ \t]*\n[ \t]*A:[ \t]*(.+?)(?=\n\s*\n|\n[ \t]*Q:|\Z)", text, re.M | re.S):
                if self._question_key(match.group(1)) == key and match.group(2).strip():
                    return {"answer": match.group(2).strip(), "title": document.get("title", "")}
        return None

    def create_callback_request(self, session_id: str, name: str, contact: str, reason: str, idempotency_key: str, confirmed: bool) -> dict:
        args = CallbackArguments(name=name, contact=contact, reason=reason, confirmed=confirmed)
        request = {
            "request_id": f"CB-{uuid.uuid4().hex[:12].upper()}",
            "status": "saved", "name": args.name, "contact": args.contact, "reason": args.reason,
        }
        row, created = self.store.create_completed_tool_run(
            session_id, "create_callback_request", args.model_dump(), idempotency_key, request,
        )
        if row["status"] != "succeeded" or not isinstance(row["result"], dict):
            # Never turn an unknown/failed previous outcome into a successful one.
            raise ValueError("The earlier callback attempt was not confirmed. Do not announce it as saved.")
        return {**row["result"], "tool_run_id": row["id"], "reused": not created}
