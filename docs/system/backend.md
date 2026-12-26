# The backend (FastAPI)

The backend is the Python web server inside the Docker container. It answers every request the browser makes (about 100 endpoints), serves the MCP endpoint for coding agents, keeps the builds and parts lists, and starts the LDraw toolkit programs that build and render models. It is built with FastAPI, a Python web framework, and is started by `uvicorn`, the server that runs it: `uvicorn main:app --app-dir /app/web/backend --host 0.0.0.0 --port 8000`.

The backend does not contain the LDraw knowledge itself. LDraw is the open file format for LEGO-style models; an MPD file is one LDraw file that bundles a model and its sub-models. The code that generates, checks and renders models is a separate Python package, the toolkit (`ldraw_tools/`, installed at `/opt/ldraw-nova` in the image, with its own Python environment). The backend reaches it only by starting it as a separate process.

## How it works

### Start-up

`app/web/backend/main.py` builds the `app` object and runs `lifespan()` once at start. In order:

1. `environment_config.initialize()` runs before anything else is imported. It loads the saved environment variables (API keys) from `/config/environment.json` into the server's own environment.
2. The folders `generated/`, `chats/` and `output/` under the data folder are created, and `generated/` is handed to the unprivileged `agent` user (`sandbox.give_to_agent()`).
3. `db.migrate.upgrade_when_ready()` brings the PostgreSQL schema up to date (Alembic, under a database lock) and retries for up to 30 seconds while the database is still starting. If the database cannot be reached the app still starts, using JSON files, and Settings shows "Database: unavailable".
4. When the schema is ready: `request_log.prune()` deletes request-log rows older than 180 days, and `migrate_json.first_start()` runs the automatic import if `LDRAW_NOVA_DB_IMPORT=auto`.
5. `storage.refresh()`, `reset_store()` and `collection_store.refresh()` choose, once, between PostgreSQL and files for builds and for the parts collection (see [database.md](database.md)). With the database in use, `builds.reconcile()` writes a version record for every model file of a recorded build, and `collection_store.start()` regenerates the derived JSON copy of the collection.
6. A daily background job prunes the request log again (`_prune_request_log_daily()`).
7. `generator_bridge.warm()` starts loading the generator registry in the background (next section).

Important detail: **the toolkit worker processes are not started here.** They start lazily on the first request that needs them (the build worker, the editor worker, the template worker). While the app runs, `mcp_server.running()` keeps the MCP endpoint open. At shutdown the lifespan closes the database pool and stops the workers (`build_worker.shutdown()`).

### Request guards (middleware)

All in `main.py`, applied before any router:

| Guard | What it does |
|---|---|
| Host check (`reject_unknown_host`) | Answers 421 unless the `Host` header is an IP address, `localhost`, `host.docker.internal`, or a name listed in `LDRAW_NOVA_ALLOWED_HOSTS`. Protects against DNS-rebinding attacks. |
| Same-origin check (`same_origin_api`) | For `/api/` paths, rejects cross-site requests (403) and a `Content-Length` over the limit (413). |
| Body limit (`ChunkedBodyLimit`) | The same size limit for requests sent without a `Content-Length`. The limit is 18 MB, or 27 MB for `/api/inventories` and `/api/collection/imports/preview` (CSV uploads). |
| Validation errors | `RequestValidationError` answers 422 without echoing submitted values, so keys never appear in error bodies. |
| `Cache-Control: no-store` | Set on `/api/environment*`. |

### From a request to the toolkit

```mermaid
flowchart LR
  B[Browser] --> R[routers/*]
  CA[Coding agent] -->|/mcp| T[mcp_server.py + tools.py]
  R -->|build, editor, template ops| W[build_worker: resident toolkit process]
  R -->|one-off CLI call| S[sandbox.run as agent user]
  T -->|run_generator| W
  T -->|scripts and checks| S
  R -->|generator list, parameters| G[generator_bridge: cached registry]
  G -.->|dump once per toolkit change| TK[(toolkit Python)]
  W --> TK
  S --> TK
```

There are three ways the backend runs toolkit code, each for a different job.

- **Resident workers** (`build_worker.py`). Starting the toolkit costs 15 to 25 seconds, so the backend keeps toolkit processes alive and talks to them in JSON lines (one request per line on stdin, one reply per line on stdout, protocol in `ldraw_tools/pipeline.py`). `BuildWorker` runs one request at a time and queues up to `max_queue` more; beyond that it raises `WorkerBusy`. A crash or a timeout kills the whole process group and the next request starts a fresh worker. There are three instances, created by getter functions:

  | Getter | Used for | Queue | Timeout |
  |---|---|---|---|
  | `get_worker()` | building a model from a plan or generator (`routers/workspace_api.py`, `routers/builds_api.py`, `mcp_server.py`) | 4 (`LDRAW_NOVA_WORKER_QUEUE`) | 300 s (`LDRAW_NOVA_WORKER_TIMEOUT`) |
  | `get_editor_worker()` | the 3D editor's operations, and the template check and save (`routers/editor.py`, `routers/templates_api.py`) | 32 (`LDRAW_NOVA_EDITOR_QUEUE`) | 300 s |
  | `get_template_worker()` | "Make this a template", which can run up to hours | 1 | 4 hours (`LDRAW_NOVA_TEMPLATE_TIMEOUT`) |

  Editing has its own worker so that interactive edits do not wait behind a build that runs for minutes. Setting `LDRAW_NOVA_EDITOR_WORKER=0` makes the editor routes use a one-off CLI call instead (see `routers/editor.py`).

- **One-off sandboxed commands** (`sandbox.py`). `sandbox.run()` starts a command as the unprivileged `agent` user (via `setpriv`), with a scrubbed environment (no LLM keys), a CPU-time and file-size limit (`ulimit`) and a time-out that kills the whole process group. Output is bounded and any secrets passed in are redacted. It is used for coding agents' scripts and checks (`tools.py`), for parts-list imports (`inventories.py`), for "What can I build?" (`buildable.py`) and for the editor's CLI fallback. The server runs as root in the container and the agent user cannot read `/config` or the database password; see [security.md](security.md).

- **The generator registry** (`generator_bridge.py`). The fast path (the free, rule-based answer to a request, see [request-lifecycle.md](request-lifecycle.md)) needs to know every generator, its parameters and the colour names, but the generators live in the toolkit. `generator_bridge.ensure()` starts one short subprocess that prints the registry as JSON. The result is held in memory and saved to `/config/generators.json`, keyed on a hash of the generator, grammar and template files (and of the person's own templates), so a restart costs nothing and only a toolkit or template change triggers another dump. `cached()` reads it with no subprocess, `warm()` refreshes it in the background at start, and `apply_text()` asks the toolkit's building grammar to read phrases such as "three storeys". If the toolkit is missing, the fast path is simply unavailable.

`toolkit.py` is the glue to the toolkit checkout. `toolkit.root()` checks that it exists; `toolkit.workspace()` creates a build's working folder with symlinks to the toolkit files; and `toolkit.environment()` builds the environment for toolkit processes (including which Jev search key is in use and where the collection copy is).

## Where the code is

All paths are under `app/web/backend/` unless stated otherwise.

### Application core

| File | Purpose |
|---|---|
| `main.py` | App object, start-up and shutdown, middleware, mounts the routers |
| `settings.py` | Folder locations and the tuning knobs read from the environment (see the table below) |
| `environment_config.py` | The API keys and environment variables saved in the UI, stored in `/config/environment.json` |
| `routers/` | One module per area of the API (see the API reference) |
| `routers/common.py` | Shared helpers: 404 errors and how a model file is described to the UI |
| `routers/spa.py` | Serves the built frontend and the viewer, and the fallback to `index.html` (must be registered last) |
| `request_log.py`, `usage_log.py` | Routing telemetry and the cost history (database) |

### Toolkit and process handling

| File | Purpose |
|---|---|
| `build_worker.py` | `BuildWorker` and the three resident worker getters |
| `toolkit.py` | Toolkit path, environment, working folder |
| `generator_bridge.py` | Cached generator registry and grammar text lookup |
| `sandbox.py` | Runs commands as the `agent` user with limits |
| `render.py` | One LeoCAD render at a time (there is a single virtual display) |
| `glb.py` | Converts an MPD to a GLB 3D file with `mpd2glb.sh`, cached in `LDRAW_NOVA_GLB_CACHE_DIR` |

### Storage

| File | Purpose |
|---|---|
| `store.py`, `pg_store.py`, `pg_builds.py`, `storage.py`, `builds.py`, `workspace.py` | Builds, drafts, proposals, quick-change history: files or PostgreSQL |
| `collection_store.py`, `collection_files.py`, `collection_pg.py` | Parts collection storage |
| `db/` | Database engine, models and migration runner |
| `migrations/`, `alembic.ini` | Alembic revisions |
| `migrate_json.py`, `migrate_collection.py` | One-way importers from JSON files |
| `paths.py`, `fsutil.py` | Safe path joining and atomic file writes |

Details are in [data-and-storage.md](data-and-storage.md) and [database.md](database.md).

### Quick changes and coding agents

| File | Purpose |
|---|---|
| `mcp_server.py` | The MCP endpoint `/mcp`, its token check and its tools |
| `tools.py` | What the MCP tools share: safe paths, running scripts and commands, checks, proposals; also saves versions |
| `fast_path.py`, `understand.py`, `chat_routing.py`, `parts_steering.py` | The rule-based decision, the understanding call, guards against misread messages, phrases about owned parts, name helpers |
| `llm_config.py`, `providers.py`, `provider_errors.py`, `model_catalog.py` | The quick-change model, providers and key checks |
| `usage.py`, `usage_log.py` | Token and cost bookkeeping |

See [agents-over-mcp.md](agents-over-mcp.md) and [request-lifecycle.md](request-lifecycle.md).

### Parts, sets and models

| File | Purpose |
|---|---|
| `collection.py`, `collection_export.py`, `inventories.py`, `quick_add.py`, `reservations.py`, `buildable.py` | The parts collection and its tools |
| `set_catalog.py`, `set_detail.py`, `set_images.py`, `part_info.py`, `part_images.py` | Sets catalogue, set pages, pictures, part data |
| `gallery.py`, `model_versions.py`, `ldraw.py`, `build_index.py` | My Builds listing, version numbers of model files, part search and part facts, the parts index built at image build time |

## API reference

Every route is declared in `routers/` and wired in `main.py`. Paths in braces are variables. `/mcp` is separate: it is mounted by `mcp_server.py` ([agents-over-mcp.md](agents-over-mcp.md)). The spec files `spec.v1.schema.json` and `edit-intent.v1.schema.json` define the data shapes used by the understanding step.

### Environment and settings

| Method and path | What it does |
|---|---|
| GET `/api/environment` | Saved variables (values hidden), Jev key source, sandbox isolation, database and storage status |
| GET `/api/environment/check` | Whether a variable name collides with an existing one |
| PUT `/api/environment` | Save the variables |
| GET `/api/model-catalog` | The models offered for quick changes |
| GET, POST `/api/llm-models` | The saved models and the one in use; save one |
| PUT `/api/llm-models/current` | Choose the model for quick changes |
| GET `/api/llm-providers/keys` | Which provider keys exist, and which were rejected |
| POST `/api/llm-providers/{provider}/test` | Test a provider key |
| GET, PUT `/api/request-log/settings` | Whether the request text is kept in the log |

### Builds, workspace and generators

| Method and path | What it does |
|---|---|
| GET, POST `/api/builds` | List builds, create one |
| GET, PATCH, DELETE `/api/builds/{build_id}` | Read, rename, delete |
| POST `/api/builds/{build_id}/import` | New version from an uploaded model file |
| GET `/api/generators` | Generators with their parameters |
| GET `/api/builds/{build_id}/workspace` | The workspace view: versions, draft, proposals |
| POST `/api/builds/{build_id}/draft/open`, `/save`, `/discard` | Open, save as a new version, discard the draft |
| POST `/api/builds/{build_id}/draft/regenerate`, `/describe` | Regenerate the draft from parameters; apply a plain-language description |
| GET `/api/builds/{build_id}/draft/parts-check` | Compare the draft's parts with the collection |
| POST `/api/builds/{build_id}/proposals/{pid}/accept`, `/discard` | Accept or discard a proposal |
| GET `/api/builds/{build_id}/proposals/{pid}.mpd` | The proposal's model file |

### 3D editor

| Method and path | What it does |
|---|---|
| GET `/api/builds/{build_id}/editor` | Read the draft's parts and revision |
| POST `/api/builds/{build_id}/editor/edits`, `/undo`, `/redo` | Apply edits, undo, redo (editor worker) |
| GET `/api/editor/colours` | The colour table |
| GET `/api/builds/{build_id}/editor/palette` | Part search |

### Templates

| Method and path | What it does |
|---|---|
| POST `/api/builds/{build_id}/template/check` | Check whether a build can become a template |
| GET `/api/builds/{build_id}/template/preview.mpd` | Preview |
| POST `/api/builds/{build_id}/template/jobs` | Start the derivation (template worker) |
| GET `.../template/jobs/{job_id}`, `.../files/{rel}` | Job status, files it produced |
| POST `.../template/jobs/{job_id}/cancel`, `/save` | Cancel, or save as a template |
| GET `/api/templates`, DELETE `/api/templates/{template_id}` | List and delete saved templates |

### My Builds, files and the LDraw library

| Method and path | What it does |
|---|---|
| GET `/api/models`, GET `/api/models/zip` | List models; download all as a zip |
| DELETE `/api/models/{filename}` | Delete a model file |
| GET `/api/glb` | A GLB for a model URL (`existing_only` skips conversion) |
| GET `/files/{path}` | Files under `generated/` and `chats/` only (never `output/`), sent with a restrictive security policy |
| GET `/files/set-image/{set_num}` | A set's picture, or a placeholder |
| GET `/reference-models/{path}` | Bundled set models, read-only |
| GET `/ldraw/{path}`, `/ldraw-id/{part_id}` | The LDraw parts library, case-insensitive, cached forever |

### Parts collection, sets and reservations

| Method and path | What it does |
|---|---|
| GET `/api/collection`, `/parts`, `/parts/{part}`, `/colours` | Overview, filtered parts, one part, colours |
| PUT `/api/collection/parts/{part}/note` | A free-text note on a part |
| POST `/api/collection/sources/{id}/ops`, GET `.../history`, POST `.../undo` | Edit a source with history, read history, undo |
| GET, POST `/api/collection/review` | The approximate ("maybe") items; resolve one |
| POST `/api/collection/imports/preview`, `/{preview_id}/diff`, `/{preview_id}/commit` | Import a CSV in three steps |
| GET `/api/collection/export/formats`, `/preview`, `/export`; POST `/export/lines` | Export |
| POST `/api/collection/sets`, `/sets/manual` | Add a set |
| POST `/api/collection/quick-add/parse`, `/quick-add` | Quick add from typed lines |
| GET `/api/catalog/sets`, `/api/catalog/sets/{set_num}` | Search the offline sets catalogue |
| GET `/api/sets`, `/api/sets/{source_id}` | Owned sets, one set with on-hand and missing parts |
| GET, PUT `/api/set-images/settings`; POST, DELETE `/api/sets/{source_id}/image` | Set picture settings and upload |
| GET `/api/parts/{part}/thumb` | Part thumbnail (202 while it renders) |
| GET, POST `/api/collection/reservations`, DELETE `.../{reservation_id}` | Parts held by built models |
| PUT `/api/collection/sources/{id}/set-state` | Mark a set built or not |
| GET `/api/collection/shortage`, `/shortage/export` | What a model still lacks |
| GET, POST `/api/inventories`; GET, PATCH, DELETE `/api/inventories/{id}`; PUT `.../family-colours` | The older inventory API |
| GET `/api/inventories/buildable`, `/buildable/status`; POST `/buildable/warm` | "What can I build?" |

Any other path falls through to the single-page-app handler, which serves the frontend.

## Configuration

Settings come from environment variables, read in `settings.py` and the modules named below. Folder variables normally keep their defaults inside the container; they exist so tests and local development can point elsewhere. Keys entered in Settings are stored in `/config/environment.json` and applied to the environment at start, except names that would change how programs start (`PATH`, `PYTHONPATH`, `LD_*`, and similar, listed in `environment_config.FORBIDDEN_NAMES`).

| Variable | Default | Meaning |
|---|---|---|
| `LDRAW_NOVA_DATA_DIR` | `/data` | Data folder (`leocad_render.py`) |
| `LDRAW_NOVA_WEB_CONFIG_DIR` | `/config` | Secrets and LLM settings folder |
| `LDRAW_NOVA_INVENTORIES_DIR` | `<data>/inventories` | Parts lists as files |
| `LDRAW_NOVA_TEMPLATES_DIR` | `<data>/templates` | The person's own templates |
| `LDRAW_NOVA_COLLECTION_EXPORT_DIR` | `<data>/collection-export` | Derived JSON copy of the collection |
| `LEOCAD_LIB` | `/opt/ldraw/ldraw` | LDraw library |
| `LDRAW_NOVA_INDEX_DIR` | `/opt/index` | Parts index |
| `LDRAW_NOVA_WEB_STATIC_DIR`, `_VIEWER_DIR`, `_VIEWER_VENDOR_DIR`, `_PLAYER_VENDOR_DIR` | `/opt/web/static`, `/opt/web/viewer`, `/opt/web/viewer-vendor`, `/opt/web/player-vendor` | Frontend and viewer files (`LDRAW_NOVA_WEB_` prefix) |
| `LDRAW_NOVA_TOOLKIT_DIR` | `/opt/ldraw-nova` | Toolkit checkout |
| `LDRAW_NOVA_TOOLKIT_PYTHON` | `<toolkit>/.venv/bin/python` | Toolkit interpreter |
| `LDRAW_NOVA_SCRIPTS_DIR` | `/opt/scripts` | Helper scripts on the agent's PATH |
| `LDRAW_NOVA_AGENT_USER` | `agent` | User that scripts and toolkit commands run as |
| `LDRAW_NOVA_ISOLATION_FILE` | `/run/ldraw-nova-isolation` | Where the entrypoint reports the firewall rule |
| `LDRAW_NOVA_ALLOWED_HOSTS` | empty | Extra host names accepted (comma separated) |
| `LDRAW_NOVA_STORAGE` | `auto` | `auto`, `files` or `postgres` ([database.md](database.md)) |
| `LDRAW_NOVA_DB_IMPORT` | `manual` | `auto` runs the JSON importer at first start |
| `LDRAW_NOVA_DATABASE_URL` | unset | Full database URL; replaces the next five |
| `LDRAW_NOVA_DB_HOST`, `_PORT`, `_NAME`, `_USER` | `db`, `5432`, `obd`, `obd_app` | Database connection parts |
| `LDRAW_NOVA_DB_PASSWORD_FILE` | `/run/secrets/db_password` | File holding the database password |
| `LDRAW_NOVA_WORKER_TIMEOUT`, `_WORKER_QUEUE`, `_EDITOR_QUEUE`, `_TEMPLATE_TIMEOUT` | 300 s, 4, 32, 4 h | Worker limits |
| `LDRAW_NOVA_EDITOR_WORKER` | `1` | `0` turns the resident editor worker off |
| `LDRAW_NOVA_MPD2GLB`, `_GLB_CACHE_DIR` | `mpd2glb.sh`, `/tmp/glb-cache` | GLB conversion |
| `LDRAW_NOVA_SET_CATALOG`, `_LOCAL_SET_CATALOG` | toolkit file paths | Override the sets catalogue files |
| `LDRAW_NOVA_SET_IMAGE_FETCH` | unset | `0` or `1` forces set-picture downloads off or on (beats the Settings switch) |
| `LDRAW_NOVA_KEEP_REQUEST_TEXT` | unset | `1` stores the full request text in the request log |
| `LDRAW_NOVA_MCP_TOKEN` | unset | Turns `/mcp` on; the bearer token a coding agent must send |
| `LDRAW_NOVA_EUR_PER_USD` | 0.92 | Exchange rate for costs shown in euros |

The compose file also uses `LDRAW_NOVA_WEB_PORT` (default 8765) and `LDRAW_NOVA_WEB_BIND` (default `127.0.0.1`) on the host side to publish the port.

## Changing it

- **Add an endpoint.** Put it in the router module for its area (or add `routers/<area>.py` with `router = APIRouter()`), then, for a new module, import it and add it to the list in `main.py` (`for module in (...)`). The spa router must stay last. Use `routers/common.py` for 404 and file helpers. Never call `os.system` or `subprocess` directly; use `sandbox.run()` or a worker.
- **Add a request that needs the toolkit.** Prefer a worker: send a JSON request through `build_worker.get_worker()` or `get_editor_worker()` and add the matching operation in `ldraw_tools/pipeline.py`. A new worker kind follows `get_template_worker()`: its own getter, queue size and time-out, and a line in `shutdown()`.
- **Add a setting.** Read it in `settings.py` with `os.environ.get()` and add a row to the table above.
- **Add a table or column.** See "Adding a migration" in [database.md](database.md).
- **Do not block the event loop.** The server is asynchronous. Blocking work (files, database) goes through `asyncio.to_thread()`, as `main.py` does for migrations.

## Testing it

The tests are in `app/web/backend/tests/` (about 40 files). They run inside the container image because they use the baked LDraw library, the indexes and LeoCAD. `tests/conftest.py` points `/data` and `/config` to temporary folders, forces `LDRAW_NOVA_STORAGE=files`, and allows the `testserver` host.

```
cd app
docker compose up -d --build
docker compose exec ldraw-nova-app bash -c \
  "pip install -q --break-system-packages -r /app/web/backend/requirements-dev.txt && cd /app/web/backend && pytest -q"
```

Run one file with `pytest -q tests/test_build_worker.py`. This is also what CI does (`.github/workflows/ci.yml`, "Backend tests").

| Test files | Cover |
|---|---|
| `test_api.py`, `test_security.py`, `test_paths.py` | Routes, host and origin guards, path safety |
| `test_build_worker.py`, `test_sandbox.py`, `test_toolkit.py` | Workers, sandbox, toolkit glue |
| `test_fast_path.py`, `test_understand.py`, `test_nl_*.py` | Decision engine and language handling |
| `test_mcp_server.py` | The MCP token and tools |
| `test_providers.py`, `test_provider_errors.py`, `test_environment.py`, `test_usage.py` | Models, keys, saved variables, cost of a call |
| `test_editor_*.py`, `test_workspace.py`, `test_builds.py`, `test_templates_api.py` | Editor, builds, templates |
| `test_collection*.py`, `test_inventories.py`, `test_reservations.py`, `test_buildable.py` | Parts collection |
| `test_database*.py`, `test_pg_store.py`, `test_migrate_json.py`, `test_collection_pg.py` | Database (skipped without a test database, see [database.md](database.md)) |

## Related

- [request-lifecycle.md](request-lifecycle.md): what happens to one typed request
- [agents-over-mcp.md](agents-over-mcp.md): the MCP tools
- [data-and-storage.md](data-and-storage.md), [database.md](database.md): where data lives
- [security.md](security.md): sandbox, host checks, secrets
- [operations.md](operations.md): running and updating the container
