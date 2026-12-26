# Builds, the workspace and the editor

A **build** is one model project with a list of saved versions (v1, v2, ...). The **workspace** is the page where the person works on a build: a 3D canvas with tools, a side panel with requests, parts and piece details, and a bar with the versions. The **editor** is the part that changes the model: every move, rotation, colour change, add and delete is a small operation applied to a JSON "plan", and the model file is rebuilt from the plan. The point of all this is that the person can edit freely, undo anything, and decide when a state becomes a saved version.

Owner decisions for this part are recorded in `docs/plans/done/build-workspace/CONTRACT.md`. Where code and that file differ, this page follows the code.

## How it works

### Builds, versions, draft, proposals

```mermaid
flowchart TB
  B["Build b-slug<br/>build.json: title, source"]
  B --> V["Versions v1, v2...<br/>data/generated/slug-vN.mpd + .png + .csv"]
  B --> D["Draft = the build's editor session<br/>plan.json, state.json, preview.mpd<br/>+ draft.json: base version, change counter"]
  B --> P["Proposals: coding agents, run_generator<br/>proposals/id.mpd + id.json, newest 20 kept"]
  D -- "Save as vN" --> V
  P -- "Keep in draft" --> D
  V -- "Branch from here" --> D
```

- **Build.** Stored in `data/builds/<slug>/build.json` (id `b-<slug>`, title, `source`, the id of its quick-change history). The `source.kind` records how it started: `generator` (with the generator id and parameters), `ai`, `import`, `editor` or `empty`. A model file in `data/generated` with no build folder is still listed as a "legacy build"; its `build.json` is written the first time anything acts on it (`builds.ensure()`).
- **Version.** An immutable model file `data/generated/<slug>-vN.mpd` with a preview picture and a parts list (BOM). There is no version table: the list is rebuilt by scanning the folder for `<slug>-vN.*` (`builds.group_versions()`, cached until the folder changes). MPD is LDraw's "multi-part document", a text file holding a model and its sub-models.
- **Draft.** The build's working copy. It is the build's editor session, so there is **one draft per build**, and every edit is written to the server at once (there is no separate autosave step). `draft.json` beside it remembers which version the draft started from and how far it has moved. Leaving the page keeps the draft. The number of **changes** shown in the UI is the net distance in undo steps from the starting point, so an edit followed by its undo counts as zero (`workspace.draft_summary()`, `workspace.touch_draft()`).
- **Save as vN.** Turns the draft into the next version. `save_version()` in `tools.py` checks the file, then a geometry check, the picture and the BOM follow in the background (`routers/editor.py` `save_version()` calls it). The file name is forced to `<slug>-vN.mpd`. It is refused when there are no changes or no bricks.
- **Proposal.** A whole model a coding agent made is not a new version. It waits as a proposal (`tools.propose()` calls `workspace.create_proposal()`), and the person previews it, keeps it or discards it. Keeping it replaces the draft's plan as one undoable step. See [agents-over-mcp.md](agents-over-mcp.md).
- **Regenerate** (generator builds only) replaces the draft with freshly generated output as one undoable step; manual edits are replaced and Undo brings them back.
- **With PostgreSQL** the draft record, proposal records and build records are kept in the database instead of JSON files (`pg_builds.py`); the plan and model files stay on disk. See [database.md](database.md).

### Pages and entry points

A build opens at `/build/:id` (`BuildPage.tsx`, which renders `components/workspace/Workspace.tsx`). `/new` creates an empty build and opens it. My Builds can import an `.mpd` or `.ldr` file as v1 of a new build (`POST /api/builds/{id}/import`). The page list and the frontend structure are in [frontend.md](frontend.md).

### The workspace layout

```
+----------------------------------------------------------+
| App bar (logo, My Builds, My Parts, My Sets, Settings)   |
+----------------------------------------------------------+
| TopBar: name, kind tag, status, download, undo/redo, save|
+------+-------------------------------------+-------------+
| Tool |                                     | Requests    |
| Rail |        CanvasPane (3D iframe)       | Parts Piece |
|      |                                     | Settings    |
+------+-------------------------------------+ Template    |
| BottomBar: version strip, parts check      +-------------+
+----------------------------------------------------------+
```

All files are in `app/web/frontend/src/components/workspace/`.

| Component | What it shows and does |
|---|---|
| `Workspace.tsx` | The frame. Builds the tab list: Requests always; Parts and Piece; Settings only for a generator build; Template only while "Make this a template" is open. A dot on Requests means a proposal waits; a dot on Piece means something is selected. Also the toast and the confirm dialog. On a phone the tabs open as a sheet from the bottom, without Parts and Piece. |
| `TopBar.tsx` | Build name (click to rename), a tag (Generator, Template, AI build, Imported), the status line, a download menu (model file, `.glb`, BOM), a "more" menu (Make this a template, Delete build), Undo, Redo, Discard draft and **Save as vN**. The status reads "v3 · draft, 4 changes · autosaved", "Viewing v2 · read-only", "Previewing a proposal", "New build · empty draft" or "v3 · saved". |
| `ToolRail.tsx` | Left rail: the six tools (select V, move M, rotate R, add B, paint P, delete Del) and the Edit / View / Player mode switch. Tools are disabled outside Edit mode or while a version is being viewed. |
| `CanvasPane.tsx` | The canvas iframe (`/viewer/editor.html?id=<slug>&mode=edit&theme=...`) and its overlays: a read-only banner with "Branch from here" or "Keep in draft" and "Back to draft", a reset-view button, the part count, "Step N of M" in Player mode, a chip describing the selection, and the empty-build card with "Describe it" and "Pick a part". |
| `RequestPanel.tsx`, `ProposalCard.tsx` | Waiting proposals and quick changes. See "The Requests tab" below. |
| `PartsPanel.tsx` | Search box, "Colour for new bricks" picker, a live "Missing from your collection" list, "Your parts" (owned, with what is left after this draft), and "Full library" (every LDraw part; not-owned parts are marked and still allowed). Clicking a part arms the add tool. |
| `PiecePanel.tsx` | The selected piece(s): name, colour swatches that recolour the selection, position and rotation (read-only numbers), Delete. |
| `SettingsPanel.tsx` | For generator builds: the generator's parameter form (`GeneratorForm.tsx`, or `BuildingEditor.tsx` for the building grammar, a component tree with preset chips) and a Regenerate button. Changing a setting does nothing until Regenerate is pressed. |
| `TemplatePanel.tsx` | "Make this a template": a quality check, a role-coloured preview with role corrections, a background derivation job with progress, and a card of the adjustable settings it found. Saving stores the template for this person. Backed by `routers/templates_api.py`. |
| `BottomBar.tsx` | The version strip (each version with origin badge, part count, parts-check mark and geometry-check result; click to view read-only; a "Draft on vN" entry while there are changes) and the **parts check**: "N of M owned", with a pop-up listing the missing parts. Resizable and collapsible. |
| `Splitter.tsx`, `useLayout.ts` | Drag, arrow keys, double-click reset and collapse for the side panel and the version strip. Sizes are kept in `localStorage` key `obd.ws.layout`. |

State and actions live in `src/workspace/useWorkspace.ts`; the components only render them. Its main pieces: `reloadAll()` refetches the build, workspace and parts check after a backend change; `onCanvasEvent()` handles the canvas messages ([frontend.md](frontend.md) lists the protocol); `viewVersion()`, `branch()`, `save()`, `discard()`, `regenerate()`, `keepProposal()`, `dropProposal()`, `previewProposal()` and `ask()` are the user actions. A selection on the canvas switches the side panel to Piece and back when it clears, except for "Show them" in the Requests tab.

## Editing on the canvas

The canvas page (`app/web/viewer/editor.js`) shows the model, one group per part, and sends **edit batches** to the backend. Operations the person can cause (`ldraw_tools/editor.py`, `PUBLIC_OPS`): `add`, `move`, `rotate`, `recolour`, `delete`, `snap`. A request holds at most 100 operations (`MAX_EDITS`). Internal operations that make one undo step out of a large change: `set_entry`, `insert`, `replace_plan` (used by Regenerate, text edits and Keep proposal).

**Mouse.**

- Click a part to select it (clicking again cycles through parts under the pointer). Shift-click adds to the selection. Ctrl-drag (or Cmd-drag) on empty space draws a rectangle that selects what is inside it.
- **Move tool.** Drag a coloured arrow handle to move along an axis. Movement snaps to the stud grid (20 LDU, one stud) vertically 8 LDU (one plate); hold Alt for free movement. Press on an already selected part and drag to carry the selection over the surface under the pointer: it follows the grid, lands on the ground or on top of whatever is below, and shows a green outline when the spot is clear and red when it overlaps another part. Esc cancels the drag.
- **Rotate tool.** Drag a ring handle. Steps are 15 degrees; Alt for free rotation.
- **Add tool.** Pick a part in the Parts tab, move the pointer over the model or the ground to see a ghost outline and a chip saying what it will snap to, click to place. The click sends the add together with a **snap** request in one batch (so one undo removes the part). If nothing can be snapped to, the part stays where it was dropped.
- **Paint tool.** Click a part to give it the chosen colour. **Delete tool.** Click a part to remove it.

**Snapping.** LDraw parts have connection points (studs, tubes, pins). A snap finds the nearest valid connection to the drop point and moves the part onto it, avoiding collisions. The fast version lives in `ldraw_tools/fastsnap.py`; it examines candidates nearest first and gives up after 0.25 seconds (`BUDGET_SECONDS`, environment variable `LDRAW_NOVA_SNAP_BUDGET`), in which case the canvas adds the part unsnapped. Anything the fast version does not cover falls back to the full `snap_report` in `ldraw_tools/connectivity.py`.

**Grid.** `H` switches between one-stud (20 LDU) and half-stud (10 LDU) steps for arrows, dragging and handles.

### Keyboard shortcuts

These work with the canvas focused (it takes focus when clicked) and are ignored while typing in a text field. Edit-only shortcuts do nothing in View or Player mode. The list is also in the canvas help panel (`?`, in `editor.html`).

| Keys | Action | Mode |
|---|---|---|
| `V` `M` `R` `B` `P` | Select, move, rotate, add, paint tool | Edit |
| `Delete` or `Backspace` | Delete the selection | Edit |
| `Ctrl+Z` | Undo | Edit |
| `Ctrl+Shift+Z` or `Ctrl+Y` | Redo | Edit |
| `Ctrl+S` | Save as the next version (sent to the workspace as `obd:shortcut`; also caught by the workspace page itself) | any |
| `Ctrl+A` | Select all | Edit |
| `Ctrl+C`, `Ctrl+V`, `Ctrl+D` | Copy, paste, duplicate. Each paste lands one stud further to the right of the camera. Sub-models, repeated runs and parts tilted about several axes are skipped and counted. | Edit |
| Arrow keys | Move the selection one stud (or half a stud) on the ground, relative to the camera view | Edit |
| `Page Up` / `Page Down` | Move the selection up or down one plate (8 LDU) | Edit |
| `Shift+Left` / `Shift+Right`, `[` / `]` | Turn the selection a quarter (90 degrees) about the vertical axis | Edit |
| `G` | Widen the selection to the whole sub-model the part sits in | Edit |
| `H` | Stud or half-stud grid | Edit |
| `F` | Frame the selection (or the whole model) | Edit, View |
| `Home` | Reset the view | Edit, View |
| `Esc` | Cancel a drag, or leave the add, paint or delete tool, or clear the selection; closes the help panel | Edit |
| `?` | Show or hide the shortcut list | any |
| `Space` | Play or pause | Player |
| `Left` / `Right` | Previous or next step | Player |
| `Home` / `End` | First or last step | Player |

The undo and redo buttons in the top bar do the same as `Ctrl+Z` and `Ctrl+Shift+Z`.

### Undo and redo

History lives on the server in `state.json` beside the plan (an undo stack and a redo stack), so it survives a page reload. `undo` and `redo` are endpoints (`POST .../editor/undo`, `.../redo`). The number of steps is shown on the buttons. While a version or proposal is being viewed, undo and redo are disabled.

Undo works on the draft as a whole, step by step; there is no per-entry undo. To go back to a saved version, open it in the version strip and press **Branch from here**: it replaces the draft with a fresh draft on that version and asks first when the draft has unsaved changes.

## The Requests tab

The Requests tab shows what waits for the person and takes quick changes in plain words.

**Proposals.** Each waiting proposal is a card with the parts added, removed and moved, any check warnings, and **Keep in draft**, **Preview** and **Discard**. The workspace looks for new ones every 20 seconds and when the window gets the focus. A build with no parts yet opens on the preview of its first proposal.

**Quick changes.** The text goes to `POST /api/builds/{id}/draft/describe`: rules, then at most one small model call ([request-lifecycle.md](request-lifecycle.md)). The answer has a route:

| Route | What the tab shows | What happens to the draft |
|---|---|---|
| `generator` / `edit` | What was built or changed ("roof colour: red -> blue"), the time, the cost if a model read it, any notes, and an **Undo** button on the latest answer | Applied at once as one undo step. A generator answer regenerates only while the draft still matches the generator; otherwise colour and removal words change the model in place, by role or by the canvas selection. |
| `clarify` | One question with quick-reply chips, and "Show them", which selects the parts the question is about on the canvas | Nothing changes. |
| `needs_ai` | That it is too big for a quick change, with **Copy a prompt for your coding agent** | Nothing changes. |

An understood edit is applied only when the whole message is one short edit command (`chat_routing.whole_edit_command()`). A reply or follow-up ("yes", "next", anything ending in "?") is answered with a question about this build instead of a guess. The server saves each turn in the build's history, so a question can be answered later; the tab lists only the requests of this visit.

With no requests yet, the tab offers three examples ("Build a small house", "Make the roof blue", "Add two more windows").

## Where the code is

| Path | What it is |
|---|---|
| `app/web/backend/builds.py` | Build records, version scanning, listing, `record_version()`, `ensure()`. |
| `app/web/backend/model_versions.py` | `diff()`: what changed between two versions, from their BOMs. |
| `app/web/backend/workspace.py` | Draft record and change counting, parts usage and the parts check, proposals. |
| `app/web/backend/routers/builds_api.py` | `/api/builds`: list, create, rename, delete, import; `/api/generators`. |
| `app/web/backend/routers/workspace_api.py` | `/workspace`, `/draft/*`, `/proposals/*`; `draft_describe()` handles quick changes. |
| `app/web/backend/routers/editor.py` | The editor API: read, edits, undo, redo; the per-plan lock; `open_session()`, `apply_edits()`, `replace_plan()`, `save_version()`. |
| `app/web/backend/routers/editor_palette.py` | Parts palette search. |
| `app/web/backend/chat_routing.py` | Follow-up detection, build-specific clarify text. |
| `app/web/backend/build_worker.py` | `get_editor_worker()`: a resident toolkit process just for edits, so edits never queue behind a long build. |
| `app/web/backend/tools.py` | `save_version()` and `propose()`. |
| `app/web/backend/mcp_server.py` | `read_build`, `edit_build`, `propose_model`: the same draft and proposals for a coding agent. |
| `ldraw_tools/editor.py`, `ldraw_tools/commands/editor.py` | The operations, history, rebuild, and `plan_delta()` for small answers. |
| `ldraw_tools/fastsnap.py`, `ldraw_tools/connectivity.py` | Snapping. |
| `app/web/frontend/src/components/workspace/`, `src/workspace/` | The workspace UI and its state. |
| `app/web/viewer/editor.js`, `editor-core.js`, `editor-scene.js` | The canvas. |

## Reference

### API

All routes are under `/api/builds/{id}` where `id` is the build slug.

| Endpoint | Purpose |
|---|---|
| `GET /workspace` | Everything the page needs: build summary, versions with parts check and geometry check, draft, generator source, proposals. |
| `POST /draft/open {version?, force?}` | Resume the draft, or start one from a version. Returns 409 with the change count if that would drop unsaved changes, unless `force`. |
| `POST /draft/save` | Save as the next version. 409 when there is nothing to save. |
| `POST /draft/discard` | Throw away the draft and restart it from its base version. |
| `POST /draft/regenerate {generator, params}` | New generated base into the draft, one undo step. |
| `POST /draft/describe {text, previous_text?, selection?, persist?}` | A quick change, as described above. |
| `GET /draft/parts-check` | The draft against all parts lists, minus what built sets and reservations hold. |
| `POST /proposals/{pid}/accept`, `POST /proposals/{pid}/discard`, `GET /proposals/{pid}.mpd` | Keep, discard, and the file for read-only preview. |
| `GET /editor` | The editor view: plan, revision, undo and redo depth, preview MPD, parts table. Starts the editor worker and warms the part geometry. |
| `POST /editor/edits {edits, base_revision, delta}` | Apply a batch. A stale `base_revision` is a 409 with the current revision. |
| `POST /editor/undo`, `POST /editor/redo` | Step back or forward. |
| `GET /editor/palette?query=&colour=&inventory_only=` | Palette search: substring match on code and description, every word must appear. |

### How an edit travels

1. The canvas shows the change immediately (optimistic), then sends `POST .../editor/edits` with `delta: true`.
2. The backend takes a per-plan lock, writes the batch, and sends it to the resident editor worker (`LDRAW_NOVA_EDITOR_WORKER=0` falls back to one CLI process per call).
3. The worker applies the operations to `plan.json`, rebuilds `preview.mpd`, and commits plan, state and preview together. If the rebuild fails, nothing is written.
4. With `delta`, the answer lists only the changed plan entries (`splices`), the new revision, the depths and the parts table; the canvas patches itself (`EditorCore.applyDelta`). Without it, or when the plan's shape changed, the whole view is sent.
5. The canvas posts `obd:changed`; the workspace refreshes the draft counter after 250 ms and the parts check after 800 ms.

Adds are queued in order and slide to their snapped place when the server answers; a refused add is removed with the reason (`obd:error`). If the plan changed elsewhere (a coding agent, another tab), the 409 makes the canvas re-read.

The plan JSON is the source of truth; the MPD is rebuilt from it. On a 1,124-part model the resident worker took a move from about 3.5 s to 105-200 ms and undo from about 4 s to 25-32 ms (`docs/plans/done/build-workspace/editor-performance.md`).

### Owned parts

When the person has parts lists, parts they lack are marked and counted as missing in the parts check, but never refused. "Available" is owned minus what the draft uses and what built sets and reservations hold (`workspace.available_parts()`). Details: [parts-and-collection.md](parts-and-collection.md).

## Changing it

- **Add an editor operation.** Define it in `ldraw_tools/editor.py` (validation, the inverse for history, and `PUBLIC_OPS`), cover it in `plan_delta()` in `ldraw_tools/commands/editor.py` if it changes entries in a new way, name it in the docstring of `edit_build` in `app/web/backend/mcp_server.py` so coding agents know it, and send it from `editor-core.js`.
- **Add a tool or shortcut.** Add the key to `TOOL_KEYS` or the keyboard handler in `app/web/viewer/editor.js`, a row in the help panel in `editor.html`, the button in `ToolRail.tsx`, and the row in the table above. Keep `Tool` in `src/workspace/types.ts` in step.
- **Add a workspace panel.** Add a tab in `Workspace.tsx` and a `Tab` value in `useWorkspace.ts`; put the logic in the hook, not the component.
- **Add a route or reply type.** Return it from `fast_path.describe()` (see [request-lifecycle.md](request-lifecycle.md)), keep the fields in `_persist_turn()`'s `keep` list, extend `Describe` in `src/api.ts`, and render it in `RequestPanel.tsx`.
- **Change how versions are numbered or found.** `builds.group_versions()` and `builds.next_version()`; everything else reads from them.
- Keep the draft rules: one draft per build, edits are never lost silently (confirm before anything replaces unsaved changes, as `draft/open` and Regenerate do), and every large change is one undo step.

## Testing it

| What | Command |
|---|---|
| Builds, drafts, proposals, workspace API | `cd app/web/backend && pytest -q tests/test_builds.py tests/test_workspace.py tests/test_editor_builds.py` |
| Editor API, delta answers, palette | `pytest -q tests/test_editor_api.py tests/test_editor_delta.py tests/test_editor_palette.py` (same folder) |
| Quick changes | `pytest -q tests/test_fast_path.py tests/test_workspace.py` |
| Editor operations and snapping (toolkit) | `uv run pytest tests/test_editor.py tests/test_editor_delta.py tests/test_editor_performance.py` from the repo root |
| Canvas maths | `cd app/web/viewer-deps && npm ci && npm run test:core` (`test/editor-core.test.mjs`, `test/editor-add.test.mjs`) |
| Canvas in a browser | `npm run test:canvas` in `app/web/viewer-deps` |

Backend tests need LeoCAD and the LDraw library, so they run inside the container (`pip install -r requirements-dev.txt` first); see [operations.md](operations.md).

## Related

- [frontend.md](frontend.md): app structure, the `obd:*` message protocol, styling.
- [request-lifecycle.md](request-lifecycle.md): how a typed request is handled.
- [agents-over-mcp.md](agents-over-mcp.md): the tools coding agents use, and proposals.
- [parts-and-collection.md](parts-and-collection.md): owned parts, reservations and the parts check.
- [data-and-storage.md](data-and-storage.md): where builds, drafts and versions live on disk.
- `docs/plans/done/build-workspace/CONTRACT.md`, `docs/plans/done/build-workspace/editor-performance.md`.
