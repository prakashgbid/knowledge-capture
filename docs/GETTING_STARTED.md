# Getting Started

A step-by-step guide to run **Knowledge Capture** on your own machine. No prior knowledge of the codebase required. Everything runs locally.

---

## 1. Prerequisites

| You need | Why | How to check |
|---|---|---|
| **Python 3.10+** (3.12 recommended) | runs the app | `python3 --version` |
| **A Chromium browser** (Chrome/Edge/Brave) | meeting/chat capture attaches to it | already installed? |
| **[Ollama](https://ollama.com)** running locally | the local LLM for answers/summaries | `ollama --version` |
| ~2 GB free disk | local knowledge store grows over time | — |

Pull a model and an embedding model in Ollama (one‑time):
```bash
ollama pull llama3:8b
ollama pull nomic-embed-text
```

---

## 2. Install

```bash
git clone https://github.com/<your-username>/knowledge-capture.git
cd knowledge-capture
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

---

## 3. Configure (the only setup you must do)

Copy the three templates and edit them. **None of these files are committed** — they hold your machine-specific values.

```bash
cp config/config.example.yaml   config/config.yaml
cp config/chrome_profiles.example.yaml config/chrome_profiles.yaml
cp .env.example .env
```

Then edit:

**`config/config.yaml`** — the essentials to change:
- `identity.display_name`, `identity.emails` — so the system knows which messages are "yours".
- `storage.data_dir` / `logs_dir` — where local data lives (default `~/.knowledge-capture/...` is fine).
- `llm.model` — the Ollama model you pulled.
- Turn on only the integrations you want under `integrations:` (they're all `enabled: false` by default).

**`config/chrome_profiles.yaml`** — only needed for meeting/chat capture:
- Set one `work` profile with a unique `debug_port` and a `user_data_dir` path.
- Leave `personal` as `debug: false` (never touched).

**`.env`** — only if you enabled an integration that needs a token (Jira/Bitbucket, etc.). Otherwise leave blank.

> Tip: to just try the Ask/RAG features without live capture, you can skip `chrome_profiles.yaml` and leave `capture.enabled: false`.

---

## 4. First run

The system is modular — start only the parts you want. Common entry points:

```bash
# 1) One-off: verify config loads
python3 -c "from src.config import CONFIG; print('OK ->', CONFIG['llm']['model'])"

# 2) Start the Ask / API server (query your knowledge base)
python3 -m src.rag.server        # serves on config server.host:port (default 127.0.0.1:8099)

# 3) Start meeting/chat capture (needs a debug browser running — see step 5)
python3 -m src.main_orchestrator
```

Ask a question once the server is up:
```bash
curl -s "http://127.0.0.1:8099/ask?q=what%20did%20we%20decide%20about%20X"
```

*(Exact module entry points may vary as you enable features — see `docs/ARCHITECTURE.md` for the component map.)*

---

## 5. (Optional) Enable live meeting/chat capture

Capture attaches to a **browser started in debug mode** on the port from `chrome_profiles.yaml`. Launch that browser instance once (example for macOS/Chrome):

```bash
"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
  --user-data-dir="$HOME/.knowledge-capture/browser/work-debug" \
  --remote-debugging-port=9222 \
  https://teams.microsoft.com/v2/
```

Sign into your web apps in that window once. The capture process then attaches over the DevTools Protocol and records live captions/chats into your local store. A template launch script is in `bin/launch-browser.example.sh`.

---

## 6. What you get
- **Ask** grounded, cited answers over everything captured.
- **Briefings / summaries** on a schedule you set in `config.yaml`.
- **To-do / follow-up** surfacing.
- All **private and local** — nothing leaves your machine unless an integration you enabled calls out.

---

## Troubleshooting
- **"config path not set"** → you didn't copy `config.example.yaml` to `config.yaml`, or a key is missing.
- **LLM errors** → is Ollama running (`ollama serve`) and the model pulled?
- **Capture sees no meeting** → the browser must be the **debug instance** on the configured port, and you must be joined to the meeting *in that window*.
- **Nothing indexed yet** → capture/collectors need to run first; the knowledge base starts empty.

Next: `docs/CONFIGURATION.md` (every setting explained) and `docs/ARCHITECTURE.md` (how it works).
