.PHONY: help install config check ask capture clean

help:  ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | awk 'BEGIN{FS=":.*?## "}{printf "  \033[36m%-10s\033[0m %s\n", $$1, $$2}'

install:  ## Create venv and install dependencies
	python3 -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt

config:  ## Create local config files from templates (won't overwrite)
	@[ -f config/config.yaml ] || cp config/config.example.yaml config/config.yaml
	@[ -f config/chrome_profiles.yaml ] || cp config/chrome_profiles.example.yaml config/chrome_profiles.yaml
	@[ -f .env ] || cp .env.example .env
	@echo "Local config ready. Edit config/config.yaml before running."

check:  ## Verify all source compiles and config loads
	python3 -m compileall -q src
	python3 -c "from src.config import CONFIG; print('config OK ->', CONFIG.get('llm.model'))"

ask:  ## Start the Ask / API server
	python3 -m src.rag.server

capture:  ## Start meeting/chat capture orchestrator
	python3 -m src.main_orchestrator

clean:  ## Remove caches
	find . -type d -name __pycache__ -prune -exec rm -rf {} + 2>/dev/null || true
