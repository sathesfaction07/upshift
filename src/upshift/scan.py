"""What a repository uses from Pydantic v1, and where it pins Pydantic.

`usages` counts the v1 APIs that Pydantic 2 removed or changed, by kind, so the corpus can be
described (how much each repository has to change) and failures explained. `relax_pins`
rewrites every Pydantic requirement in the dependency files to allow version 2: the first,
mechanical step of any upgrade, and the "bump the pin and see" baseline.
"""

from __future__ import annotations

import configparser
import re
import tomllib
from collections import Counter
from pathlib import Path

V1_APIS: dict[str, re.Pattern[str]] = {
    "class Config": re.compile(r"^\s+class Config\b", re.M),
    "@validator": re.compile(r"@(?:pydantic\.)?validator\("),
    "@root_validator": re.compile(r"@(?:pydantic\.)?root_validator\b"),
    ".dict()": re.compile(r"\.dict\("),
    ".json()": re.compile(r"\.json\((?!\s*\))|\.json\(\)"),
    "parse_obj / parse_raw": re.compile(r"\.parse_(?:obj|raw|file)\("),
    "parse_obj_as": re.compile(r"\bparse_obj_as\b"),
    "__fields__": re.compile(r"\.__fields__\b"),
    "BaseSettings from pydantic": re.compile(r"from pydantic import[^\n]*\bBaseSettings\b"),
    "Field(const/regex/min_items)": re.compile(
        r"Field\([^)]*\b(?:const|regex|min_items|max_items)="
    ),
    "constr/conlist": re.compile(r"\bcon(?:str|list|set|int|float)\("),
    "update_forward_refs": re.compile(r"\.update_forward_refs\("),
    "GenericModel": re.compile(r"\bGenericModel\b"),
    "pydantic.dataclasses": re.compile(r"pydantic\.dataclasses|from pydantic\.dataclasses"),
    "schema() / schema_json()": re.compile(r"\.schema(?:_json)?\("),
    "orm_mode": re.compile(r"\borm_mode\b"),
    "allow_population_by_field_name": re.compile(r"allow_population_by_field_name"),
    "copy(update=)": re.compile(r"\.copy\(\s*update="),
    "__root__": re.compile(r"\b__root__\b"),
    "pydantic.typing / .fields / .main": re.compile(
        r"from pydantic\.(?:typing|fields|main|error_wrappers|utils)"
    ),
}
IMPORTS = re.compile(r"^\s*(?:from pydantic\b|import pydantic\b)", re.M)
TEST_PATH = re.compile(r"(^|/)(tests?|testing)(/|$)|(^|/)test_[^/]*\.py$|_test\.py$|conftest\.py$")
SKIP_DIRS = {".git", ".upshift", "node_modules", ".venv", "venv", "build", "dist", ".tox"}


def read_exact(path: Path) -> str:
    """The text with its own line endings. `read_text` turns Windows ones into Unix ones, and
    writing that back changed every line of the file."""
    return path.read_bytes().decode("utf-8")


def test_settings(repo: Path) -> dict[str, object]:
    """What the dependency and settings files tell pytest. Changing it changes what "the tests
    pass" means (warnings that count as failures, plugins, options), so it is part of the tests."""
    out: dict[str, object] = {}
    for name, sections in (
        ("pytest.ini", ("pytest",)),
        (".pytest.ini", ("pytest",)),
        ("tox.ini", ("pytest",)),
        ("setup.cfg", ("tool:pytest", "aliases")),
    ):
        try:
            c = configparser.RawConfigParser(strict=False)
            c.read_string(read_exact(repo / name))
        except (OSError, UnicodeDecodeError, configparser.Error):
            continue
        out |= {f"{name} [{s}]": dict(c[s]) for s in sections if c.has_section(s)}
    try:
        tool = tomllib.loads(read_exact(repo / "pyproject.toml")).get("tool", {})
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        tool = {}
    if tool.get("pytest"):
        out["pyproject.toml [tool.pytest]"] = tool["pytest"]
    return out


# Python runs these by itself, or finds them before the installed package of the same name.
_TAKES_OVER = re.compile(
    r"(^|/)(sitecustomize|usercustomize)\.py$|\.pth$"
    r"|^(src/)?(pydantic|pydantic_core|pydantic_settings|pytest|_pytest|pluggy)(\.py$|/)"
)


def takes_over(rel: str) -> bool:
    """Whether a file would stand in for Pydantic or pytest, or run before any test does."""
    return bool(_TAKES_OVER.search(rel))


def python_files(repo: Path) -> list[Path]:
    return [p for p in repo.rglob("*.py") if not SKIP_DIRS.intersection(p.relative_to(repo).parts)]


def is_test(repo: Path, path: Path) -> bool:
    return bool(TEST_PATH.search(path.relative_to(repo).as_posix()))


def usages(repo: Path) -> dict[str, Counter[str]]:
    """{"source": Counter, "tests": Counter} of v1 API uses in files that import pydantic.

    `.dict()`, `.json()` and `.copy()` are counted only in files that import pydantic, which
    still overcounts (dicts have no `.dict()`, but other libraries do). It describes the corpus;
    it does not decide anything.
    """
    out = {"source": Counter(), "tests": Counter()}
    for p in python_files(repo):
        try:
            text = p.read_text("utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        if not IMPORTS.search(text):
            continue
        part = "tests" if is_test(repo, p) else "source"
        out[part]["files importing pydantic"] += 1
        for name, rx in V1_APIS.items():
            n = len(rx.findall(text))
            if n:
                out[part][name] += n
    return out


# A Pydantic requirement in requirements files, setup.py/cfg and PEP 621 lists:
# pydantic, pydantic[email], with any version spec, up to a quote, comma-less end or ; marker.
_REQ = re.compile(
    r"""(?P<pre>(?:^|["'\s,(\[])pydantic(?P<extras>\[[^\]]*\])?)\s*"""
    # Poetry 2 writes the versions in brackets: "pydantic (>=1.10,<2.0)"
    r"""(?P<spec>\((?:===?|>=|<=|~=|!=|<|>)[^)"'\r\n]*\)|(?:===?|>=|<=|~=|!=|<|>)[^"';\r\n#]*)?""",
    re.M | re.I,
)
# Poetry: pydantic = "^1.10" or pydantic = { version = "^1.10", extras = [...] }
_POETRY_STR = re.compile(r'^(\s*pydantic\s*=\s*)"[^"]*"', re.M | re.I)
_POETRY_TABLE = re.compile(r'^(\s*pydantic\s*=\s*\{[^}]*\bversion\s*=\s*)"[^"]*"', re.M | re.I)


def relax_text(text: str, kind: str) -> str:
    if kind == "poetry":
        text = _POETRY_STR.sub(r'\1">=2"', text)
        text = _POETRY_TABLE.sub(r'\1">=2"', text)

    def repl(m: re.Match[str]) -> str:
        spec = (m.group("spec") or "").strip()
        if not spec or spec.lstrip("( ").startswith(">=2"):
            return m.group(0)
        return f"{m.group('pre')}>=2"

    return _REQ.sub(repl, text)


def pin_files(repo: Path) -> list[Path]:
    names = ["setup.py", "setup.cfg", "pyproject.toml"]
    files = [repo / n for n in names if (repo / n).exists()]
    files += sorted(repo.glob("requirements*.txt")) + sorted(repo.glob("requirements/*.txt"))
    return files


def relax_pins(repo: Path) -> list[str]:
    """Allow Pydantic 2 in every dependency file. Returns the files changed."""
    changed = []
    for f in pin_files(repo):
        text = read_exact(f)
        new = relax_text(text, "poetry" if f.name == "pyproject.toml" else "plain")
        if f.name == "pyproject.toml":
            new = relax_text(new, "plain")
        if new != text:
            f.write_text(new, "utf-8", newline="")
            changed.append(f.relative_to(repo).as_posix())
    return changed
