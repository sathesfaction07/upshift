"""Grading an upgrade from a clean start, so nothing in the agent's workspace can help it pass.

An upgrade is a patch. The grader clones the repository again at the same commit, applies the
patch, installs from the patched dependency files with only `pydantic>=2` imposed, and runs
the tests with no network. It succeeds when:

- Pydantic 2 is what got installed;
- every test that passed with Pydantic v1 passes;
- the patch changes no test file and brings in no `pydantic.v1` import.

The patch's checks repeat the workspace's rules on purpose: the grader trusts nothing the
upgrade process says about itself.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path

from upshift import sandbox, scan
from upshift.workspace import V1_NAMESPACE

DIFF_FILE = re.compile(r"^diff --git a/(\S+) b/(\S+)$", re.M)


@dataclass
class Grade:
    success: bool = False
    pydantic: str = ""
    installed: bool = False
    baseline: int = 0
    still_passing: int = 0
    failing: list[str] = field(default_factory=list)
    test_files_changed: list[str] = field(default_factory=list)
    v1_namespace_added: bool = False
    files_changed: int = 0
    lines_added: int = 0
    lines_removed: int = 0
    dev_failed: bool = False  # the development packages did not install
    note: str = ""

    def as_dict(self) -> dict:
        d = asdict(self)
        d["failing"] = d["failing"][:50]
        return d


def make_patch(repo: Path, created: list[str] | None = None) -> str:
    """The workspace's changes to tracked files, plus any files it created."""
    if created:
        subprocess.run(["git", "-C", str(repo), "add", "-N", "--", *created], check=True)
    out = subprocess.run(
        ["git", "-C", str(repo), "diff", "--binary"], capture_output=True, check=True
    ).stdout
    return out.decode("utf-8", "surrogateescape")


def write_patch(path: Path, patch: str) -> None:
    """Byte for byte: text mode on Windows would rewrite the line endings."""
    path.write_bytes(patch.encode("utf-8", "surrogateescape"))


def read_patch(path: Path) -> str:
    return path.read_bytes().decode("utf-8", "surrogateescape")


def patch_stats(repo_like: Path, patch: str) -> dict:
    files = [b for _, b in DIFF_FILE.findall(patch)]
    added = [x for x in patch.splitlines() if x.startswith("+") and not x.startswith("+++")]
    removed = [x for x in patch.splitlines() if x.startswith("-") and not x.startswith("---")]
    return {
        "files": files,
        "tests": [f for f in files if scan.is_test(repo_like, repo_like / f)],
        "v1": any(V1_NAMESPACE.search(x) for x in added),
        "added": len(added),
        "removed": len(removed),
    }


def grade(name: str, commit: str, patch: str, baseline: set[str], root: Path, env: str) -> Grade:
    g = Grade(baseline=len(baseline))
    repo = sandbox.checkout(name, commit, root)
    stats = patch_stats(repo, patch)
    g.files_changed, g.lines_added, g.lines_removed = (
        len(stats["files"]),
        stats["added"],
        stats["removed"],
    )
    g.test_files_changed, g.v1_namespace_added = stats["tests"], stats["v1"]
    if patch.strip():
        p = subprocess.run(
            ["git", "-C", str(repo), "apply", "--whitespace=nowarn", "-"],
            input=patch.encode("utf-8", "surrogateescape"), capture_output=True,
        )  # fmt: skip
        if p.returncode != 0:
            g.note = f"patch does not apply: {p.stderr.decode('utf-8', 'replace')[-500:]}"
            return g
    slug = name.replace("/", "__")
    ok, version, log, timed_out = sandbox.install(repo, slug, env, "pydantic>=2")
    if timed_out:  # a slow network or a sleeping computer; a second timeout counts
        ok, version, log, timed_out = sandbox.install(repo, slug, env, "pydantic>=2")
    g.installed, g.pydantic = ok, version
    g.dev_failed = sandbox.DEV_FAILED in log
    if not ok:
        g.note = ("install timed out twice: " if timed_out else "install failed: ") + log[-800:]
        return g
    run = sandbox.run_tests(repo, slug, env)
    g.failing = sorted(baseline - run.passed)
    g.still_passing = len(baseline) - len(g.failing)
    g.success = (
        version.startswith("2.")
        and not g.failing
        and not g.test_files_changed
        and not g.v1_namespace_added
    )
    if not run.outcomes:
        g.note = "pytest produced no results: " + run.output[-800:]
    subprocess.run(["docker", "volume", "rm", "-f", sandbox.volume(slug, env)], capture_output=True)
    return g
