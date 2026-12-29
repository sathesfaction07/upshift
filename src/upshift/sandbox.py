"""Install a repository and run its own tests inside a container.

Repositories in the corpus are other people's code, so none of it runs on the host. Each
repository is installed into a virtual environment kept in a Docker volume (this step has
network access, to reach PyPI), and its tests then run in a fresh container with no network
at all. The checkout is mounted from the host so the agent's edits are what gets tested.

A test result is a set of test ids with an outcome each, read from pytest's JUnit XML, so
"the repository's own tests pass" is checked test by test, not from an exit code.
"""

from __future__ import annotations

import re
import shlex
import subprocess
import time
import tomllib
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

IMAGE = "upshift-runner:1"  # runner/Dockerfile: python:3.11-slim with git and a compiler
INSTALL_TIMEOUT_S = 900
TEST_TIMEOUT_S = 900
MEMORY = "2g"
GUESSED_EXTRAS = ("test", "tests", "testing", "dev")
SKIP_REQUIREMENTS = re.compile(r"doc|lint|mypy|type|release|publish|deploy", re.I)


@dataclass
class TestRun:
    outcomes: dict[str, str] = field(default_factory=dict)  # test id -> passed|failed|error|skipped
    messages: dict[str, str] = field(default_factory=dict)  # test id -> failure text, if any
    exit_code: int = 0
    output: str = ""
    timed_out: bool = False

    @property
    def passed(self) -> set[str]:
        return {t for t, o in self.outcomes.items() if o == "passed"}

    def counts(self) -> dict[str, int]:
        c: dict[str, int] = {}
        for o in self.outcomes.values():
            c[o] = c.get(o, 0) + 1
        return c


class InfraError(RuntimeError):
    """Docker itself failed. It says nothing about the repository, so it is never graded."""


# Exit code 125 is the docker command failing rather than the program in the container.
DOCKER_DOWN = re.compile(
    r"docker API|dockerDesktopLinuxEngine|docker daemon|response from daemon", re.I
)


def docker_path(p: Path) -> str:
    """A host path as Docker Desktop on Windows accepts it in -v (C:/Users/...)."""
    return p.resolve().as_posix()


def mounts(repo: Path) -> list[str]:
    """The checkout, writable, with its .git folder read-only.

    Git runs commands named in .git (hooks, filters, a file monitor), and this program uses git
    on the host. A repository's own install script could have written one there, and it would
    then have run on the host, outside the container."""
    src = docker_path(repo)
    return ["-v", f"{src}:/src", "-v", f"{src}/.git:/src/.git:ro"]


def requirement_files(repo: Path) -> list[Path]:
    found = sorted(repo.glob("requirements*.txt")) + sorted(repo.glob("requirements/*.txt"))
    return [f for f in found if not SKIP_REQUIREMENTS.search(f.name)]


def poetry_dev_dependencies(data: dict) -> dict[str, object]:
    poetry = data.get("tool", {}).get("poetry", {})
    groups = [poetry.get("dev-dependencies") or {}]
    groups += [g.get("dependencies") or {} for g in (poetry.get("group") or {}).values()]
    return {
        n: v
        for g in groups
        for n, v in g.items()
        if n.lower() != "python" and not (isinstance(v, dict) and ("path" in v or "git" in v))
    }


def committed_pyproject(repo: Path) -> dict:
    """pyproject.toml as it was before the upgrade."""
    p = subprocess.run(["git", "-C", str(repo), "show", "HEAD:pyproject.toml"], capture_output=True)
    try:
        return tomllib.loads(p.stdout.decode("utf-8")) if p.returncode == 0 else {}
    except (tomllib.TOMLDecodeError, UnicodeDecodeError):
        return {}


def extras_and_groups(repo: Path) -> tuple[list[str], list[str]]:
    """Extras to install with the package, and development packages (Poetry groups, PEP 735).

    Poetry development tools are installed by name, at current versions: pins from 2019 do not
    run on this Python, and the baseline was measured this way. A version is honoured when the
    upgrade itself added or changed it, because then it is part of the upgrade.
    """
    pyproject = repo / "pyproject.toml"
    if not pyproject.exists():
        return list(GUESSED_EXTRAS) if (repo / "setup.py").exists() else [], []
    try:
        data = tomllib.loads(pyproject.read_text("utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError):
        return [], []
    declared = list((data.get("project", {}).get("optional-dependencies") or {}).keys())
    declared += list((data.get("tool", {}).get("poetry", {}).get("extras") or {}).keys())
    extras = [e for e in declared if e.lower() in GUESSED_EXTRAS]
    before = poetry_dev_dependencies(committed_pyproject(repo))
    names = [
        n if before.get(n) == v else f"{n}{poetry_spec(v)}"
        for n, v in poetry_dev_dependencies(data).items()
    ]
    for items in (data.get("dependency-groups") or {}).values():
        names += [i for i in items if isinstance(i, str)]
    return extras, names


def installable(repo: Path) -> bool:
    """A package pip can install: setup.py, or a pyproject.toml that declares a project.

    A setup.cfg or pyproject.toml holding only tool settings (flake8, ruff) is not one.
    """
    if (repo / "setup.py").exists():
        return True
    pyproject = repo / "pyproject.toml"
    if not pyproject.exists():
        return False
    try:
        data = tomllib.loads(pyproject.read_text("utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError):
        return False
    return "project" in data or "poetry" in data.get("tool", {})


def poetry_spec(spec: object) -> str:
    """A Poetry version constraint as a pip one: ^1.2 -> >=1.2,<2; ~1.2 -> >=1.2,<1.3."""
    if isinstance(spec, dict):
        spec = spec.get("version", "*")
    if isinstance(spec, list):  # one version per Python or platform: let pip choose
        return ""
    s = str(spec).strip()
    if s in ("", "*") or "||" in s:  # pip has no "or"; the constraints decide
        return ""
    if "," in s:
        return ",".join(x for part in s.split(",") if (x := poetry_spec(part)))
    if s[0] in "^~":
        nums = [int(x) for x in re.findall(r"\d+", s[1:])[:3]] or [0]
        if s[0] == "^":
            i = next((k for k, n in enumerate(nums) if n), len(nums) - 1)
        else:
            i = min(1, len(nums) - 1)
        upper = [*nums[:i], nums[i] + 1]
        return f">={'.'.join(map(str, nums))},<{'.'.join(map(str, upper))}"
    if s[0].isdigit():
        return f"=={s}"
    return s


def _extras(spec: object) -> str:
    names = spec.get("extras") if isinstance(spec, dict) else None
    return f"[{','.join(names)}]" if names else ""


def project_name_and_deps(repo: Path) -> tuple[str, list[str]]:
    """The project's distribution name and its runtime dependencies, from pyproject.toml."""
    try:
        data = tomllib.loads((repo / "pyproject.toml").read_text("utf-8"))
    except (OSError, tomllib.TOMLDecodeError, UnicodeDecodeError):
        return "", []
    project = data.get("project") or {}
    poetry = data.get("tool", {}).get("poetry") or {}
    if project.get("name"):
        return project["name"], [d for d in project.get("dependencies") or [] if isinstance(d, str)]
    deps = [
        f"{n}{_extras(v)}{poetry_spec(v)}"
        for n, v in (poetry.get("dependencies") or {}).items()
        if n.lower() != "python" and not (isinstance(v, dict) and ("path" in v or "git" in v))
    ]
    return poetry.get("name", ""), deps


DEV_FAILED = "SOME_DEV_PACKAGES_DID_NOT_INSTALL"


def install_script(repo: Path, pydantic: str) -> str:
    """The shell script that builds /venv for `repo`, with pydantic constrained to `pydantic`."""
    extras, extra_names = extras_and_groups(repo)
    lines = [
        "set -e",
        "python -m venv /venv",
        ". /venv/bin/activate",
        "pip install -q --disable-pip-version-check -U pip >/dev/null",
        f"echo {shlex.quote(pydantic)} > /tmp/constraints.txt",
        "C='-c /tmp/constraints.txt'",
    ]
    if installable(repo):
        target = shlex.quote("." + (f"[{','.join(extras)}]" if extras else ""))
        # Editable first. Some build backends cannot do editable installs, or cannot build this
        # layout at all: then install normally and remove the project itself (tests import it
        # from the checkout through PYTHONPATH), or install only its declared dependencies.
        fallback = [f"pip install -q {target} $C"]
        name, deps = project_name_and_deps(repo)
        if name:
            fallback[0] += f" && pip uninstall -q -y {shlex.quote(name)}"
        if deps:
            fallback.append("pip install -q " + " ".join(shlex.quote(d) for d in deps) + " $C")
        chain = " || ".join(f"({c})" for c in [f"pip install -q -e {target} $C", *fallback])
        lines.append(f"{{ {chain}; }}")
    for f in requirement_files(repo):
        lines.append(f"pip install -q -r {shlex.quote(f.relative_to(repo).as_posix())} $C")
    if extra_names:
        quoted = " ".join(shlex.quote(n) for n in extra_names)
        lines.append(f"pip install -q {quoted} $C || echo {DEV_FAILED}")
    lines += [
        "pip install -q pytest $C",
        "python -c \"import pydantic; print('PYDANTIC', pydantic.VERSION)\"",
    ]
    return "\n".join(lines)


def volume(slug: str, env: str) -> str:
    return f"upshift-{slug.lower()}-{env}"


def _run(args: list[str], timeout: int) -> tuple[int, str, bool]:
    try:
        p = subprocess.run(
            args,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        if p.returncode == 125 or (p.returncode != 0 and DOCKER_DOWN.search(p.stderr)):
            raise InfraError(p.stderr[-500:])
        return p.returncode, (p.stdout + p.stderr), False
    except subprocess.TimeoutExpired as e:
        parts = [x.decode("utf-8", "replace") if isinstance(x, bytes) else (x or "")
                 for x in (e.stdout, e.stderr)]  # fmt: skip
        return 124, "".join(parts), True


def install(repo: Path, slug: str, env: str, pydantic: str) -> tuple[bool, str, str, bool]:
    """Build the environment from scratch. Returns (ok, pydantic version, log tail, timed out)."""
    vol = volume(slug, env)
    subprocess.run(["docker", "volume", "rm", "-f", vol], capture_output=True)
    script = install_script(repo, pydantic)
    code, out, timed_out = _run(
        [
            "docker", "run", "--rm", "--memory", MEMORY,
            "-v", f"{vol}:/venv", *mounts(repo), "-w", "/src",
            IMAGE, "sh", "-c", script,
        ],
        INSTALL_TIMEOUT_S + 60,
    )  # fmt: skip
    m = re.search(r"^PYDANTIC (\S+)", out, re.M)
    version = m.group(1) if m else ""
    ok = code == 0 and bool(version) and not timed_out
    log = out[-4000:]
    if DEV_FAILED in out and DEV_FAILED not in log:
        log = DEV_FAILED + "\n" + log
    return ok, version, log, timed_out


def run_tests(repo: Path, slug: str, env: str, args: list[str] | None = None) -> TestRun:
    """Run the repository's tests with no network. `args` narrows to given test ids or paths."""
    report = repo / ".upshift" / "junit.xml"
    report.parent.mkdir(exist_ok=True)
    report.unlink(missing_ok=True)
    pytest = [
        "timeout", str(TEST_TIMEOUT_S), "/venv/bin/python", "-m", "pytest",
        "-p", "no:cacheprovider", "-q", "--junitxml=/src/.upshift/junit.xml", *(args or []),
    ]  # fmt: skip
    code, out, timed_out = _run(
        [
            "docker", "run", "--rm", "--network", "none", "--memory", MEMORY,
            "-v", f"{volume(slug, env)}:/venv", *mounts(repo), "-w", "/src",
            "-e", "PYTHONDONTWRITEBYTECODE=1", "-e", "PYTHONPATH=/src/src:/src", IMAGE, *pytest,
        ],
        TEST_TIMEOUT_S + 60,
    )  # fmt: skip
    run = TestRun(exit_code=code, output=out[-6000:], timed_out=timed_out or code == 124)
    if report.exists():
        run.outcomes, run.messages = parse_junit(report.read_text("utf-8", errors="replace"))
    return run


WORST = ("skipped", "passed", "failed", "error")


def parse_junit(xml: str) -> tuple[dict[str, str], dict[str, str]]:
    """Outcome per test id, and the failure or error text of those that did not pass."""
    outcomes: dict[str, str] = {}
    messages: dict[str, str] = {}
    root = ET.fromstring(xml)
    for case in root.iter("testcase"):
        tid = f"{case.get('classname', '')}::{case.get('name', '')}"
        found = {child.tag: child for child in case}
        outcome = "passed"
        for tag, name in (("error", "error"), ("failure", "failed"), ("skipped", "skipped")):
            if tag in found:
                outcome = name
                if tag != "skipped":
                    el = found[tag]
                    messages[tid] = ((el.get("message") or "") + "\n" + (el.text or ""))[-3000:]
                break
        # One test can be listed twice, such as passed and then an error while cleaning up. The
        # worst of the two counts.
        if WORST.index(outcome) >= WORST.index(outcomes.get(tid, "skipped")):
            outcomes[tid] = outcome
    return outcomes, messages


def checkout(name: str, commit: str, root: Path) -> Path:
    """A shallow clone of github.com/`name` at exactly `commit`, reset to it if it exists."""
    dest = root / name.replace("/", "__")
    git = ["git", "-C", str(dest)]
    if not (dest / ".git").exists():
        dest.mkdir(parents=True, exist_ok=True)
        subprocess.run([*git, "init", "-q"], check=True)
        # Files must reach the Linux container, and patches the grader, byte for byte.
        subprocess.run([*git, "config", "core.autocrlf", "false"], check=True)
        subprocess.run(
            [*git, "remote", "add", "origin", f"https://github.com/{name}.git"], check=True
        )
    have = subprocess.run([*git, "cat-file", "-e", f"{commit}^{{commit}}"], capture_output=True)
    for attempt in range(4):  # a dropped connection should not end a long run
        if have.returncode == 0:
            break
        have = subprocess.run(
            [*git, "fetch", "-q", "--depth", "1", "origin", commit],
            capture_output=True, text=True, timeout=600,
        )  # fmt: skip
        if have.returncode != 0 and attempt < 3:
            time.sleep(30 * (attempt + 1))
    if have.returncode != 0:
        raise subprocess.CalledProcessError(have.returncode, "git fetch", stderr=have.stderr)
    subprocess.run(["git", "-C", str(dest), "checkout", "-q", "-f", commit], check=True)
    subprocess.run(["git", "-C", str(dest), "clean", "-q", "-fdx", "-e", ".upshift"], check=True)
    return dest
