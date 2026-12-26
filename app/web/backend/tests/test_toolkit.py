"""Integration with the real sibling toolkit, library, CLI and renderer."""
import asyncio

import pytest

import builds
import environment_config
import sandbox
import settings
import toolkit
import tools


def test_workspace_is_standalone_layout_with_its_own_output(ctx):
    other, _ = builds.create(ctx.store, "other", None)
    cwd = toolkit.workspace(ctx.store, ctx.key)
    cwd2 = toolkit.workspace(ctx.store, ctx.store.build_key(other))
    assert (cwd / "output").resolve() == ctx.work_dir.resolve()
    assert (cwd2 / "output").resolve() != (cwd / "output").resolve()
    assert (cwd / "data/ldraw-info.db").resolve() == settings.TOOLKIT_DIR / "data/ldraw-info.db"
    assert tools.resolve_path(ctx, "output/plan.json") == ctx.work_dir / "plan.json"
    with pytest.raises(tools.ToolError):
        tools.resolve_path(ctx, str(settings.TOOLKIT_DIR / "instructions.md"))
    (ctx.work_dir / "escape").symlink_to(settings.TOOLKIT_DIR)
    with pytest.raises(tools.ToolError):
        tools.resolve_path(ctx, "output/escape/instructions.md")


def test_jev_uses_typesafe_key_else_routes_the_openrouter_key(monkeypatch):
    saved = {}
    monkeypatch.setattr(environment_config, "snapshot", lambda: saved)
    assert toolkit.jev_environment() == {}
    saved["OPENROUTER_API_KEY"] = "or-key"
    assert toolkit.jev_environment() == {"TYPESAFE_API_KEY": "or-key", **toolkit.OPENROUTER_JEV}
    saved["TYPESAFE_API_KEY"] = "ts-key"
    assert toolkit.jev_environment() == {"TYPESAFE_API_KEY": "ts-key"}


def test_jev_key_order_typesafe_then_separate_jev_key_then_main_key(monkeypatch):
    saved = {"OPENROUTER_API_KEY": "main-key", "JEV_OPENROUTER_API_KEY": "jev-key", "TYPESAFE_API_KEY": "ts-key"}
    monkeypatch.setattr(environment_config, "snapshot", lambda: saved)
    assert toolkit.jev_environment() == {"TYPESAFE_API_KEY": "ts-key"} and toolkit.jev_source() == "typesafe"
    del saved["TYPESAFE_API_KEY"]
    assert toolkit.jev_environment() == {"TYPESAFE_API_KEY": "jev-key", **toolkit.OPENROUTER_JEV}
    assert toolkit.jev_source() == "jev_openrouter"
    saved["JEV_OPENROUTER_API_KEY"] = "  "
    assert toolkit.jev_environment() == {"TYPESAFE_API_KEY": "main-key", **toolkit.OPENROUTER_JEV}
    assert toolkit.jev_source() == "openrouter"
    del saved["OPENROUTER_API_KEY"]
    assert toolkit.jev_environment() == {} and toolkit.jev_source() == "none"


def test_key_overrides_only_typesafe_reach_tools_and_output_is_redacted(ctx, monkeypatch):
    monkeypatch.setattr(environment_config, "snapshot", lambda: {"TYPESAFE_API_KEY": "jev-test-private", "OPENAI_API_KEY": "provider-private"})
    result = asyncio.run(tools.run_python(ctx, "import os\nprint(os.environ.get('TYPESAFE_API_KEY'))\nprint('provider-present', 'OPENAI_API_KEY' in os.environ)\nimport ldraw_tools, ldraw\nprint(ldraw.__file__)"))
    assert "exit code 0" in result, result
    assert "[redacted]" in result and "provider-present False" in result
    assert "jev-test-private" not in result
    assert "site-packages/ldraw" in result


def test_toolkit_library_override_and_writable_cache(ctx, monkeypatch):
    monkeypatch.setattr(environment_config, "snapshot", lambda: {"LDRAW_DIR": "/custom/library"})
    env = toolkit.environment()
    assert env["LDRAW_DIR"] == "/custom/library"
    assert env["XDG_CACHE_HOME"] == str(settings.TOOLKIT_DIR / ".cache")
    result = asyncio.run(sandbox.run(["test", "-w", env["XDG_CACHE_HOME"]], ctx.work_dir, 30))
    assert result.exit_code == 0
