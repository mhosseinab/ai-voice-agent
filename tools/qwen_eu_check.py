#!/usr/bin/env python3
"""Inspect EU model availability in the configured Frankfurt workspace; no inference or audio upload."""
from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

import httpx

from voice_agent.config import Settings

SPEECH_MODELS = {"asr": "qwen-audio-3.1-asr-flash-streaming", "tts": "qwen-audio-3.1-tts-flash"}


async def check_availability(settings: Settings, client: httpx.AsyncClient | None = None) -> dict:
    report = {"kind": "qwen_eu_model_availability", "region": "eu-central-1", "service_site": "european-union",
              "scope_confirmation": "operator_configured", "passed": False, "live_audio_verified": False,
              "speech_integration_complete": False, "models": {}}
    if settings.conversation_provider != "qwen" or not settings.conversation_configured or settings.qwen_inference_scope != "eu":
        report["reason"] = "Configure the Qwen key, Frankfurt workspace and confirmed EU (not Global) workspace scope."
        return report
    owns_client = client is None
    client = client or httpx.AsyncClient(timeout=10, trust_env=False, follow_redirects=False)
    endpoint = settings.qwen_base_url.removesuffix("/compatible-mode/v1") + "/api/v1/models"
    try:
        for role, model in {"conversation": settings.qwen_model, **SPEECH_MODELS}.items():
            response = await client.get(endpoint, headers={"Authorization": "Bearer " + settings.qwen_api_key}, params={
                "model": model, "service_site": "european-union", "supports": "inference",
                "language": "en-US", "page_no": 1, "page_size": 100,
            })
            response.raise_for_status()
            body = response.json()
            output = body.get("output", {})
            models = output.get("models")
            if body.get("success") is not True or not isinstance(models, list):
                raise ValueError("Invalid model-list response")
            # The API's model filter is exact. Reject incomplete/truncated evidence.
            total = output.get("total")
            if type(total) is not int or total > len(models) or total < 0:
                raise ValueError("Incomplete model-list response")
            available = any(isinstance(item, dict) and item.get("model") == model for item in models)
            report["models"][role] = {"model": model, "eu_available": available}
        report["passed"] = all(item["eu_available"] for item in report["models"].values())
        report["reason"] = ("All requested models were listed for EU deployment; speech integration and real provider verification remain open."
                            if report["passed"] else "One or more requested models are not listed for EU deployment. No regional fallback is permitted.")
    except (httpx.HTTPError, ValueError, TypeError, AttributeError) as exc:
        report.update(error_type=type(exc).__name__, reason="Frankfurt model-list verification failed; provider response bodies omitted.")
        if isinstance(exc, httpx.HTTPStatusError):
            report["http_status"] = exc.response.status_code
    finally:
        if owns_client:
            await client.aclose()
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("evidence/qwen-eu-check.json"))
    args = parser.parse_args()
    report = asyncio.run(check_availability(Settings()))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(f"{'PASS' if report['passed'] else 'BLOCKED'}: {args.output}; {report['reason']}")
    raise SystemExit(0 if report["passed"] else 1)


if __name__ == "__main__":
    main()
