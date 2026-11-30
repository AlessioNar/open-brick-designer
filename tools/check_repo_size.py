"""Fail when a change adds a file over 1 MB or a new PNG/JPG render (the repo is already 163 MB).

    python tools/check_repo_size.py origin/master      # what this branch adds compared with master

Only files ADDED since the merge base are checked; existing files are never flagged.
Paths allowed on purpose go in tools/repo-size-allowlist.txt, one prefix per line (# starts a comment).
See issue #240 for the numbers behind this.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

LIMIT = 1024 * 1024
IMAGES = (".png", ".jpg", ".jpeg", ".gif", ".webp")
ALLOWLIST = Path(__file__).with_name("repo-size-allowlist.txt")


def git(*args: str, cwd: Path | None = None) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


def allowed_prefixes(path: Path = ALLOWLIST) -> list[str]:
    if not path.is_file():
        return []
    lines = (line.split("#", 1)[0].strip() for line in path.read_text().splitlines())
    return [line for line in lines if line]


def added_files(base: str, cwd: Path | None = None) -> list[str]:
    out = git("diff", "--name-only", "--diff-filter=A", f"{base}...HEAD", cwd=cwd)
    return [line for line in out.splitlines() if line]


def problems(base: str, cwd: Path | None = None, allow: list[str] | None = None) -> list[str]:
    allow = allowed_prefixes() if allow is None else allow
    found = []
    for name in added_files(base, cwd):
        if any(name.startswith(prefix) for prefix in allow):
            continue
        size = int(git("cat-file", "-s", f"HEAD:{name}", cwd=cwd).strip())
        if size > LIMIT:
            found.append(f"{name}: {size / 1048576:.1f} MB is over the 1 MB limit")
        elif name.lower().endswith(IMAGES):
            found.append(f"{name}: new image; renders and screenshots bloat the repo")
    return found


def main(argv: list[str]) -> int:
    base = argv[1] if len(argv) > 1 else "origin/master"
    found = problems(base)
    for line in found:
        print(f"::error::{line}")
    if found:
        print(f"\n{len(found)} file(s) added that the size guard rejects. If one is needed, add its path to "
              "tools/repo-size-allowlist.txt in the same change and say why in the PR.")
        return 1
    print("No oversized or new image files added.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
