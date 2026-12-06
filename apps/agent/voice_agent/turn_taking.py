"""Conversation evidence supplied to the native Singapore decision model."""
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class TurnContext:
    agent_speaking: bool
    awaiting_answer: bool
    callback_pending: bool
    assistant_text: str = ''
    readback_complete: bool = False


def decision_text_key(text: str, phase: str) -> str:
    """Match only ASR formatting changes, preserving overlap question intent."""
    terminal = " .!?…\t\n" if phase == "endpoint" else " .\t\n"
    return text.strip().rstrip(terminal).casefold()
