# Tools for coding agents instead of an embedded agent

Status: **Active**, waiting for the owner's decisions below. Written 2026-12-26.

## Goal

Open Brick Designer stops running its own paid AI agent. It becomes the workspace (3D editor, builds, parts, sets, generators) and offers its abilities to the coding agent the person already uses, through MCP. The cheap fast path stays.

## Why

- About 3,800 of the backend's 19,200 lines host an LLM agent: the loop, providers, keys, budgets, approvals, sub-agents, history. Coding agents already do this and are maintained by others.
- The valuable part, `ldraw_tools` (about 19,000 lines), is independent of it. `bench/run.py` already drives it with Claude Code and never touches the embedded agent.
- The handover exists: agent work arrives as a proposal, and stale edits are refused.

What this does not fix: model quality. That depends on the toolkit and the guides, so the benchmark decides whether we may delete anything.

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

| Stays | Goes (phase 5) |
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

### 1. MCP server beside the current agent

`/mcp` in the backend, off without a token: `find_parts`, `list_builds`, `read_build`, `edit_build`, `propose_model`. Publishing no longer needs a chat.

**Done when** a Claude Code session recolours a part in a real build and leaves a proposal that can be kept in the app.

### 2. Enough tools to build a model from nothing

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

### 3. Claude Code plugin

A `plugin/` folder: the manifest, `.mcp.json` for `http://127.0.0.1:8765/mcp` with the token from plugin configuration, and skills made from `instructions.md` and `docs/agent/` (about 26,000 words together). One short skill to start, then one per subject (buildings, vehicles, spaceships, Technic, snapping, validation), loaded when needed. The guides need rewriting where they assume a shell in the repo.

**Done when** a fresh machine needs only the app, the plugin and the token.

### 4. Benchmark: the gate

Add two arms to `bench/`: the embedded agent and the plugin. Same model, same briefs, blind visual scoring with the existing rubric.

| Size | Runs per arm | Spending cap, both arms |
|---|---|---|
| Small: round 1, one model, one repeat | 4 | 52 USD |
| Full protocol: round 1, two models, two repeats | 16 | 208 USD |

These are the briefs' caps, not estimates. The small size has no repeats, so it shows a clear loss but cannot settle a close result.

**Go** if the plugin is at least level on checks passed and visual score. **No-go**: keep both, fix what the transcripts show, run again.

### 5. Remove the embedded agent

Only after a go. In order: hide the AI switch and replace "Ask the AI" with a prompt to copy into the coding agent; delete the agent modules, their tests and screens; reduce Settings to the fast path's key and model; keep old chats readable. LiteLLM stays while the fast path uses it.

## Risks

| Risk | Answer |
|---|---|
| Another local program calls `/mcp` | Token required, off by default, published on 127.0.0.1 only |
| Prompt injection from an imported model or document | Tools can only edit a draft (undoable) or propose. The agent's own client still has the person's disk, which we do not control |
| People without a coding agent lose the AI | The fast path, generators and editor remain. This is the real product cost, see decision 1 |
| The app cannot start an agent | Accept it. Claude Code's channels could push work into a session but are a research preview, so nothing here depends on them |
| Two agents during phases 1 to 4 | No new features for the embedded agent in that time, only fixes |

## Decisions for the owner

1. **May the app require a coding agent for complex models?** Recommended: yes. It is the point of the change.
2. **May agents edit the draft directly, or only propose?** Recommended: both, as in phase 1. Each batch is one undo step.
3. **Which benchmark size?** Recommended: small first, the full one only if the result is close.
4. **Where do the guides live?** Recommended: moved into the plugin as the only copy, with the embedded agent reading them there until phase 5.
