"""Cadence v1 PCM framing; ordering is enforced by each session/receiver."""

from __future__ import annotations

import struct
from dataclasses import dataclass

PROTOCOL_VERSION = 1
MAGIC = b"CVAI"
HEADER = struct.Struct("!4sBBHIIIII")
HEADER_SIZE = HEADER.size
MAX_PACKET_BYTES = 16 * 1024
CALLER_AUDIO = 1
ASSISTANT_AUDIO = 2
PHRASE_FINAL = 1


class ProtocolError(ValueError):
    """Untrusted binary frame violates the fixed v1 contract."""


@dataclass(frozen=True, slots=True)
class AudioPacket:
    kind: int
    generation: int
    phrase: int
    sequence: int
    sample_offset: int
    sample_rate: int
    pcm: bytes
    flags: int = 0


def _validate(packet: AudioPacket) -> None:
    if type(packet.kind) is not int or packet.kind not in {CALLER_AUDIO, ASSISTANT_AUDIO}:
        raise ProtocolError("Unknown audio frame kind")
    for value in (packet.generation, packet.phrase, packet.sequence, packet.sample_offset, packet.sample_rate):
        if type(value) is not int or not 0 <= value <= 0xFFFFFFFF:
            raise ProtocolError("Header values must be unsigned 32-bit integers")
    if type(packet.flags) is not int or packet.flags not in {0, PHRASE_FINAL}:
        raise ProtocolError("Unsupported frame flags")
    if not isinstance(packet.pcm, bytes) or not packet.pcm or len(packet.pcm) % 2:
        raise ProtocolError("Audio payload must contain complete PCM16 samples")
    if len(packet.pcm) + HEADER_SIZE > MAX_PACKET_BYTES:
        raise ProtocolError("Audio frame exceeds size limit")
    if not 8000 <= packet.sample_rate <= 96000:
        raise ProtocolError("Unsupported PCM sample rate")
    if packet.kind == CALLER_AUDIO and (packet.sample_rate != 16000 or packet.phrase != 0):
        raise ProtocolError("Caller audio must be 16 kHz with phrase zero")
    if packet.sample_offset + len(packet.pcm) // 2 > 0xFFFFFFFF:
        raise ProtocolError("Sample offset overflows protocol range")


def pack_audio(packet: AudioPacket) -> bytes:
    _validate(packet)
    return HEADER.pack(
        MAGIC, PROTOCOL_VERSION, packet.kind, packet.flags,
        packet.generation, packet.phrase, packet.sequence, packet.sample_offset, packet.sample_rate,
    ) + packet.pcm


def unpack_audio(data: bytes) -> AudioPacket:
    if not isinstance(data, bytes) or len(data) < HEADER_SIZE + 2 or len(data) > MAX_PACKET_BYTES:
        raise ProtocolError("Invalid audio frame length")
    magic, version, kind, flags, generation, phrase, sequence, offset, rate = HEADER.unpack_from(data)
    if magic != MAGIC or version != PROTOCOL_VERSION:
        raise ProtocolError("Unsupported audio protocol")
    packet = AudioPacket(kind, generation, phrase, sequence, offset, rate, data[HEADER_SIZE:], flags)
    _validate(packet)
    return packet
