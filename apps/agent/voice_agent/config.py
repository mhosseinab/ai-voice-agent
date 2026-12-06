"""Validated application configuration. Secrets never enter ``safe_config``."""

from __future__ import annotations

import json
import secrets
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="VOICE_", env_file=".env", extra="ignore", populate_by_name=True
    )

    mode: Literal["demo", "live"] = "demo"
    voice_provider: Literal["pipeline", "gpt_live"] = "pipeline"
    language: Literal["en", "fa"] = "en"
    system_prompt: str = ""
    openai_api_key: str = Field(default="", repr=False, validation_alias=AliasChoices("VOICE_OPENAI_API_KEY", "OPENAI_API_KEY"))
    live_model: Literal["gpt-live-1.1", "gpt-live-1"] = "gpt-live-1.1"
    live_voice: str = Field(default="marin", min_length=1, max_length=128)
    live_minute_usd: float = Field(default=.05, ge=0, allow_inf_nan=False)
    database_path: str = str(ROOT / "runtime" / "cadence.sqlite3")
    business_path: str = str(ROOT / "data" / "business.json")
    operator_token: str = Field(default="", repr=False)
    session_secret: str = Field(default_factory=lambda: secrets.token_urlsafe(48), repr=False)
    allowed_origins: Annotated[list[str], NoDecode] = [
        "http://localhost:8000", "http://127.0.0.1:8000",
        "http://localhost:5173", "http://127.0.0.1:5173",
    ]
    speech_worker_url: str = "http://127.0.0.1:8001"
    speech_worker_token: str = Field(default="", repr=False)
    gemini_api_key: str = Field(
        default="", repr=False,
        validation_alias=AliasChoices("VOICE_GEMINI_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY"),
    )
    conversation_provider: Literal["qwen", "gemini"] = "qwen"
    qwen_workspace_id: str = Field(default="", pattern=r"^(?:(?:ws|llm)-[a-zA-Z0-9-]{1,64})?$")
    qwen_api_key: str = Field(default="", repr=False, validation_alias=AliasChoices("VOICE_QWEN_API_KEY", "DASHSCOPE_API_KEY"))
    qwen_model: str = "qwen3.8-flash"
    qwen_inference_scope: Literal["eu", "global"] = "eu"
    qwen_eu_scope_confirmed: bool = False
    speech_provider: Literal["worker", "qwen"] = "worker"
    qwen_speech_workspace_id: str = Field(default="", pattern=r"^(?:(?:ws|llm)-[a-zA-Z0-9-]{1,64})?$")
    qwen_speech_api_key: str = Field(default="", repr=False)
    qwen_asr_model: str = "qwen-audio-3.1-asr-flash-streaming"
    qwen_tts_model: str = "qwen-audio-3.1-tts-flash"
    qwen_tts_voice: str = "Emily_v3.1"
    qwen_decision_model: str = "decision-model"
    conversation_model: str = "gemini-3.5-flash-lite"
    decision_model: str = "gemini-decision-1"
    decision_deadline_seconds: float = Field(default=1.2, ge=0.05, le=10, allow_inf_nan=False)
    decision_adaptation: bool = False
    max_session_seconds: int = Field(default=1800, ge=30, le=7200)
    max_utterance_seconds: int = Field(default=30, ge=2, le=60)
    max_session_cost_usd: float = Field(default=5.0, gt=0, allow_inf_nan=False)
    max_project_cost_usd: float = Field(default=400.0, gt=0, allow_inf_nan=False)
    gpu_hourly_usd: float = Field(default=0.89, ge=0, allow_inf_nan=False)
    input_million_usd: float = Field(default=0.30, ge=0, allow_inf_nan=False)
    output_million_usd: float = Field(default=2.50, ge=0, allow_inf_nan=False)
    decision_million_usd: float = Field(default=0.10, ge=0, allow_inf_nan=False)
    vad_start_seconds: float = Field(default=0.16, ge=0.08, le=1, allow_inf_nan=False)
    vad_stop_seconds: float = Field(default=0.6, ge=0.2, le=2, allow_inf_nan=False)
    unfinished_turn_wait_seconds: float = Field(default=0.8, ge=0, le=2, allow_inf_nan=False)
    context_aware_turn_taking: bool = True
    audio_turn_observation: bool = False
    interruption_decision_seconds: float = Field(default=1.2, ge=0.4, le=2, allow_inf_nan=False)
    turn_decision_deadline_seconds: float = Field(default=1.2, ge=0.1, le=2, allow_inf_nan=False)
    response_filler_enabled: bool = False
    response_acknowledgments_enabled: bool = True
    response_acknowledgment_delay_seconds: float = Field(default=1.0, ge=0.2, le=3, allow_inf_nan=False)
    response_acknowledgment_cooldown_seconds: float = Field(default=45, ge=10, le=120, allow_inf_nan=False)
    response_filler_delay_seconds: float = Field(default=0.7, ge=0.2, le=3, allow_inf_nan=False)
    response_filler_cooldown_seconds: float = Field(default=20, ge=0, le=120, allow_inf_nan=False)
    twilio_account_sid: str = Field(default="", repr=False)
    twilio_auth_token: str = Field(default="", repr=False)
    twilio_number: str = ""
    twilio_allowed_numbers: Annotated[list[str], NoDecode] = []
    telephony_enabled: bool = False
    phone_minute_usd: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    public_base_url: str = ""
    credential_ttl_seconds: int = Field(default=900, ge=30, le=7200)

    @property
    def qwen_base_url(self) -> str:
        if not self.qwen_workspace_id:
            raise ValueError("Configure the Frankfurt Qwen workspace ID")
        return f"https://{self.qwen_workspace_id}.eu-central-1.maas.aliyuncs.com/compatible-mode/v1"

    @property
    def conversation_configured(self) -> bool:
        if self.conversation_provider == "qwen":
            scope_confirmed = self.qwen_inference_scope == "global" or self.qwen_eu_scope_confirmed
            return bool(self.qwen_api_key and self.qwen_workspace_id and scope_confirmed)
        return bool(self.gemini_api_key)

    @property
    def qwen_speech_configured(self) -> bool:
        return bool(self.qwen_speech_api_key and self.qwen_speech_workspace_id)

    @property
    def qwen_speech_base_url(self) -> str:
        if not self.qwen_speech_workspace_id:
            raise ValueError("Configure the Singapore Qwen workspace ID")
        return f"https://{self.qwen_speech_workspace_id}.ap-southeast-1.maas.aliyuncs.com/api/v1"

    @property
    def qwen_speech_ws_url(self) -> str:
        return self.qwen_speech_base_url.replace("https://", "wss://").removesuffix("/api/v1") + "/api-ws/v1/inference"

    @field_validator("allowed_origins", "twilio_allowed_numbers", mode="before")
    @classmethod
    def parse_list(cls, value: object) -> object:
        if isinstance(value, str):
            value = value.strip()
            return json.loads(value) if value.startswith("[") else [s.strip() for s in value.split(",") if s.strip()]
        return value

    @field_validator("allowed_origins")
    @classmethod
    def exact_origins(cls, values: list[str]) -> list[str]:
        result = []
        for origin in values:
            parsed = urlsplit(origin)
            if (
                parsed.scheme not in {"http", "https"} or not parsed.hostname
                or parsed.username or parsed.password or parsed.path not in {"", "/"}
                or parsed.query or parsed.fragment or "*" in origin
            ):
                raise ValueError("Origins must be exact http(s) origins without wildcards, credentials, or paths")
            # Accessing .port validates malformed/out-of-range ports.
            _ = parsed.port
            result.append(origin.rstrip("/"))
        return list(dict.fromkeys(result))

    @field_validator("session_secret")
    @classmethod
    def strong_signing_secret(cls, value: str) -> str:
        if len(value.encode()) < 32:
            raise ValueError("VOICE_SESSION_SECRET must contain at least 32 bytes")
        return value

    @field_validator("speech_worker_url")
    @classmethod
    def worker_url(cls, value: str) -> str:
        parsed = urlsplit(value)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError("Speech worker URL must be an HTTP(S) URL without embedded credentials")
        return value.rstrip("/")

    def safe_config(self) -> dict:
        """Allowlist rather than blacklist: new settings are private by default."""
        fields = (
            "mode", "conversation_model", "decision_model", "decision_deadline_seconds",
            "voice_provider", "live_model", "live_voice", "live_minute_usd",
            "language",
            "conversation_provider", "qwen_eu_scope_confirmed", "qwen_inference_scope", "speech_provider",
            "decision_adaptation", "max_session_seconds", "max_utterance_seconds",
            "max_session_cost_usd", "max_project_cost_usd", "gpu_hourly_usd",
            "input_million_usd", "output_million_usd", "decision_million_usd",
            "vad_start_seconds", "vad_stop_seconds",
            "unfinished_turn_wait_seconds",
            "context_aware_turn_taking", "interruption_decision_seconds",
            "audio_turn_observation",
            "turn_decision_deadline_seconds",
            "response_filler_enabled", "response_filler_delay_seconds", "response_filler_cooldown_seconds",
            "response_acknowledgments_enabled", "response_acknowledgment_delay_seconds", "response_acknowledgment_cooldown_seconds",
            "telephony_enabled", "phone_minute_usd",
        )
        return {
            **{name: getattr(self, name) for name in fields},
            "conversation_model": self.qwen_model if self.conversation_provider == "qwen" else self.conversation_model,
            "conversation_region": "eu-central-1" if self.conversation_provider == "qwen" else "provider_default",
            "protocol_version": 1,
            "prompt_version": "conversation-v3",
            "question_set_version": ("business-transcript-v2" if self.response_acknowledgments_enabled else "business-transcript-v1") if self.speech_provider == "qwen" else "delivery-v1",
            "asr_model": self.qwen_asr_model if self.speech_provider == "qwen" else "large-v3-turbo",
            "tts_model": self.qwen_tts_model if self.speech_provider == "qwen" else "ResembleAI/chatterbox-turbo",
            "speech_region": "ap-southeast-1" if self.speech_provider == "qwen" else "worker_host",
            "decision_model": self.qwen_decision_model if self.speech_provider == "qwen" else self.decision_model,
            "decision_region": "ap-southeast-1" if self.speech_provider == "qwen" else "provider_default",
            "recording_enabled": False,
        }
