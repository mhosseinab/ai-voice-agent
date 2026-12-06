from __future__ import annotations

from pydantic import AliasChoices, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class WorkerSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="VOICE_", extra="ignore")

    speech_worker_token: SecretStr = SecretStr("")
    gemini_api_key: SecretStr = Field(default=SecretStr(""), validation_alias=AliasChoices("GEMINI_API_KEY", "VOICE_GEMINI_API_KEY"))
    decision_model: str = "gemini-decision-1"
    decision_deadline_seconds: float = Field(default=1.2, ge=0.1, le=10)
    model_cache: str = "/models"
    asr_model: str = "mobiuslabsgmbh/faster-whisper-large-v3-turbo"
    asr_revision: str = "0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf"
    tts_model: str = "ResembleAI/chatterbox-turbo"
    tts_revision: str = "749d1c1a46eb10492095d68fbcf55691ccf137cd"
    asr_compute_type: str = "int8_float16"
    reference_voice_path: str | None = None
    max_utterance_seconds: int = Field(default=30, ge=1, le=60)
    max_queued_jobs: int = Field(default=2, ge=1, le=4)
    speech_max_phrase_chars: int = Field(default=400, ge=50, le=800)
    hf_offline: bool = False

    @property
    def token(self) -> str:
        return self.speech_worker_token.get_secret_value()
