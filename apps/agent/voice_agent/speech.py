"""HTTP boundary: no GPU model imports in the application process."""

from dataclasses import dataclass
import httpx


@dataclass(frozen=True)
class Waveform:
    pcm: bytes
    sample_rate: int
    processing_ms: float


class SpeechClient:
    def __init__(self, settings):
        self.client = httpx.AsyncClient(
            base_url=settings.speech_worker_url.rstrip("/"),
            headers={"Authorization": f"Bearer {settings.speech_worker_token}"},
            timeout=httpx.Timeout(40, connect=3),
            trust_env=False,
        )

    async def health(self):
        response = await self.client.get("/health/ready", timeout=3)
        response.raise_for_status()
        return response.json()

    async def transcribe(self, pcm: bytes, job_id: str):
        response = await self.client.post(
            "/transcribe", content=pcm,
            headers={"Content-Type": "application/octet-stream", "X-Sample-Rate": "16000", "X-Job-Id": job_id},
        )
        response.raise_for_status()
        return response.json()

    async def synthesize(self, text: str, job_id: str) -> Waveform:
        response = await self.client.post("/synthesize", json={"text": text, "job_id": job_id})
        response.raise_for_status()
        rate = int(response.headers["X-Sample-Rate"])
        if rate not in (16000, 22050, 24000, 44100, 48000) or len(response.content) % 2:
            raise ValueError("Invalid waveform from speech worker")
        if not response.content or len(response.content) > rate * 2 * 30:
            raise ValueError("Speech worker returned empty or oversized audio")
        return Waveform(response.content, rate, float(response.headers.get("X-Processing-Ms", "0")))

    async def cancel(self, job_id: str):
        try:
            await self.client.post(f"/cancel/{job_id}", timeout=2)
        except httpx.HTTPError:
            pass  # Generation gates are authoritative even when remote cancellation fails.

    async def close(self):
        await self.client.aclose()
