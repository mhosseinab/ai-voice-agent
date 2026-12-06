#!/usr/bin/env python3
"""Package allowlisted monorepo source for upload; exclude secrets and runtime data."""
import argparse
import fnmatch
import hashlib
from pathlib import Path
import tarfile

ROOT = Path(__file__).resolve().parents[1]
SOURCE_PATHS = (
    "AGENTS.md", "README.md", "RELEASE.json", "Taskfile.yml", "pyproject.toml", "uv.lock",
    "package.json", "package-lock.json", "compose.yaml", "compose.proof.yaml",
    ".dockerignore", ".gitignore", ".editorconfig", ".env.example",
    "apps", "data/business.json", "deploy", "docs", "tools", "tooling", "skills", "scripts", "tests",
)
EXCLUDED_NAMES = {"node_modules", "__pycache__", ".pytest_cache", ".ruff_cache", "dist", ".task", "runtime", "models", "evidence", ".git", ".aws", ".agents", ".codex", ".ssh"}
EXCLUDED_PATTERNS = (".venv*", "*.pyc", "*.sqlite3*", "*.db*", "*.wav", "*.pcm", "*.mp3", "*.flac", "*.log", "*.tsbuildinfo", "*.zip", "*.tar", "*.gz", "*.pem", "*.key", "*.p12")


def include_source(path: Path) -> bool:
    for part in path.parts:
        if part in EXCLUDED_NAMES or any(fnmatch.fnmatch(part.lower(), pattern) for pattern in EXCLUDED_PATTERNS):
            return False
        if part.startswith(".env") and part != ".env.example":
            return False
    return True


def create_bundle(root: Path, destination: Path) -> str:
    # Exclusive creation also prevents accidentally replacing an earlier release.
    with destination.open("xb") as output, tarfile.open(fileobj=output, mode="w:gz") as archive:
        for name in SOURCE_PATHS:
            source = root / name
            candidates = sorted(source.rglob("*")) if source.is_dir() else [source]
            for candidate in candidates:
                relative = candidate.relative_to(root)
                if candidate.is_symlink() or not candidate.is_file() or not include_source(relative):
                    continue
                archive.add(candidate, arcname=str(relative), recursive=False)
    with destination.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    digest = create_bundle(ROOT, args.output)
    print(f"{digest}  {args.output}")


if __name__ == "__main__":
    main()
