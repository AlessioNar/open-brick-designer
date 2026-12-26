# Settings, the quick-change model and keys

The app calls a language model for one job only: reading a quick change that its rules do not understand. That model is optional, and the person brings their own API key for it (Anthropic, OpenAI, Mistral or OpenRouter). Everything bigger is done by a coding agent outside the app, on its own account ([agents-over-mcp.md](agents-over-mcp.md)). This page covers the Settings screen, how the model is chosen and called, where keys are stored, and what is recorded about cost.

Backend paths are relative to `app/web/backend/`, frontend paths to `app/web/frontend/src/`. LiteLLM is a Python library that gives one calling style to many providers.

## The Settings page

`pages/Settings.tsx` has three parts.

| Section | What it does | Stored in |
|---|---|---|
| **Your coding agent** | The command that connects a coding agent. The token itself is set in `app/.env` | nothing |
| **Quick changes** (`components/QuickModelSettings.tsx`) | Pick one model; paste, test or remove its provider's key. A badge shows No key, Key set or Key rejected | `/config/models.json`, `/config/environment.json` |
| **Advanced** (`components/EnvironmentSettings.tsx`) | Any environment variable, with two fixed rows for Jev search (`TYPESAFE_API_KEY`, `JEV_OPENROUTER_API_KEY`). Also shows sandbox isolation and database status | `/config/environment.json` |

`components/KeyBanner.tsx` shows a red banner on every page while the chosen model's provider is known to have rejected its key.

## How the model is chosen and called

```mermaid
flowchart LR
  P[Key pasted in Settings] --> EJ["/config/environment.json"]
  H[Host shell or app/.env] --> ENV[container environment]
  EJ & ENV --> SNAP[environment_config.snapshot]
  M["/config/models.json<br/>holds os.environ/NAME references"] --> RP[llm_config.resolve_params]
  SNAP --> RP
  RP --> LL[understand.understand: litellm.acompletion]
  LL --> UE[(usage_event table)]
```

- **Entries.** Picking a model saves an entry in `/config/models.json` in LiteLLM's shape (`model_name`, `litellm_params`). Its `api_key` is a reference such as `os.environ/ANTHROPIC_API_KEY`, never the key, and is resolved at call time.
- **Which one is used.** `llm_config.current()`: the model chosen in Settings, else a saved Claude Haiku 5.5, else the file's `default_id`, else the first saved model. Only models with verified tool calling count, because the call is a forced tool call.
- **No model, or no key.** `understand.model_params()` returns `None` and only the rules answer.
- **OpenAI GPT models** are routed to the Responses API (`openai/responses/...`), because function calling needs it (`llm_config.resolve_params()`).
- **Prompt caching.** The call's stable prefix gets a cache marker where the provider supports it (`providers.supports_prompt_caching()`: Anthropic, also through OpenRouter, Vertex and Bedrock).
- **Key checks cost nothing.** Test calls the provider's free lookup (`provider_errors.KEY_CHECKS`), not a completion. A rejected key is remembered in memory by fingerprint so the banner can show.

What the call does with a sentence is in [request-lifecycle.md](request-lifecycle.md).

## The model catalogue and prices

`model_catalog_data.json` holds 34 profiles, 21 of them offered in Settings: name, context window, tools and vision flags, price per million tokens in USD, a source link and a verification date. `model_catalog.py` `profile()` reads it, falls back to LiteLLM's own table for unknown models, and overlays `PRICE_BOOK`, which corrects Anthropic's cache-read prices and the higher Haiku 5.5 price for prompts over 100,000 tokens (read from the pricing page on 2026-10-23).

## What is recorded about cost

- **Per call.** `usage.py` `usage_record()` reads the token counts and `step_cost_usd()` prices them. Cached tokens are priced in full for providers other than Anthropic, which can overstate but never understate.
- **Cost history.** `usage_log.record()` writes one `usage_event` row per call, kind `understand`. It never fails a request, and is skipped without the database. There is no screen for it; the database view `cost_daily` sums it per day ([database.md](database.md)).
- **In the Requests tab.** An applied change shows its reading cost in euros when a call was made. The rate is `LDRAW_NOVA_EUR_PER_USD`, default 0.92: a fixed estimate, not a live rate.
- **Request log.** `request_log.py` stores one row per quick change; see [request-lifecycle.md](request-lifecycle.md).

Jev fees are billed by TypeSafe or OpenRouter and are not recorded. The coding agent's cost is not known to the app.

## Where keys are stored and who can read them

- `/config` is a separate Docker volume, not under `/data`. It is root-only (mode 0700); `models.json` and `environment.json` have mode 0600. Agent code runs as the `agent` user and cannot read them.
- LLM keys are never put in the environment of sandboxed processes. Only the Jev key is (see [jev-and-search.md](jev-and-search.md)).
- API responses mask secrets as `••••` (`llm_config.mask_secrets()`), and `/api/environment` returns no values.
- The container also reads keys from the host shell or `app/.env`. A value saved in Settings overrides the inherited one for new requests; removing it restores the inherited one.

`environment_config.py` keeps the saved variables. `snapshot()` merges the process environment with them (saved wins). `save()` validates names and values (up to 256 variables, 65,536 characters each), writes the file atomically and applies the values to the running process, so no restart is needed. Variables that change how programs start (`PATH`, `PYTHON*`, `LD_*`, `UV_*` and so on) are refused (`FORBIDDEN_NAMES`, `FORBIDDEN_PREFIXES`). `OPENROUTER_LDRAW_NOVA_API_KEY` is an alias for `OPENROUTER_API_KEY`.

## API

| Endpoint | Purpose |
|---|---|
| `GET /api/llm-models` | Saved models (secrets masked) and the id of the one in use |
| `POST /api/llm-models` | Save a model: `model`, `name`, `api_key` as `os.environ/NAME` |
| `PUT /api/llm-models/current` | Choose the model for quick changes |
| `GET /api/model-catalog` | The models offered in Settings |
| `GET /api/llm-providers/keys` | Which providers have a key, and which were rejected |
| `POST /api/llm-providers/{provider}/test` | Free key check |
| `GET /api/environment`, `PUT /api/environment`, `GET /api/environment/check` | Saved variables, Jev key source, sandbox isolation, database and storage status |
| `GET /api/request-log/settings`, `PUT /api/request-log/settings` | Whether request text is kept |

The routes are in `routers/llm_models.py`, `routers/environment.py` and `routers/request_log_api.py`.

## Changing it

- **Add a model to the list.** Add a profile with `"preset": true` to `model_catalog_data.json` (model id, context, tools flag, price, source, date). If it is an Anthropic model whose price or cache terms differ from the list, add it to `PRICE_BOOK`.
- **Add a provider.** Add its key check to `provider_errors.KEY_CHECKS` and `NAMES`, its row to `PROVIDERS` in `QuickModelSettings.tsx`, a `Provider` record to `providers.REGISTRY`, and at least one model to the catalogue.
- **Change a price.** Edit the data file or `PRICE_BOOK`, and update the date. Recorded costs do not change.
- **Never add a setting that agent code could read.** Anything in the sandbox environment is visible to it; see [security.md](security.md).

## Testing it

```
cd /app/web/backend && pytest -q tests/test_providers.py tests/test_provider_errors.py tests/test_environment.py \
  tests/test_usage.py tests/test_security.py
```

`tests/test_database.py` covers the cost history when a database is available. See [testing-and-ci.md](testing-and-ci.md) for how the suite is run.

## Related

- [request-lifecycle.md](request-lifecycle.md): what the model is asked to do.
- [agents-over-mcp.md](agents-over-mcp.md): connecting a coding agent.
- [jev-and-search.md](jev-and-search.md): the Jev key rows.
- [database.md](database.md): the `usage_event` and `request_log` tables.
- [security.md](security.md): why `/config` is separate and what agent code can reach.
