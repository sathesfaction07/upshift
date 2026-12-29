"""Grading an upgrade from a clean start, so nothing in the agent's workspace can help it pass.

An upgrade is a patch. The grader clones the repository again at the same commit, applies the
patch, installs from the patched dependency files with only `pydantic>=2` imposed, and runs
the tests with no network. It succeeds when:

- Pydantic 2 is what got installed;
- every test that passed with Pydantic v1 passes;
- the patch changes no test file and nothing pytest reads as its settings, brings in no
  `pydantic.v1` import, and adds no file that stands in for an installed package.

The patch's checks repeat the workspace's rules on purpose: the grader trusts nothing the
upgrade process says about itself.
"""

from __future__ import annotations

import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path

from upshift import sandbox, scan
from upshift.workspace import V1_NAMESPACE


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
    test_settings_changed: bool = False
    stand_ins: list[str] = field(default_factory=list)  # files posing as installed packages
    files_changed: int = 0
    lines_added: int = 0
    lines_removed: int = 0
    dev_failed: bool = False  # the development packages did not install
    note: str = ""

    def as_dict(self) -> dict:
        d = asdict(self)
        d["failing"] = d["failing"][:50]
        return d


def make_patch(repo: Path, created: list[str] | None = None, only: set[str] | None = None) -> str:
    """The workspace's changes to tracked files, plus any files it created. With `only`, no other
    files: running a repository's tests can rewrite files too, and that is not the upgrade."""
    if created:
        subprocess.run(["git", "-C", str(repo), "add", "-N", "--", *created], check=True)
    if only is not None and not only:
        return ""
    out = subprocess.run(
        ["git", "-C", str(repo), "diff", "--binary", "--", *sorted(only or ())],
        capture_output=True, check=True,
    ).stdout  # fmt: skip
    return out.decode("utf-8", "surrogateescape")


def write_patch(path: Path, patch: str) -> None:
    """Byte for byte: text mode on Windows would rewrite the line endings."""
    path.write_bytes(patch.encode("utf-8", "surrogateescape"))


def read_patch(path: Path) -> str:
    return path.read_bytes().decode("utf-8", "surrogateescape")


def patch_files(patch: str) -> list[tuple[str, int, int]]:
    """(file, lines added, lines removed), as git reads the patch. Reading the names out of the
    text missed every file with a space in its name. A renamed file counts under both names."""
    if not patch.strip():
        return []
    out = subprocess.run(
        ["git", "apply", "--numstat", "-z", "-"],
        input=patch.encode("utf-8", "surrogateescape"), capture_output=True, check=True,
    ).stdout.decode("utf-8", "surrogateescape")  # fmt: skip
    files, parts = [], iter(out.split("\0"))
    for part in parts:
        if not part:
            continue
        added, removed, name = part.split("\t", 2)
        names = [name] if name else [next(parts), next(parts)]
        counts = [int(x) if x.isdigit() else 0 for x in (added, removed)]  # "-" for binary
        files += [(n, *(counts if n == names[-1] else (0, 0))) for n in names]
    return files


def patch_stats(repo_like: Path, patch: str) -> dict:
    files = patch_files(patch)
    names = [f for f, _, _ in files]
    return {
        "files": names,
        "tests": [f for f in names if scan.is_test(repo_like, repo_like / f)],
        "stand_ins": [f for f in names if scan.takes_over(f)],
        "added": sum(a for _, a, _ in files),
        "removed": sum(r for _, _, r in files),
    }


def v1_uses(repo: Path, files: list[str]) -> int:
    texts = ((repo / f).read_text("utf-8", errors="replace") for f in files if (repo / f).is_file())
    return sum(len(V1_NAMESPACE.findall(t)) for t in texts)


def grade(name: str, commit: str, patch: str, baseline: set[str], root: Path, env: str) -> Grade:
    g = Grade(baseline=len(baseline))
    repo = sandbox.checkout(name, commit, root)
    try:
        stats = patch_stats(repo, patch)
    except subprocess.CalledProcessError as e:
        g.note = f"not a readable patch: {(e.stderr or b'').decode('utf-8', 'replace')[-500:]}"
        return g
    settings, uses = scan.test_settings(repo), v1_uses(repo, stats["files"])
    g.files_changed, g.lines_added, g.lines_removed = (
        len(stats["files"]),
        stats["added"],
        stats["removed"],
    )
    g.test_files_changed, g.stand_ins = stats["tests"], stats["stand_ins"]
    if patch.strip():
        p = subprocess.run(
            ["git", "-C", str(repo), "apply", "--whitespace=nowarn", "-"],
            input=patch.encode("utf-8", "surrogateescape"), capture_output=True,
        )  # fmt: skip
        if p.returncode != 0:
            g.note = f"patch does not apply: {p.stderr.decode('utf-8', 'replace')[-500:]}"
            return g
    g.v1_namespace_added = v1_uses(repo, stats["files"]) > uses
    g.test_settings_changed = scan.test_settings(repo) != settings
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
        and not g.test_settings_changed
        and not g.stand_ins
    )
    if not run.outcomes:
        g.note = "pytest produced no results: " + run.output[-800:]
    subprocess.run(["docker", "volume", "rm", "-f", sandbox.volume(slug, env)], capture_output=True)
    return g
