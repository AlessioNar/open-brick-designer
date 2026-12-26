# Coding agents over MCP

A coding agent such as Claude Code can design in Open Brick Designer. It runs outside the app, on its own account, and reaches your builds through an MCP server at `/mcp` (MCP is the open protocol that gives an agent tools). A whole model it makes arrives in the build as a **proposal**, which you keep or discard. The app runs no agent of its own: it answers quick changes itself ([request-lifecycle.md](request-lifecycle.md)) and offers a prompt to copy for anything bigger.

Backend paths below are relative to `app/web/backend/`.

## Setup

The server is off until you set a token:

1. Put `LDRAW_NOVA_MCP_TOKEN=<a long random value>` in `app/.env` and recreate the app container (`docker compose up -d`).
2. Register it in the agent. For Claude Code: `claude mcp add --transport http open-brick-designer http://127.0.0.1:8765/mcp --header "Authorization: Bearer <the same value>"`. Settings shows this command for your address.

Without a token in the app the endpoint answers 404; with a missing or wrong one in the request, 401. Any client that speaks streamable HTTP works. The agent needs no LLM key in the app, and its own client handles its cost and permissions.

To hand over a request, use **Copy a prompt for your coding agent** in the workspace's Requests tab. It names the build and its id.

## Tools

Defined in `mcp_server.py` (`TOOLS`). `INSTRUCTIONS` in the same file tells the agent which to use when.

| Tool | What it does |
|---|---|
| `find_parts` | Searches the LDraw parts library by number or description |
| `my_parts` | Searches the bricks you have free: parts of built sets and models are left out unless `include_built`; `place` limits it to the lists kept in one place |
| `list_builds`, `create_build` | The builds and their ids; a new empty build |
| `read_build` | The draft's revision and parts, up to 200 per call; opens a draft when there is none |
| `edit_build` | A batch of 1 to 100 edits as one undoable step; refused when the draft changed since it was read |
| `list_generators`, `run_generator` | The generators and their settings (templates by search); the result is a proposal |
| `run_script` | Runs Python with the toolkit in the sandbox, up to 900 seconds; files go in the build's `output/` |
| `check_model` | The toolkit's full check: syntax, structure, overlaps, connections, appearance |
| `render_model` | Up to 4 views of a model, as pictures the agent can look at |
| `propose_model` | Validates a whole model (a file a script wrote, or its text up to 4 MB) and leaves it as a proposal |
| `wait_for` | The result of a call that took longer than 45 seconds and answered with a job id |

No tool saves a version or deletes anything. Job ids live in memory, so a restart of the app forgets them.

The toolkit's guides (`instructions.md`, `docs/agent/`) and its command line (`./ldraw-agent`) are reachable from `run_script`; see [toolkit.md](toolkit.md). Reference search is one of its commands ([jev-and-search.md](jev-and-search.md)).

## Sandbox and isolation

Scripts written by an agent are the main risk. `sandbox.py` runs every toolkit command and script like this:

- **Unprivileged user.** The server runs as root in the container; these processes drop to the user `agent` with `setpriv`.
- **Clean environment.** A short allow-list of variables, the toolkit's own, and the Jev search key. LLM keys, the MCP token and the database password are not passed.
- **Limits.** CPU time follows the timeout, files are capped at 512 MB, a timeout kills the whole process group, and output is cut at 20,000 characters with the Jev key redacted.
- **No access to keys or the app.** `/config` is readable by root only. `app/entrypoint.sh` adds firewall rules that reject TCP from `agent` to the app's port, the database port and the Docker host. Settings, Advanced shows "Sandbox isolation: on" or "off" (`sandbox.isolation_status()`).
- **The internet stays open.** This is a known remaining risk; see [security.md](security.md).

Paths given to the tools must stay inside the build's own `output/` folder (`tools.resolve_path()`). A script itself is not confined to one build: every script runs as the same `agent` user, so it can reach the work folders of other builds and `generated/`. The agent's client runs on your computer with whatever access you gave it there; the app does not control that.

## How a proposal reaches a build

1. `propose_model` or `run_generator` calls `tools.propose()`. It copies the file, validates the copy with geometry checks, and calls `workspace.create_proposal()`. A model that fails the checks is still offered, with a warning.
2. The proposal is stored as `proposals/<id>.mpd` in the build's folder plus a record; the newest 20 are kept.
3. The open workspace looks for proposals every 20 seconds and when you return to the page. A card in the Requests tab shows the parts added, removed and moved, with **Keep in draft**, **Preview** and **Discard**. An empty build opens on the preview.
4. Keep replaces the draft as one undoable step. Saving a version stays your own, separate step ([workspace-and-editor.md](workspace-and-editor.md)).

`edit_build` changes the draft directly, through the same path and lock as the canvas (`editor.apply_edits()`), and each batch is one Undo.

## Adding a tool

- Write an async function in `mcp_server.py` with typed arguments and a docstring, which is what the agent reads, and add it to `TOOLS`. Wrap it in `_patient` if it can take longer than 45 seconds.
- Raise `ToolError` with a message the agent can act on. Turn an `HTTPException` from a router into one with `_error()`.
- Keep the set small and named after what a person wants. Do not add a tool that saves a version, deletes something or runs code outside `sandbox.run()`.
- Keep results short: lists are cut to `MAX_ROWS` or `MAX_ITEMS`.
- Cover it in `tests/test_mcp_server.py` and add a row to the table above.

## Testing it

Inside the container (see [testing-and-ci.md](testing-and-ci.md)):

```
cd /app/web/backend && pytest -q tests/test_mcp_server.py tests/test_sandbox.py tests/test_toolkit.py tests/test_workspace.py
```

## Related

- [workspace-and-editor.md](workspace-and-editor.md): drafts, proposals, undo.
- [security.md](security.md): the threat model.
- [Plan](../plans/active/agent-tools/PLAN.md): decisions and what is left.
