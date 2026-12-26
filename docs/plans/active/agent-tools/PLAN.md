# Tools for coding agents instead of an embedded agent

Status: **Active**. Written 2026-12-26; the owner's decisions were made the same day. Phases 1, 2 and 5 are done (2026-12-26). **Left: phase 3**, a Claude Code plugin with the guides as skills. How it works now is in [docs/system/agents-over-mcp.md](../../../system/agents-over-mcp.md).

## Goal

Open Brick Designer stops running its own paid AI agent. It becomes the workspace (3D editor, builds, parts, sets, generators) and offers its abilities to the coding agent the person already uses, through MCP. The cheap fast path stays.

## Why

- About 3,800 of the backend's 19,200 lines host an LLM agent: the loop, providers, keys, budgets, approvals, sub-agents, history. Coding agents already do this and are maintained by others.
- The valuable part, `ldraw_tools` (about 19,000 lines), is independent of it. `bench/run.py` already drives it with Claude Code and never touches the embedded agent.
- The handover exists: agent work arrives as a proposal, and stale edits are refused.

What this does not fix: model quality. That depends on the toolkit and the guides, so the owner tries the plugin on real builds before anything is deleted.

## Target

```mermaid
flowchart LR
  P[Person] --> UI[App: 3D editor, builds, parts, sets]
  P --> CA[Coding agent + our plugin]
  CA -->|MCP, token| M["/mcp in the backend"]
  UI --> API[Backend]
  M --> API
  API --> FP[Fast path: rules, one cheap LLM call, generators]
  API --> TK[Toolkit, LeoCAD, sandbox]
```

| Stays | Gone (phase 5) |
|---|---|
| Fast path and its one small model call | Agent loop, sub-agents, planner prompt |
| Sandbox, now for scripts sent over MCP | Budgets, per-tool approvals, chat streaming |
| Proposals, drafts, versions, undo | Provider and model settings, except one key and model for the fast path |
| Toolkit guides, as plugin skills | Chat page, agent form, worker cards |

## Rules for the tool set

- At most about 12 tools, named after what the person wants. Not one per endpoint, and no "run any command" tool.
- A whole model arrives as a proposal. No tool saves a version or deletes anything.
- Files do not cross the boundary: the agent's disk and the container are separate, so models and scripts travel as text and renders as images.
- Code runs only in the container's sandbox.
- Results stay well below 25,000 tokens, Claude Code's default limit for one MCP result.
- Standard MCP only, so other clients work too. The plugin is a convenience for Claude Code.

## Phases

Each phase is one or a few pull requests, and the app works after each.

### 1. MCP server beside the current agent (done)

`/mcp` in the backend, off without a token: `find_parts`, `list_builds`, `read_build`, `edit_build`, `propose_model`. Publishing no longer needs a chat.

**Done when** a Claude Code session recolours a part in a real build and leaves a proposal that can be kept in the app.

### 2. Enough tools to build a model from nothing (done)

| Tool | Reuses |
|---|---|
| `create_build` | `builds.create()` |
| `list_generators`, `run_generator` | `generator_bridge`, `build_worker`; the result is a proposal |
| `my_parts` | `parts_steering`, the search behind today's `my_parts` |
| `run_script` | `sandbox.run()`: Python with `ldraw_tools` in the build's work folder; returns output and a file list |
| `check_model` | `ldraw-agent validate --geometry` and the appearance checks |
| `render_model` | `ldraw-agent render`, returned as images |

Reference search (`discover`) stays reachable from `run_script` at first. It gets its own tool only if transcripts show agents need it.

**Done when** an agent with only these tools delivers the `city-car` brief as a proposal, having looked at its own renders.

### 3. Claude Code plugin (left)

A `plugin/` folder: the manifest, `.mcp.json` for `http://127.0.0.1:8765/mcp` with the token from plugin configuration, and skills made from `instructions.md` and `docs/agent/` (about 26,000 words together), which move here as the only copy. One short skill to start, then one per subject (buildings, vehicles, spaceships, Technic, snapping, validation), loaded when needed. The guides need rewriting where they assume a shell in the repo.

**Done when** a fresh machine needs only the app, the plugin and the token.

### 4. Try it on real builds

No benchmark: the owner builds two or three models they actually want with the plugin, for example a car, a building and a change to an existing build. What goes wrong is fixed in the tools or the guides.

**Done when** the owner says the embedded agent is no longer needed.

### 5. Remove the embedded agent (done 2026-12-26)

The agent modules, their tests and screens are deleted. A request that is too big for the fast path offers a prompt to copy into the coding agent. Settings has one model and its provider key. Old agent chats stay on disk and in the database, but no screen shows them. LiteLLM stays while the fast path uses it.

## Risks

| Risk | Answer |
|---|---|
| Another local program calls `/mcp` | Token required, off by default, published on 127.0.0.1 only |
| Prompt injection from an imported model or document | Tools can only edit a draft (undoable) or propose. The agent's own client still has the person's disk, which we do not control |
| People without a coding agent lose the AI | The fast path, generators and editor remain. This is the real product cost, see decision 1 |
| The app cannot start an agent | Accept it. Claude Code's channels could push work into a session but are a research preview, so nothing here depends on them |

## Decisions

1. **The app may require a coding agent for complex models:** yes.
2. **Agents may edit the draft directly as well as propose:** yes, both. Each batch is one undo step.
3. **Benchmark before removing the embedded agent:** no. The owner judges on real builds (phase 4).
4. **Where the agent guides live:** in the plugin, as the only copy. `instructions.md` and `docs/agent/` move there in phase 3. Until then they stay in the repository and are read from scripts.
