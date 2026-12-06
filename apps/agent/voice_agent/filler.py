"""Bounded, same-voice reactions and legacy hold audio cached only in memory."""
from __future__ import annotations

import asyncio
import contextlib
import uuid

from .speech import Waveform

FILLER_TEXT = 'One moment.'
FILLER_PHRASE_ID = 0xFFFFFFFF
ACKNOWLEDGMENTS = {'clarification': 'Ah, right.', 'detail': 'Got it.', 'situation': 'I see.'}


class FillerCache:
    def __init__(self, speech):
        self.speech = speech
        self.wave: Waveform | None = None
        self.task: asyncio.Task | None = None
        self.acknowledgments: dict[str, Waveform] = {}
        self.ack_task: asyncio.Task | None = None

    def start_acknowledgments(self) -> None:
        if self.ack_task is None or self.ack_task.cancelled():
            self.ack_task = asyncio.create_task(self._prepare_acknowledgments())

    async def _prepare_acknowledgments(self) -> None:
        for choice, text in ACKNOWLEDGMENTS.items():
            try:
                wave = await self.speech.synthesize(text, f'ack-warm-{uuid.uuid4().hex}')
                if wave.sample_rate == 24000 and wave.pcm and len(wave.pcm) % 2 == 0 and len(wave.pcm) <= 72000:
                    self.acknowledgments[choice] = wave
            except asyncio.CancelledError:
                raise
            except Exception:
                continue  # Optional reactions must never prevent a real answer.

    def start(self) -> None:
        if self.wave is None and (self.task is None or self.task.cancelled()):
            self.task = asyncio.create_task(self._prepare())

    async def _prepare(self) -> None:
        try:
            wave = await self.speech.synthesize(FILLER_TEXT, f'filler-warm-{uuid.uuid4().hex}')
            # Optional filler must remain brief, bounded and valid PCM16.
            if (wave.sample_rate == 24000 and wave.pcm and len(wave.pcm) % 2 == 0
                    and len(wave.pcm) <= 24000 * 2 * 1.5):
                self.wave = wave
        except asyncio.CancelledError:
            raise
        except Exception:
            # Optional warmup failure must never fail a substantive reply.
            self.wave = None

    def cancel_pending(self) -> None:
        if self.task and not self.task.done():
            self.task.cancel()
        if self.ack_task and not self.ack_task.done():
            self.ack_task.cancel()

    async def close(self) -> None:
        self.cancel_pending()
        if self.task:
            with contextlib.suppress(asyncio.CancelledError):
                await self.task
        if self.ack_task:
            with contextlib.suppress(asyncio.CancelledError):
                await self.ack_task
