"""Mock git projects for the end-to-end tests.

A mock project is a real repo with a real bare `origin`, an `origin/main`, and a
clean working tree, which is what `orch2.py` expects (it diffs against
`origin/main` and runs `python3 -m pytest` in worktrees).
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

DEFAULT_FILES = {
    "README.md": "# mock project\n\nUsed by the delegAItor end-to-end tests.\n",
    "test_smoke.py": "def test_smoke():\n    assert True\n",
}


def git(args, cwd):
    return subprocess.run(
        ["git", "-c", "user.name=Mock", "-c", "user.email=mock@example.com", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
    )


def make_project(root: str | os.PathLike, files: dict[str, str] | None = None,
                 branch: str = "main") -> Path:
    """Create <root>/upstream.git + <root>/repo with one commit on origin/main."""
    root = Path(root)
    repo = root / "repo"
    if repo.exists():
        shutil.rmtree(repo)
    upstream = root / "upstream.git"
    if upstream.exists():
        shutil.rmtree(upstream)
    root.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", "--bare", "-b", branch, str(upstream)], check=True)
    subprocess.run(["git", "clone", "-q", str(upstream), str(repo)], check=True)
    git(["checkout", "-q", "-b", branch], repo)
    merged = {**DEFAULT_FILES, **(files or {})}
    for name, content in merged.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    git(["add", "-A"], repo)
    git(["commit", "-q", "-m", "initial"], repo)
    git(["push", "-q", "origin", branch], repo)
    git(["remote", "set-head", "origin", branch], repo)
    return repo


def commit_file(repo: Path, name: str, content: str, message: str = "update") -> None:
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    git(["add", "-A"], repo)
    git(["commit", "-q", "-m", message], repo)
