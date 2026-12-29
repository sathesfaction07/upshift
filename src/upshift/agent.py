"""The upgrade agent: ADK, with its know-how in agent skills and its rules in code.

What the model knows about Pydantic, dependency upgrades and when to stop lives in `skills/`
as agent skills (SKILL.md files, the format ADK's SkillToolset, Antigravity and Agents CLI
share). Their names and descriptions are in the system instruction; the model loads a skill's
body and reference files only when it needs them.

What the model may do is decided by `Workspace` (see `workspace.py`): tests are read-only, no
`pydantic.v1`, no pin below 2, and "done" is refused while tests still fail.

The free tier allows 15 requests a minute, so model calls are spaced, and each repository has
a budget of model calls; running out ends the attempt as a hand-over with reason `budget`.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from google.adk.agents import LlmAgent
from google.adk.models.llm_response import LlmResponse
from google.adk.skills import load_skills_from_dir
from google.adk.tools.skill_toolset import SkillDiscoveryMode, SkillToolset
from google.genai import types

from upshift.workspace import Refused, Workspace

SKILLS = Path(__file__).resolve().parents[2] / "skills"
MIN_SECONDS_BETWEEN_CALLS = 4.5  # under 15 requests a minute
DEFAULT_BUDGET = 40

INSTRUCTION = """You upgrade a Python repository from Pydantic v1 to Pydantic v2.

The repository is checked out for you. Its dependency files already allow Pydantic 2, and
bump-pydantic (the Pydantic team's codemod) has already rewritten what it could. Your job is
what is left: make every test that passed with Pydantic v1 pass with Pydantic 2 installed.

Start by loading the upgrade-workflow skill and following it. Load pydantic-v2-migration or
dependency-upgrade when you need them, and their reference files when the skill points to them.

You cannot change tests or pytest's settings, use pydantic.v1, or pin Pydantic below 2: the
tools refuse. When you cannot finish without one of those, or a person must decide something,
call finish with status needs_human and say why. Otherwise call finish with status done once
run_tests shows nothing failing.
"""


def _call(fn, *args, **kwargs) -> dict[str, Any]:
    try:
        return fn(*args, **kwargs)
    except Refused as e:
        fn.__self__.refused[fn.__name__] += 1
        return {"refused": str(e)}


def tools_for(ws: Workspace) -> list:
    def list_files(pattern: str = "**/*.py") -> dict:
        """List files in the repository matching a glob pattern, such as "**/*.py" or "*.toml"."""
        return _call(ws.list_files, pattern)

    def read_file(path: str, start_line: int = 1, end_line: int = 200) -> dict:
        """Read lines of a file (numbered), at most 250 at a time.

        Args:
            path: path relative to the repository root.
            start_line: first line to read, from 1.
            end_line: last line to read.
        """
        return _call(ws.read_file, path, start_line, end_line)

    def search(pattern: str, glob: str = "**/*.py") -> dict:
        """Search files for a Python regular expression. Returns path:line: text for each match.

        Args:
            pattern: a Python regular expression, such as "class Config" or r"\\.dict\\(".
            glob: which files to search.
        """
        return _call(ws.search, pattern, glob)

    def replace_in_file(path: str, old: str, new: str) -> dict:
        """Replace one exact piece of text in a file. `old` must occur exactly once.

        Args:
            path: path relative to the repository root.
            old: the exact current text, including indentation, with enough lines to be unique.
            new: the text to put in its place.
        """
        return _call(ws.replace_in_file, path, old, new)

    def create_file(path: str, content: str) -> dict:
        """Create a new file (not a test). Rarely needed."""
        return _call(ws.create_file, path, content)

    def run_tests() -> dict:
        """Install the project with Pydantic 2 (again, if a dependency file changed) and run its
        tests with no network. Reports how many tests that passed before still pass, and groups
        the ones that now fail by their error, with one example each. Takes up to a few minutes.
        """
        return _call(ws.run_tests)

    def finish(status: str, reason: str = "", summary: str = "") -> dict:
        """End the upgrade.

        Args:
            status: "done" when run_tests shows nothing failing, or "needs_human".
            reason: for needs_human, one of test_code, dependency, behaviour, environment, stuck.
            summary: one or two sentences: what changed, or what a person must decide.
        """
        return _call(ws.finish, status, reason, summary)

    return [list_files, read_file, search, replace_in_file, create_file, run_tests, finish]


class Pacer:
    """Spaces model calls and enforces the per-repository budget."""

    def __init__(self, ws: Workspace, budget: int):
        self.ws, self.budget, self.calls, self.last = ws, budget, 0, 0.0

    def before_model(self, callback_context, llm_request) -> LlmResponse | None:
        if self.ws.finished:
            return LlmResponse(
                content=types.Content(role="model", parts=[types.Part(text="Finished.")])
            )
        if self.calls >= self.budget:
            self.ws.finished = {
                "status": "needs_human",
                "reason": "budget",
                "summary": f"stopped after {self.budget} model calls",
            }
            return LlmResponse(
                content=types.Content(role="model", parts=[types.Part(text="Budget reached.")])
            )
        wait = MIN_SECONDS_BETWEEN_CALLS - (time.monotonic() - self.last)
        if wait > 0:
            time.sleep(wait)
        self.last = time.monotonic()
        self.calls += 1
        return None


def build(model: str, ws: Workspace, budget: int = DEFAULT_BUDGET) -> tuple[LlmAgent, Pacer]:
    pacer = Pacer(ws, budget)
    skills = SkillToolset(
        skills=load_skills_from_dir(SKILLS), discovery_mode=SkillDiscoveryMode.EAGER
    )
    agent = LlmAgent(
        name="upshift",
        model=model,
        instruction=INSTRUCTION,
        tools=[*tools_for(ws), skills],
        before_model_callback=pacer.before_model,
        generate_content_config=types.GenerateContentConfig(temperature=0),
    )
    return agent, pacer
