# Contributing

Thanks for your interest! A few ground rules keep this project clean and safe.

## Golden rules
1. **Never commit data or secrets.** No captured content, databases, transcripts, credentials, tokens, or personal/organisation-specific values. All of these are git‑ignored — keep it that way. Real config goes in `config/*.yaml` and `.env` (both ignored); only `*.example.*` templates are committed.
2. **Config over hardcoding.** Read machine/organisation values (paths, URLs, ports, identity, secrets) from `CONFIG` / environment, never from literals in code.
3. **Read‑only capture.** Collectors observe sources; they don't mutate them.

## Dev setup
```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp config/config.example.yaml config/config.yaml   # local, git-ignored
```

## Adding a source/integration
See `docs/INTEGRATIONS.md` — implement `BaseCollector`, add a config block, register it. Add any secret to `.env.example` (name only).

## Before you open a PR
- `python3 -m compileall src` passes.
- No new proprietary strings: `grep -rIiE "your-real-org|your-name|/Users/you" .` returns nothing.
- New settings are documented in `docs/CONFIGURATION.md` and added to the `*.example.yaml`.
- Keep modules focused; avoid oversized files.

## License
By contributing you agree your contributions are licensed under the MIT License.
