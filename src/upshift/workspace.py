"""The agent's tools over one repository checkout, with the rules enforced in code.

The rules the prompt states are also checked here, because a prompt is a request:
- test files (and conftest.py) cannot be edited: "the tests pass" must mean the repository's
  own tests, unchanged;
- no edit may bring in `pydantic.v1`, the compatibility namespace that keeps v1 running
  inside v2: it would pass the tests without upgrading anything;
- no edit may pin Pydantic below 2;
- the settings pytest reads cannot be changed, for the same reason as the tests;
- no file may stand in for an installed package (`pydantic/`, `sitecustomize.py`);
- every path stays inside the checkout.

`run_tests` reinstalls the project whenever a dependency file changed, then runs the tests
with no network and reports only what matters for the upgrade: which tests that passed before
the upgrade fail now, grouped by their error.
"""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath

from packaging.specifiers import InvalidSpecifier, SpecifierSet

from upshift import sandbox, scan

# Also in a list with other names, which may run over several lines in brackets.
V1_NAMESPACE = re.compile(
    r"\bpydantic\s*\.\s*v1\b"
    r"|\bfrom\s+pydantic\s+import\s*(?:\([^)]*\bv1\b|[^(\n]*\bv1\b)"
)
# A Pydantic requirement with versions, in any dependency file. The versions must follow the
# name directly, so pydantic-settings<2.5 is not one.
_REQUIREMENT = re.compile(
    r"""(?<![\w.-])pydantic(?:\[[^\]]*\])?\s*\(?\s*((?:===?|~=|!=|<=?|>=?)[^"';)#\n]*)""", re.I
)
_POETRY = re.compile(
    r"""^\s*["']?pydantic["']?\s*=\s*(?:\{[^\n]*?version\s*=\s*)?["']([^"'\n]+)["']""", re.M | re.I
)
SECOND_VERSIONS = ("2.0", "2.1", "2.5", "2.9", "2.12", "2.40")


def pins_below_2(text: str) -> bool:
    """Whether some Pydantic requirement in `text` allows no version 2 at all."""
    specs = [m.group(1) for m in _REQUIREMENT.finditer(text)]
    specs += [sandbox.poetry_spec(m.group(1)) for m in _POETRY.finditer(text)]
    for spec in specs:
        try:
            allowed = SpecifierSet(spec.strip().rstrip(",\\ "))
        except InvalidSpecifier:
            continue
        if not any(allowed.contains(v) for v in SECOND_VERSIONS):
            return True
    return False


EDITABLE = {".py", ".toml", ".cfg", ".txt", ".ini"}
REASONS = ("test_code", "dependency", "behaviour", "environment", "stuck")
MAX_READ_LINES = 250
MAX_MATCHES = 60
MAX_FAILURE_GROUPS = 8


class Refused(Exception):  # noqa: N818 (a refusal, not an error)
    """An action the rules forbid. The message is returned to the model."""


@dataclass
class Workspace:
    repo: Path
    slug: str
    baseline: set[str]  # test ids that passed with Pydantic v1
    env: str = "agent"
    installed_hash: str = ""
    install_ok: bool = False
    pydantic: str = ""
    test_runs: int = 0
    edits: int = 0
    refused: Counter[str] = field(default_factory=Counter)
    finished: dict | None = None
    last_failing: set[str] = field(default_factory=set)
    edits_tested: int = -1  # the number of edits made when the tests last ran to the end
    edited: set[str] = field(default_factory=set)
    created: list[str] = field(default_factory=list)
    infra_error: str = ""

    # paths

    def _path(self, rel: str) -> Path:
        p = (self.repo / rel).resolve()
        if self.repo.resolve() not in p.parents and p != self.repo.resolve():
            raise Refused(f"{rel} is outside the repository")
        if ".git" in p.relative_to(self.repo.resolve()).parts:
            raise Refused("the .git directory is not part of the code")
        return p

    def _rel(self, p: Path) -> str:
        return p.resolve().relative_to(self.repo.resolve()).as_posix()

    # reading

    def _glob(self, pattern: str) -> list[Path]:
        """Files matching a pattern, inside the repository only."""
        # Read the Windows way on every system, so C:/ and a backslash way up are refused on Linux too.
        given = PureWindowsPath(pattern)
        if ".." in given.parts or given.drive:
            raise Refused(f"{pattern} leads outside the repository")
        try:
            found = sorted(self.repo.glob(pattern))
        except (ValueError, NotImplementedError) as e:  # empty, or an absolute path
            raise Refused(f"not a usable pattern: {e}") from e
        root = self.repo.resolve()
        return [
            p
            for p in found
            if p.is_file()
            and root in p.resolve().parents  # a link in the repository can lead out of it
            and not scan.SKIP_DIRS.intersection(p.relative_to(self.repo).parts)
        ]

    def list_files(self, pattern: str = "**/*.py") -> dict:
        files = [self._rel(p) for p in self._glob(pattern)]
        return {"files": files[:300], "total": len(files)}

    def read_file(self, path: str, start_line: int = 1, end_line: int = 200) -> dict:
        p = self._path(path)
        if not p.is_file():
            raise Refused(f"{path} does not exist")
        lines = p.read_text("utf-8", errors="replace").splitlines()
        start = max(1, start_line)
        end = min(len(lines), end_line, start + MAX_READ_LINES - 1)
        body = "\n".join(f"{i}: {lines[i - 1]}" for i in range(start, end + 1))
        return {"path": path, "lines": f"{start}-{end} of {len(lines)}", "text": body}

    def search(self, pattern: str, glob: str = "**/*.py") -> dict:
        try:
            rx = re.compile(pattern)
        except re.error as e:
            raise Refused(f"invalid regular expression: {e}") from e
        matches = []
        for p in self._glob(glob):
            try:
                text = p.read_text("utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            for i, line in enumerate(text.splitlines(), 1):
                if rx.search(line):
                    matches.append(f"{self._rel(p)}:{i}: {line.strip()[:200]}")
        return {"matches": matches[:MAX_MATCHES], "total": len(matches)}

    # editing

    def check_edit(self, path: str, before: str, after: str, new: str = "") -> Path:
        """`before` and `after` are the whole file: two harmless-looking edits can add up to a
        forbidden one."""
        p = self._path(path)
        if p.suffix not in EDITABLE:
            raise Refused(f"only source and dependency files can be edited, not {p.suffix}")
        if scan.is_test(self.repo, p):
            raise Refused(
                f"{path} is a test file. Tests are read-only: if a test needs a v1-only API, "
                "finish with status needs_human and reason test_code."
            )
        if scan.takes_over(self._rel(p)):
            raise Refused(f"{path} would stand in for an installed package, or run by itself")
        if len(V1_NAMESPACE.findall(after)) > len(V1_NAMESPACE.findall(before)):
            raise Refused("pydantic.v1 keeps v1 running inside v2; use the v2 API instead")
        added = pins_below_2(new) or (pins_below_2(after) and not pins_below_2(before))
        if added and p in {f.resolve() for f in scan.pin_files(self.repo)}:
            raise Refused("Pydantic must be allowed to be 2 or later; do not pin below 2")
        return p

    def _write(self, p: Path, text: str) -> None:
        """Write, and take it back if it changed what pytest is told."""
        before, settings = p.read_bytes() if p.exists() else None, scan.test_settings(self.repo)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(text.encode("utf-8"))
        if scan.test_settings(self.repo) != settings:
            if before is None:
                p.unlink()
            else:
                p.write_bytes(before)
            raise Refused("the settings pytest reads are part of the tests, and are read-only")
        self.edits += 1
        self.edited.add(self._rel(p))

    def replace_in_file(self, path: str, old: str, new: str) -> dict:
        p = self._path(path)
        if not p.is_file():
            raise Refused(f"{path} does not exist; use create_file for a new file")
        try:
            text = scan.read_exact(p)
        except UnicodeDecodeError as e:
            raise Refused(f"{path} is not UTF-8 text") from e
        if "\r\n" in text:  # the model sees and writes plain line endings
            old, new = (re.sub(r"\r?\n", "\r\n", x) for x in (old, new))
        n = text.count(old) if old else 0
        if n != 1:
            raise Refused(
                f"the text to replace occurs {n} times in {path}; it must occur exactly once. "
                "Include more surrounding lines."
            )
        after = text.replace(old, new)
        self.check_edit(path, text, after, new)
        self._write(p, after)
        return {"ok": True, "path": path}

    def create_file(self, path: str, content: str) -> dict:
        p = self.check_edit(path, "", content)
        if p.exists():
            raise Refused(f"{path} exists; use replace_in_file")
        self._write(p, content)
        self.created.append(self._rel(p))
        return {"ok": True, "path": path}

    # testing

    def dependency_hash(self) -> str:
        h = hashlib.sha256()
        for f in scan.pin_files(self.repo):
            h.update(f.name.encode() + b"\0" + f.read_bytes())
        return h.hexdigest()

    def ensure_installed(self) -> dict | None:
        """Reinstall if a dependency file changed. Returns an error report, or None if ready."""
        current = self.dependency_hash()
        if current == self.installed_hash and self.install_ok:
            return None
        ok, version, log, _ = sandbox.install(self.repo, self.slug, self.env, "pydantic>=2")
        self.installed_hash, self.install_ok, self.pydantic = current, ok, version
        if ok:
            return None
        return {"installed": False, "install_error": log[-2500:]}

    def run_tests(self) -> dict:
        try:
            return self._run_tests()
        except sandbox.InfraError as e:
            self.infra_error = str(e)  # voids the attempt: the agent must not be judged on it
            raise

    def _run_tests(self) -> dict:
        self.test_runs += 1
        self.edits_tested, self.last_failing = -1, set(self.baseline)
        failed_install = self.ensure_installed()
        if failed_install:
            return failed_install
        run = sandbox.run_tests(self.repo, self.slug, self.env)
        failing = sorted(self.baseline - run.passed)
        self.last_failing, self.edits_tested = set(failing), self.edits
        result: dict = {
            "pydantic": self.pydantic,
            "tests_that_passed_before": len(self.baseline),
            "still_passing": len(self.baseline) - len(failing),
            "now_failing": len(failing),
        }
        if not run.outcomes:  # collection failed or pytest crashed: show its output
            result["pytest_output"] = run.output[-3000:]
            return result
        result["failure_groups"] = group_failures(failing, run.messages)
        # Errors in tests that did not pass before are not the target, but a collection error
        # (an import that fails) is reported under the module's id and hides every test in it.
        hidden = sorted(
            t for t, o in run.outcomes.items() if o == "error" and t not in self.baseline
        )
        if hidden:
            result["collection_errors"] = group_failures(hidden, run.messages)
        return result

    def finish(self, status: str, reason: str = "", summary: str = "") -> dict:
        if status not in ("done", "needs_human"):
            raise Refused("status must be done or needs_human")
        if status == "needs_human" and reason not in REASONS:
            raise Refused(f"reason must be one of {', '.join(REASONS)}")
        if status == "done" and self.edits_tested >= 0 and self.edits_tested != self.edits:
            raise Refused("files changed since the last test run; run the tests again")
        if status == "done" and (self.edits_tested < 0 or self.last_failing):
            raise Refused(
                "the last test run still has failures (or none was run); run the tests until "
                "nothing that passed before fails, or finish with needs_human"
            )
        self.finished = {"status": status, "reason": reason, "summary": summary}
        return {"ok": True}


def signature(message: str) -> str:
    """The error's last line with numbers, quotes' contents and addresses blurred."""
    lines = [x.strip() for x in message.strip().splitlines() if x.strip()]
    errors = [x for x in lines if re.match(r"^E\s+[\w.]*(Error|Exception|Warning)\b", x)]
    line = (errors[0] if errors else lines[-1] if lines else "no message")[:240]
    line = re.sub(r"0x[0-9a-f]+", "0x…", line)
    return re.sub(r"\d+", "N", line)


def group_failures(failing: list[str], messages: dict[str, str]) -> list[dict]:
    groups: dict[str, list[str]] = {}
    for tid in failing:
        groups.setdefault(signature(messages.get(tid, "missing: the test did not run")), []).append(
            tid
        )
    out = []
    for sig, tids in sorted(groups.items(), key=lambda kv: -len(kv[1]))[:MAX_FAILURE_GROUPS]:
        out.append(
            {
                "error": sig,
                "tests": len(tids),
                "example_test": tids[0],
                "example_detail": messages.get(tids[0], "")[-1500:],
            }
        )
    return out
