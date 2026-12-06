#!/usr/bin/env python3
"""Compatibility entry point for tools/runtime_proof.py."""
from pathlib import Path
import runpy

if __name__ == "__main__":
    runpy.run_path(str(Path(__file__).resolve().parents[1] / "tools" / "runtime_proof.py"), run_name="__main__")
