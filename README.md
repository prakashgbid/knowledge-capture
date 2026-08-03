# Knowledge Capture

A **local-first** system that continuously captures your work knowledge — meeting transcripts (via live captions), chat messages, email, code/PR history, and documents — into a private, searchable knowledge base, then lets you **ask questions**, generate **briefings/summaries**, and surface **follow-ups** using a local LLM. Everything runs on your own machine; nothing is sent to third-party services unless you configure an integration that does so.

> This repository contains **only the generic, reusable codebase and system files**. It ships with **no captured data, no credentials, and no organisation- or person-specific configuration** — every such value is supplied through config files and environment variables that you provide.

## What it does
- **Meeting capture** — attaches to a browser over the DevTools Protocol (CDP) and records live captions from web meeting apps into speaker-attributed transcripts.
- **Chat / email / code collectors** — pluggable collectors ingest messages, email, and git/PR history into a local store.
- **Knowledge base + RAG** — hybrid retrieval (vector + keyword) over everything captured, with grounded, cited answers from a local LLM (Ollama).
- **Intelligence** — briefings, a to-do/involvement radar, and simple dashboards over the captured knowledge.
- **Extensible** — add new sources by dropping in a collector that implements the base interface (see `docs/INTEGRATIONS.md`).

## Architecture (high level)
```
Browsers (CDP) ─┐
Chat / Email    ├─> Collectors ─> Local Store (SQLite/Chroma) ─> Retriever ─> Local LLM ─> Ask / Briefings / Dashboards
Git / PRs / Docs┘         ▲                                                          
                     config/*.yaml + .env (all system-specific values)
```
Key packages under `src/`: `browser/` (CDP caption monitor + profile manager), `collectors/` (pluggable sources), `rag/` (index, retrieve, generate, ask API), `llm/` (Ollama client), `intelligence/` (briefings, to-dos), `config.py` (config loader).

## Quick start
1. **Requirements:** Python 3.11+, a running [Ollama](https://ollama.com) with a model pulled, and a Chromium-based browser for meeting capture. `pip install -r requirements.txt`.
2. **Configure:** copy the templates and fill in your values —
   ```bash
   cp config/config.example.yaml config/config.yaml
   cp config/chrome_profiles.example.yaml config/chrome_profiles.yaml
   cp .env.example .env
   ```
   Edit `config/config.yaml` (identity, storage paths, LLM, server), `config/chrome_profiles.yaml` (your browser profiles + debug ports), and `.env` (any API tokens). None of these files are committed (see `.gitignore`).
3. **Run** the components you want (capture daemon, collectors, ask server) per `docs/` — each reads its settings from config.

## Configuration model
All system-specific details are external:
- `config/config.yaml` — identity, storage locations, LLM host/model, server host/port, scheduling, and per-integration enable/settings.
- `config/chrome_profiles.yaml` — which browser profile owns which apps, its debug port and user-data-dir, and the app URLs to watch.
- `.env` — secrets only (API tokens/keys), referenced by name; never hardcoded in code.

See `config/config.example.yaml` for the full, documented schema.

## Documentation
- **[docs/GETTING_STARTED.md](docs/GETTING_STARTED.md)** — install → configure → first run (start here).
- **[docs/CONFIGURATION.md](docs/CONFIGURATION.md)** — every setting explained.
- **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)** — how it works, package map, data flow.
- **[docs/INTEGRATIONS.md](docs/INTEGRATIONS.md)** — add a new source/integration.
- **[CONTRIBUTING.md](CONTRIBUTING.md)** — ground rules (no data/secrets, config over hardcoding).

Shortcut: `make config` creates local config from templates, `make check` verifies it, `make ask` / `make capture` run components.

## Privacy & safety
- Captured content, databases, logs, and credentials are **git-ignored** and never leave your machine.
- Credentials are read from local config/env **at runtime only** and are never written into the knowledge base, logs, or memory.
- Capture is read-only with respect to the apps it observes.

## Extending it
Add a new source by implementing the collector interface (`src/collectors/base_collector.py`) and registering it in config. See `docs/INTEGRATIONS.md`.

## License
MIT — see `LICENSE`.
