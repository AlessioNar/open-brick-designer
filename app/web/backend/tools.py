"""What the app and MCP do with a build's work folder: run the toolkit and scripts in the sandbox, save a version, and
leave a proposal.

  /data/generated/             saved models (flat) and their previews: My Builds
  /data/builds/<slug>/output/  the build's work folder: scripts, plans, scratch files
"""
from __future__ import annotations

import asyncio
import json
import shutil
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

import builds
import gallery
import sandbox
import settings
import store as store_module
import toolkit
from leocad_render import bom_path_for, snapshot_path_for
from paths import safe_join
from store import ChatStore


class ToolError(Exception):
    """A message for the caller: it can fix its call and try again."""


@dataclass
class ToolContext:
    key: str                  # the build's workspace key, b-<slug>
    store: ChatStore

    @property
    def work_dir(self) -> Path:
        return self.store.work_dir(self.key)


def resolve_path(ctx: ToolContext, path: str) -> Path:
    """A path inside the build's own work folder: relative to it, or written as output/... or absolute."""
    path = (path or "").strip()
    if any(p.startswith(".") for p in Path(path).parts if p not in (".", "..")):
        raise ToolError("Hidden configuration and runtime files are not accessible")
    root = str(ctx.work_dir)
    if path == root or path.startswith(root + "/"):
        path = path[len(root):].lstrip("/")
    elif path == "output" or path.startswith("output/"):
        path = path.removeprefix("output").lstrip("/")
    elif path.startswith("/"):
        raise ToolError(f"{path} is outside the build's folder; use output/...")
    found = safe_join(ctx.work_dir, path)
    if found is None:
        raise ToolError(f"{path} escapes the build's folder")
    return found


async def run_command(ctx: ToolContext, argv: list[str], timeout: int) -> sandbox.RunResult:
    jev = toolkit.jev_environment()
    return await sandbox.run(argv, toolkit.workspace(ctx.store, ctx.key), timeout=max(1, min(timeout, 1800)),   # also links output/ and the toolkit
                             env_extra={**toolkit.environment(), **jev}, secrets=(jev.get("TYPESAFE_API_KEY", ""),))


async def run_python(ctx: ToolContext, code: str, timeout: int = 60) -> str:
    scripts = ctx.work_dir / "generators"
    scripts.mkdir(parents=True, exist_ok=True)
    script = scripts / f"run-{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}.py"
    script.write_text(code, encoding="utf-8")
    sandbox.give_to_agent(scripts)
    sandbox.give_to_agent(script)
    return (await run_command(ctx, ["python3", str(script)], timeout)).as_text()


_background: set = set()      # strong references to the checks running after a quick save


def check_path_for(model: Path) -> Path:
    """The sidecar holding a saved version's background check: {"status": "checking"|"ok"|"warnings"|"failed", "warnings": [...]}."""
    return model.with_name(model.stem + ".check.json")


def read_check(model: Path) -> dict | None:
    try:
        return json.loads(check_path_for(model).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


async def _finish_checks(ctx: ToolContext, target: Path, revision: Path, review: Path) -> None:
    """The heavy half of a save, after the version exists: the geometry and connectivity check, then the preview render
    and the parts list. The result lands in the version's sidecar (read_check); a failure here never removes the version."""
    sidecar = check_path_for(target)
    try:
        report = review / "geometry.json"
        run = await run_command(ctx, ["./ldraw-agent", "validate", str(revision), "--geometry", "--detail", "summary",
                                      "--report", str(report)], 1800)
        status, warnings = "failed", ["The geometry check could not finish."]
        if run.exit_code in (0, 1) and report.is_file():
            diagnostics = json.loads(report.read_text(encoding="utf-8")).get("diagnostics") or []
            warnings = [str(d.get("message")) for d in diagnostics if d.get("severity") in ("error", "warning")][:6]
            status = "failed" if run.exit_code == 1 else ("warnings" if warnings else "ok")
        sidecar.write_text(json.dumps({"status": status, "warnings": warnings, "checked_at": time.time()}), encoding="utf-8")
        gallery.publishing.add(target.resolve())
        try:
            rendered = await run_command(ctx, ["./ldraw-agent", "render", str(target), "--outdir", str(review), "--views", "home"], 600)
        finally:
            gallery.publishing.discard(target.resolve())
        image, bom = review / "home.png", review / "leocad-bom.csv"
        if rendered.exit_code == 0 and image.exists() and bom.exists():
            shutil.copyfile(image, snapshot_path_for(target))
            shutil.copyfile(bom, bom_path_for(target))
    except Exception as exc:  # noqa: BLE001 - background work: report it on the version, never raise
        try:
            sidecar.write_text(json.dumps({"status": "failed", "warnings": [f"The check stopped: {exc}"], "checked_at": time.time()}), encoding="utf-8")
        except OSError:
            pass


async def _checked(ctx: ToolContext, path: str, *flags: str) -> tuple[bytes, Path, Path, bool]:
    """Capture a model file and validate that copy: (its bytes, the copy, the review folder, passed)."""
    source = resolve_path(ctx, path)
    if not source.is_file() or source.suffix.lower() not in {".mpd", ".ldr"}:
        raise ToolError("Give a self-contained .mpd or .ldr from the build's output folder")
    if source.stat().st_size > 32 * 1024 * 1024:
        raise ToolError("The model exceeds the 32 MB limit")
    data = source.read_bytes()
    if not any(line.lstrip().startswith(b"1 ") for line in data.splitlines()):
        raise ToolError("Add at least one brick before saving a version")
    review = ctx.work_dir / "publication" / uuid.uuid4().hex[:12]
    review.mkdir(parents=True)
    sandbox.give_to_agent(review.parent)
    sandbox.give_to_agent(review)
    revision, report = review / "model.mpd", review / "validation.json"
    revision.write_bytes(data)
    run = await run_command(ctx, ["./ldraw-agent", "validate", str(revision), *flags, "--detail", "summary", "--report", str(report)], 1800)
    if run.exit_code not in (0, 1) or not report.is_file():
        raise ToolError("The model could not be checked, so nothing was saved.\n" + run.as_text()[-1500:])
    return data, revision, review, run.exit_code == 0


def _warnings(passed: bool) -> list[str]:
    return ["Physical buildability is not proven.", *([] if passed else ["The model failed its checks and needs repair."])]


async def save_version(ctx: ToolContext, path: str, slug: str) -> dict:
    """The model becomes the build's next version. The file's syntax and structure are checked first (about a second); the
    geometry check, the preview and the parts list finish in the background and show on the version (read_check)."""
    data, revision, review, passed = await _checked(ctx, path)
    settings.GENERATED_DIR.mkdir(parents=True, exist_ok=True)
    target = settings.GENERATED_DIR / f"{slug}-v{builds.next_version(slug)}.mpd"      # no await between the number and the write
    target.write_bytes(data)
    ref = ctx.store.add_model(ctx.key, slug, target, _warnings(passed), origin="editor")
    builds.touch(ctx.store, slug)
    check_path_for(target).write_text(json.dumps({"status": "checking", "warnings": []}), encoding="utf-8")
    task = asyncio.get_running_loop().create_task(_finish_checks(ctx, target, revision, review))
    _background.add(task)
    task.add_done_callback(_background.discard)
    return ref


async def propose(ctx: ToolContext, path: str) -> dict:
    """The model waits in its build as a proposal: the person keeps it in the draft, previews it or discards it."""
    import workspace                     # lazy: both import this module's siblings
    from routers import editor
    data, _, _, passed = await _checked(ctx, path, "--geometry")
    slug = ctx.key[len(store_module.BUILD_PREFIX):]
    builds.ensure(ctx.store, slug)
    session, files = editor._session(ctx.store, ctx.key), builds.versions(slug)
    base = session[2] if session else (files[-1]["path"].read_text(encoding="utf-8", errors="replace") if files else "")
    record = workspace.create_proposal(ctx.store, slug, data.decode("utf-8", errors="replace"), base, _warnings(passed))
    return {"proposal": record["id"], "build": slug, "summary": record["summary"], "checks_passed": passed, "warnings": _warnings(passed),
            "message": "The model waits for review in the build. It is not a version: the person keeps it in their draft or discards it."}
