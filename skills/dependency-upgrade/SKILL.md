---
name: dependency-upgrade
description: Change a Python project's dependency files so that Pydantic 2 installs, and upgrade other packages that block it. Use when installation fails, when pip reports a version conflict involving pydantic, or when an import of pydantic_settings fails.
license: MIT
---

# Upgrading dependencies for Pydantic 2

Dependencies are declared in `pyproject.toml`, `setup.py`, `setup.cfg` or `requirements*.txt`.
Change every place that pins Pydantic, then run the tests: the test tool reinstalls the project
from these files whenever they change, and reports the install error if one occurs.

## Rules

1. Allow Pydantic 2 with a lower bound only: `pydantic>=2`, or `pydantic = ">=2"` in Poetry.
   Never pin back to `<2`: the grader installs from your files and checks that version 2 runs.
2. Change only what the install error or a failing import requires. Each upgraded package can
   bring its own changes, so upgrade as few as possible.
3. If the project used `BaseSettings`, add `pydantic-settings>=2` next to `pydantic`.

## Packages that must move with Pydantic 2

| Package | First version that supports Pydantic 2 | Notes |
|:--|:--|:--|
| fastapi | 0.100.0 | Its Starlette range moves too; let pip choose it |
| sqlmodel | 0.0.14 | |
| pydantic-settings | 2.0 | New package for `BaseSettings` |
| beanie | 1.21 | |
| odmantic | 1.0 | |
| ormar | 0.20 | |
| typer, starlette | any | Do not depend on Pydantic |
| pydantic-factories | none | Replaced by `polyfactory` with a different import path: report for a person |

## Reading install errors

`ResolutionImpossible` names the conflicting requirements. Find which package requires
`pydantic<2`, then raise that package's lower bound to the version in the table, or check its
changelog in the error output. If a package has no version that allows Pydantic 2, stop and
report that a person must decide whether to replace it.
