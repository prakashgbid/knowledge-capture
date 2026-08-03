# Architecture

Knowledge Capture is a **local-first** pipeline: sources are captured by collectors, normalised into a local store, indexed for retrieval, and served to a local LLM for question‑answering, briefings, and follow‑up detection.

```
 ┌──────────────┐   ┌───────────────┐   ┌────────────────┐   ┌───────────────┐   ┌──────────────────┐
 │  Sources     │   │  Collectors   │   │  Local Store   │   │  Retriever    │   │  Local LLM (Ollama)│
 │  browser CDP │──▶│  (pluggable)  │──▶│  SQLite/Chroma │──▶│  vector + kw  │──▶│  answers/briefings │
 │  chat/email  │   │  base_collector│   │  transcripts   │   │  + rerank     │   │  cited, grounded   │
 │  git/PR/docs │   └───────────────┘   └────────────────┘   └───────────────┘   └──────────────────┘
 └──────────────┘            ▲                                                            │
                             │                                                            ▼
                    config/*.yaml + .env                                     Ask API · Dashboards · To-dos
```

## Packages (`src/`)
| Package | Responsibility |
|---|---|
| `config.py` | Loads `config/config.yaml` (+ `.env`), expands `~`/`$ENV`; the single source of settings. |
| `browser/` | Attaches to a browser over the DevTools Protocol (CDP); the meeting **caption monitor** and **profile manager**. |
| `collectors/` | Pluggable sources (chat, email, git, PRs, filesystem, …) implementing `base_collector.py`. |
| `daemon/` , `main_orchestrator.py` | Long-running orchestration: connect, detect meetings, run collectors on schedule. |
| `storage/` , `knowledge/` | Local persistence + the knowledge base. |
| `rag/` | Indexer, retriever, generation, and the **Ask** API server. |
| `llm/` | Ollama client + extraction helpers. |
| `intelligence/` , `insights/` , `briefing/` | Briefings, to-dos/involvement radar, summaries. |
| `integrations/` | External systems (Jira/Bitbucket/Confluence) — all endpoint/creds-configurable. |
| `health/` , `monitoring/` , `metrics/` , `alerts/` | Self-monitoring and recovery. |
| `agents/` , `workflows/` , `learning/` | Higher-level (optional/experimental) automation. |
| `dashboard/` , `app/` , `ui/` | Web/CLI surfaces over the knowledge base. |

## Data flow
1. **Capture** — the caption monitor attaches to the configured debug browser and records speaker‑attributed transcripts; collectors sweep chat/email/git/etc.
2. **Store** — normalised records land in the local store (git‑ignored).
3. **Index** — the RAG indexer builds vector + keyword indexes incrementally on the configured interval.
4. **Retrieve + generate** — the retriever does hybrid search (+ optional rerank); the local LLM produces grounded, cited answers.
5. **Serve** — Ask API, scheduled briefings, and dashboards read from the same store.

## Design principles
- **Local-first & private** — data and models stay on your machine; nothing leaves unless an enabled integration calls out.
- **Config-driven** — no machine/organisation/person values in code; everything comes from `config/*.yaml` + `.env`.
- **Pluggable** — new sources are collectors implementing one interface (see `INTEGRATIONS.md`).
- **Read-only capture** — the browser is observed, not driven destructively.
- **Resilient** — CDP calls are timeout-bounded and the monitor self-heals/reattaches.

## Status
The tree is clean, importable, and config-driven. A few modules ship with placeholder defaults (marked `# TODO: read from CONFIG`) that you point at your own values via `config.yaml`. See `GETTING_STARTED.md`.
