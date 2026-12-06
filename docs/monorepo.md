# Cadence monorepo

Run commands from the repository root. Requires Python 3.12, uv, Node 24/npm 11 and optionally [Task v3](https://taskfile.dev/docs/installation). Docker and a CUDA GPU are needed only for the speech image and live runtime gates.

## Ownership and dependency boundaries

| Path | Responsibility | Dependency owner |
| --- | --- | --- |
| `apps/agent/` | FastAPI session engine and business tools | Member of root uv workspace, Python 3.12 |
| `apps/dashboard/` | React/Vite browser application | npm workspace `@cadence/dashboard` |
| `apps/speech/` | GPU inference and native Decisions API | Independent Python 3.11 requirements lock/image |
| `tools/` | Local development, checks, preview and runtime proof | Uses existing application tooling |
| `experiments/csm-audition/` | Standalone Sesame voice/latency audition | Independent Python 3.12 requirements lock; no live-app dependency |
| `tooling/` | Task definitions and shared TypeScript settings | Root Taskfile and dashboard tsconfig |
| `skills/` | Task-specific instructions for Codex | Linked from root AGENTS.md |
| `scripts/` | Backward-compatible command entry points | Delegates to `tools/` |
| `tests/`, `data/`, `docs/`, `deploy/` | Cross-service checks, sample facts, protocols and deployment | Repository-wide |

The root Python project is a non-packaged workspace coordinator. It depends on `cadence-voice-agent` through `{ workspace = true }`, so `uv sync --locked` installs the agent from `apps/agent` rather than a registry. Its dependency pins are unchanged. Root `uv.lock` and `.venv` belong to this environment.

The speech worker deliberately stays outside that workspace: its interpreter, Google SDK and Starlette requirements are incompatible. Its `requirements.lock` remains unchanged, with no dependency sharing through the root virtualenv. Build it through Compose. Application tests import worker contract code without installing the worker's CUDA dependencies into the app environment.

One root `package-lock.json` now owns dashboard dependencies. Run `npm ci` at the root; the old dashboard-local lock was migrated without upgrading packages. Use `npm run <script> --workspace @cadence/dashboard` to address the frontend. `npm --prefix apps/dashboard ci` is no longer an install command for this layout.

No shared runtime package is extracted: the agent and speech worker communicate over HTTP, and the dashboard uses the documented JSON/binary WebSocket protocol. `docs/protocol.md` plus Python/TypeScript contract checks remain the contract boundary. Adding Protobuf/code generation or publishing libraries would be a separate migration.

## Commands

| Task | Equivalent or behavior |
| --- | --- |
| `task setup` | `uv sync --locked`, then root `npm ci` |
| `task dev` | `bash tools/dev.sh`; one loopback app process |
| `task lint` | Shared root Ruff rules across both Python apps, tools and tests |
| `task test` | Backend pytest suite, then dashboard Vitest suite |
| `task dashboard:typecheck` | Dashboard `tsc -b` |
| `task build` | Dashboard production build with checksum skipping |
| `task check` | Locked setup → lint → tests → dashboard build |
| `task docker:build` | Build both Compose images; no services started |
| `task speech:build` | Build only the independent speech image |
| `task runtime:proof -- --wav /absolute/caller.wav ...` | Explicit paid/live proof; see acceptance guide |
| `task vast:bundle -- --output /tmp/cadence-vast.tar.gz` | Prepare an uploadable source bundle without credentials/runtime data |
| `task vast:env` | On the VM, exclusively create private live configuration |
| `task vast:preflight` | Inspect the expected Ubuntu 22.04 RTX 4090 host |

Without Task, `bash tools/check.sh` runs the complete offline gate. `npm run check` forwards to it. The old `bash scripts/check.sh`, dev/preview scripts and `scripts/runtime_proof.py` remain forwarding entry points.

Only dashboard builds are cached, using declared source/config/lockfile inputs and generated outputs under `dist/`. Test and lint commands always run. `task --force build` forces rebuilding; `.task/` is ignored. Dependency installation runs on every `task setup/check`; there is no remote cache or Git-based affected-only mode. This source snapshot has no usable Git metadata, so affected-only validation would be misleading.

Ruff configuration remains in root `pyproject.toml`; TypeScript settings live in `tooling/typescript/tsconfig.base.json`. `.editorconfig` defines shared whitespace conventions without rewriting existing source formatting. No additional formatter, hook system or CI provider is introduced.

## Agent skills

Root `AGENTS.md` routes development work to `skills/cadence-development/SKILL.md` and live acceptance work to `skills/cadence-runtime-proof/SKILL.md`. Each skill includes Codex UI metadata. The workflows call existing tools rather than introducing a runtime plugin system.

This environment mounts `.agents/` read-only. On a normal checkout with a writable `.agents` directory and no existing `.agents/skills`, automatic discovery can be enabled with:

```bash
mkdir -p .agents
ln -s ../skills .agents/skills
```

Do not replace an existing skills directory. The explicit AGENTS.md links work without that symlink. Personal machine-wide skills and credentials are not copied into the repository.

## Deployment and evidence

Compose builds `apps/agent/Dockerfile` and `apps/speech/Dockerfile` from the repository root. The agent image installs workspace dependencies before copying source and builds the dashboard through the root npm workspace. Runtime module names and data paths remain unchanged.

Read `docs/verification.md` for observed checks. Image builds and offline contracts do not pass the GPU/provider, acoustic timing, listening, resilience or telephone gates in `docs/acceptance.md`.

The [Vast.ai runbook](../deploy/vast-ai/README.md) uses the existing root Compose file plus a deployment override. It does not change dependency environments, rent infrastructure, expose public application ports or enable telephony.
