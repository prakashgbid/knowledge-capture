# Configuration Reference

All settings live in **`config/config.yaml`** and **`config/chrome_profiles.yaml`** (copied from the `*.example.yaml` templates), plus secrets in **`.env`**. These files are git‑ignored. Access in code via `from src.config import CONFIG`.

## `config/config.yaml`

### identity
| Key | Meaning |
|---|---|
| `identity.display_name` | Your name, used to attribute/identify your own messages. |
| `identity.aliases` | Name fragments/handles that also mean "you". |
| `identity.emails` | Your email addresses. |

### storage
| Key | Meaning | Default |
|---|---|---|
| `storage.data_dir` | Where the local DBs, transcripts, and indexes live. | `~/.knowledge-capture/data` |
| `storage.logs_dir` | Log output. | `~/.knowledge-capture/logs` |
| `storage.bridge_dir` | Optional local command-queue dir. | `~/.knowledge-capture/bridge` |

### llm
| Key | Meaning | Default |
|---|---|---|
| `llm.provider` | LLM backend. | `ollama` |
| `llm.host` | Ollama endpoint. | `http://127.0.0.1:11434` |
| `llm.model` | Generation model (must be pulled in Ollama). | `llama3:8b` |
| `llm.embed_model` | Embedding model. | `nomic-embed-text` |
| `llm.request_timeout_sec` | Per-request timeout. | `60` |

### server
| Key | Meaning | Default |
|---|---|---|
| `server.host` / `server.port` | Ask/API bind address. | `127.0.0.1` / `8099` |

### capture
| Key | Meaning | Default |
|---|---|---|
| `capture.enabled` | Turn meeting/chat capture on/off. | `true` |
| `capture.chrome_profiles_file` | Path to the browser profile registry. | `config/chrome_profiles.yaml` |
| `capture.poll_interval_sec` | How often the monitor polls the browser. | `3` |
| `capture.cdp_eval_timeout_sec` | Hard timeout on any CDP evaluate (prevents stalls). | `8` |

### scheduling
| Key | Meaning |
|---|---|
| `scheduling.incremental_refresh_min` | Re-index new content every N minutes. |
| `scheduling.briefing_cron` | Cron for scheduled briefings. |

### integrations
Each block is opt‑in (`enabled: false` by default). Common fields: `enabled`, `provider`, `base_url`, `creds_file`, and source-specific settings (`repos`, `project`, `space`, `watch_dirs`, …). Secrets are **never** put here — reference them from `.env`. See `INTEGRATIONS.md` to add your own.

## `config/chrome_profiles.yaml`
Declares which browser profile owns which apps.
| Key | Meaning |
|---|---|
| `profiles.<name>.debug` | `true` to attach; keep your personal profile `false`. |
| `profiles.<name>.debug_port` | Unique CDP port for this profile's debug browser. |
| `profiles.<name>.user_data_dir` | Isolated Chrome profile dir for the debug instance. |
| `profiles.<name>.launch_script` | Optional script to bring the debug browser up. |
| `profiles.<name>.apps.<app>.url` | The web app URL to watch. |
| `profiles.<name>.apps.<app>.capabilities` | e.g. `[calls, chat]`, `[email]`. |
| `profiles.<name>.apps.<app>.watch` | `continuous` / `reference`. |

## `.env`
Secrets only, referenced by name from code/config. Examples: `BITBUCKET_TOKEN`, `ATLASSIAN_API_TOKEN`, `ATLASSIAN_EMAIL`. Copy `.env.example` → `.env`.

## Precedence & expansion
- `src/config.py` loads `config/config.yaml` if present, else falls back to `config.example.yaml`.
- `~` and `$ENV_VARS` in any value are expanded.
- `.env` is loaded into the environment (without overwriting already-set vars).
