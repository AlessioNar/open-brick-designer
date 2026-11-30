"""tools/check_repo_size.py flags added big files and new images, and honours the allow-list."""
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import check_repo_size as guard  # noqa: E402


def run(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def make_repo(tmp_path):
    run(tmp_path, "init", "-q", "-b", "master")
    run(tmp_path, "config", "user.email", "t@example.com")
    run(tmp_path, "config", "user.name", "t")
    (tmp_path / "old.png").write_bytes(b"x" * 10)
    run(tmp_path, "add", "-A")
    run(tmp_path, "commit", "-q", "-m", "base")
    run(tmp_path, "checkout", "-q", "-b", "feature")
    return tmp_path


def test_flags_big_file_and_new_image_but_not_small_text(tmp_path):
    repo = make_repo(tmp_path)
    (repo / "big.bin").write_bytes(b"x" * (guard.LIMIT + 1))
    (repo / "render.png").write_bytes(b"x")
    (repo / "notes.md").write_text("fine")
    run(repo, "add", "-A")
    run(repo, "commit", "-q", "-m", "add")
    found = guard.problems("master", cwd=repo, allow=[])
    assert len(found) == 2
    assert any(line.startswith("big.bin") for line in found)
    assert any(line.startswith("render.png") for line in found)


def test_allow_list_and_existing_files_are_ignored(tmp_path):
    repo = make_repo(tmp_path)
    (repo / "old.png").write_bytes(b"y" * 20)                # changed, not added
    (repo / "fonts").mkdir()
    (repo / "fonts" / "a.png").write_bytes(b"x")
    run(repo, "add", "-A")
    run(repo, "commit", "-q", "-m", "change")
    assert guard.problems("master", cwd=repo, allow=["fonts/"]) == []
