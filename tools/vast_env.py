#!/usr/bin/env python3
"""Create a private Vast pilot .env without overwriting existing configuration."""
from pathlib import Path
import os
import secrets

ROOT = Path(__file__).resolve().parents[1]


def create_environment(root: Path) -> Path:
    template = (root / "deploy/vast-ai/.env.example").read_text()
    for name in ("VOICE_OPERATOR_TOKEN", "VOICE_SESSION_SECRET", "VOICE_SPEECH_WORKER_TOKEN"):
        template = template.replace(f"{name}=\n", f"{name}={secrets.token_urlsafe(48)}\n")
    destination = root / ".env"
    descriptor = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w") as output:
        output.write(template)
    return destination


def main() -> None:
    try:
        create_environment(ROOT)
    except FileExistsError:
        raise SystemExit("Refusing to overwrite existing .env. Review it privately before deployment.") from None
    print("Created .env with independent secrets and mode 0600. Provision GEMINI_API_KEY and the actual host rate privately.")


if __name__ == "__main__":
    main()
