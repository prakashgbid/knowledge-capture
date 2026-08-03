# Adding an integration (new source)

Sources are **pluggable collectors**. To add one:

1. **Implement a collector** under `src/collectors/` that subclasses the base
   interface in `src/collectors/base_collector.py`. A collector's job is to
   fetch items from a source and write normalised records into the store.
   Read all endpoints, paths, and credentials from `CONFIG` / environment —
   never hardcode them.

   ```python
   from src.collectors.base_collector import BaseCollector
   from src.config import CONFIG

   class MySourceCollector(BaseCollector):
       id = "my_source"

       def enabled(self) -> bool:
           return CONFIG.get("integrations.my_source.enabled", False)

       def collect(self):
           base = CONFIG.get("integrations.my_source.base_url")
           token = os.environ.get("MY_SOURCE_TOKEN")
           for item in self._fetch(base, token):
               self.store.upsert(self.normalise(item))
   ```

2. **Add a config block** in `config/config.example.yaml` (and your local
   `config/config.yaml`) under `integrations:` with the settings your collector
   needs, plus `enabled: false` by default.

3. **Add any secret** to `.env.example` (name only) and read it from the
   environment at runtime.

4. **Register** the collector with the collector manager
   (`src/collectors/collector_manager.py`) so it runs on the schedule.

## Design rules for contributions
- **No secrets or machine/organisation-specific values in code** — only in
  `config/*.yaml` (git-ignored) and `.env` (git-ignored).
- Collectors are **read-only** with respect to the source.
- Credentials are used at runtime only and never written into the store, logs,
  or memory.
- Prefer local processing; if an integration calls an external API, document it
  clearly in its config block.

## Meeting capture (browser/CDP)
Meeting capture attaches to a browser debug instance defined in
`config/chrome_profiles.yaml`. To capture a new web meeting app, add its URL and
capabilities under the relevant profile's `apps:` and extend the caption
selectors in `src/browser/` if the app's DOM differs.
