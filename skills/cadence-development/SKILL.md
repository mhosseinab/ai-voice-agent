---
name: cadence-development
description: Use when developing, testing, or changing Cadence's agent, dashboard, speech worker, or monorepo tooling. Do not use as evidence of live voice acceptance.
---

# Cadence development

Read root `AGENTS.md` and `docs/monorepo.md` for package ownership and commands.
Before runtime changes, read `docs/protocol.md` and `docs/acceptance.md`.

- `apps/agent`: Python 3.12 workspace member, installed by root `uv sync --locked`.
- `apps/dashboard`: npm workspace `@cadence/dashboard`, installed by root `npm ci`.
- `apps/speech`: independent Python 3.11 requirements lock and Docker image. Keep it outside the uv workspace because Google SDK and Starlette versions conflict.
- `tools/`: developer/operator commands; `scripts/` only forwards legacy entry points.
- `tooling/`: shared task definitions and TypeScript configuration.

Run `task check` for offline validation. Tests and lint are uncached; only the dashboard build uses file checksums. Use `task --force build` after changing build inputs not covered by its declared sources. `task docker:build` verifies both images without starting a session.

Update every active import path, Docker COPY path, task and current documentation reference when moving a component. Keep historical verification evidence labeled with its original layout. Do not extract shared runtime libraries until there is an actual shared consumer.

Report exact commands/results, dependency or lockfile changes, and remaining live gates. Offline tests and sample mode do not establish GPU inference, provider access or acoustic latency.
