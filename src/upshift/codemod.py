"""The codemod baseline: bump-pydantic, the Pydantic team's own migration tool.

It runs in the runner container like everything else that touches a repository, with its own
environment kept in a volume. Its changes to test files are reverted, so that the codemod and
the agent are held to the same rule: tests stay as they were.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from upshift import sandbox, scan

TOOLS_VOLUME = "upshift-tools"
BUMP_PYDANTIC = "bump-pydantic==0.8.0"


def run(repo: Path) -> dict:
    script = (
        "set -e; "
        "[ -x /tools/bin/bump-pydantic ] || "
        f"(python -m venv /tools && /tools/bin/pip install -q '{BUMP_PYDANTIC}'); "
        "/tools/bin/bump-pydantic ."
    )
    p = subprocess.run(
        [
            "docker", "run", "--rm", "--memory", sandbox.MEMORY,
            "-v", f"{TOOLS_VOLUME}:/tools", "-v", f"{sandbox.docker_path(repo)}:/src",
            "-w", "/src", sandbox.IMAGE, "sh", "-c", script,
        ],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1200,
    )  # fmt: skip
    reverted = revert_tests(repo)
    changed = changed_files(repo)
    return {"ok": p.returncode == 0, "files_changed": changed, "test_files_reverted": reverted,
            "log": (p.stdout + p.stderr)[-1500:]}  # fmt: skip


def changed_files(repo: Path) -> list[str]:
    out = subprocess.run(
        ["git", "-C", str(repo), "diff", "--name-only"], capture_output=True, text=True
    ).stdout
    return [x for x in out.splitlines() if x]


def revert_tests(repo: Path) -> list[str]:
    tests = [f for f in changed_files(repo) if scan.is_test(repo, repo / f)]
    if tests:
        subprocess.run(["git", "-C", str(repo), "checkout", "-q", "--", *tests], check=True)
    return tests
