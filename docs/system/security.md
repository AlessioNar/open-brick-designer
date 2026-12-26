# Security

The app runs on your own computer with no login, so its security is about keeping web pages, AI-written code and dependencies from reaching your keys, your data or your network. This page is the short version. The full report is `docs/security/2026-10-24-security-pass.md` in the repository (not published on this site). Its follow-ups were merged as "security hardening" (commit `bcfef7c4`).

## Threat model

- The app is local, with **no login**, on `127.0.0.1:8765`.
- Three attackers are considered:
  1. a malicious web page the owner visits;
  2. a prompt-injected coding agent whose scripts run in the sandbox;
  3. a compromised dependency at rebuild.

## What protects what

| Protection | Against | Code |
|---|---|---|
| **Sandbox user `agent`** with a scrubbed environment, CPU/file/output limits and a process-group kill | Agent code reading keys or damaging the app | `app/web/backend/sandbox.py` |
| `/config` is root-only (0700) | Agent code reading LLM keys | `app/Dockerfile`, `app/web/backend/settings.py` |
| **Firewall**: `agent` cannot reach the app's own port, `host.docker.internal` or the gateway | Agent code calling the unauthenticated API (H1) | `app/entrypoint.sh` |
| **Token on `/mcp`** (`LDRAW_NOVA_MCP_TOKEN`), off when unset; no tool saves a version or deletes | Another local program, or a misled agent, changing builds | `app/web/backend/mcp_server.py` |
| LLM keys are stored as references and masked in every answer | Reading a key through the API | `app/web/backend/llm_config.py` |
| **Host header allowlist** (421 otherwise): `localhost`, `host.docker.internal`, IP literals, `LDRAW_NOVA_ALLOWED_HOSTS` | DNS rebinding (H2) | `app/web/backend/main.py` |
| Cross-site API requests rejected (403) | Malicious pages | `main.py` `same_origin_api` |
| Forbidden env var names (`PATH`, `LD_*`, `PYTHON*`, ...) | Code injection through Settings (M1) | `app/web/backend/environment_config.py` |
| `Content-Security-Policy: sandbox` and `nosniff` on agent-written files | Script running from the app origin (M2) | files router |
| Separate, spend-capped `JEV_OPENROUTER_API_KEY` | The main key leaking to agent code (M4) | `toolkit.jev_environment` |
| **Hash-locked deps** (`app/requirements.lock`, `--require-hashes`), digest-pinned base images, sha256-checked downloads | Supply chain | `app/Dockerfile` |
| Compose hardening: `cap_drop: ALL` plus 8 caps, `no-new-privileges`, 4 GB memory, 512 pids | Container escape blast radius | `app/docker-compose.yml` |

## Residual risks to know

- **Agent code has internet access.** A script from a prompt-injected agent can send out whatever it can read: the work folders and models of your builds, your parts lists. It can also read **the Jev key**, which is why it should be a separate key with a low cap.
- **The agent's own client is outside our control.** It runs on your computer with the access you gave it there; the sandbox covers only what it sends to `run_script`.
- **The database is out of the agent's reach.** The password is a root-only file (never an environment variable), the `agent` user is rejected on port 5432 by the same firewall step, and `db` has no published port on an internal network ([database.md](database.md)).
- **The firewall depends on a capability.** If the container starts without NET_ADMIN, Settings shows "Sandbox isolation: off", and the H1 path is open again.
- **No login.** Binding to `0.0.0.0` (`LDRAW_NOVA_WEB_BIND`) exposes everything to the LAN.
- **Dependency checks:** Dependabot opens weekly update pull requests, and the CI `audit` job fails on known vulnerabilities in runtime dependencies ([Testing and CI](testing-and-ci.md)).
