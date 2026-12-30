"""Faults found by reading the code. Each test failed before its fix. None needs Docker."""

import json
import subprocess
from pathlib import Path

import pytest

from upshift import grade as grading
from upshift import sandbox, scan
from upshift.grade import make_patch, patch_stats
from upshift.sandbox import TestRun as Run
from upshift.sandbox import parse_junit, poetry_spec
from upshift.workspace import V1_NAMESPACE, Refused, Workspace, pins_below_2

SETTINGS = "[tool.pytest.ini_options]\nfilterwarnings = ['error']\n"


def git(repo: Path, *args: str) -> None:
    me = ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "core.autocrlf=false"]
    subprocess.run(["git", "-C", str(repo), *me, *args], check=True, capture_output=True)


@pytest.fixture
def ws(tmp_path):
    repo = tmp_path / "repo"
    for name, text in {
        "pkg/models.py": "from pydantic import BaseModel\nX = 1\n",
        "pkg/windows.py": "A = 1\r\nB = 2\r\nC = 3\r\n",
        "tests/test_models.py": "def test_x():\n    assert True\n",
        "tests/data file.json": "{}\n",
        "requirements.txt": "pydantic>=2\n",
        "pyproject.toml": SETTINGS,
    }.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_bytes(text.encode())
    git(repo, "init", "-q")
    git(repo, "config", "core.autocrlf", "false")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "x")
    return Workspace(repo=repo, slug="t", baseline={"tests.test_models::test_x"})


def play(monkeypatch, installed=True, outcome="passed"):
    """Docker's part: an install and a test run with a chosen result."""
    monkeypatch.setattr(
        sandbox, "install", lambda *a: (installed, "2.9.0", "no such version", False)
    )
    monkeypatch.setattr(
        sandbox, "run_tests", lambda *a: Run(outcomes={"tests.test_models::test_x": outcome})
    )


# --- saying "done" ---------------------------------------------------------------------------


def test_done_is_refused_when_the_install_failed(ws, monkeypatch):
    play(monkeypatch, installed=False)
    ws.run_tests()
    with pytest.raises(Refused, match="still has failures"):
        ws.finish("done")


def test_done_is_refused_when_files_changed_after_the_last_run(ws, monkeypatch):
    play(monkeypatch)
    ws.run_tests()
    ws.replace_in_file("pkg/models.py", "X = 1", "X = broken")
    with pytest.raises(Refused, match="run the tests again"):
        ws.finish("done")
    ws.run_tests()
    assert ws.finish("done") == {"ok": True}


def test_an_unknown_reason_is_refused(ws):
    with pytest.raises(Refused, match="reason must be one of"):
        ws.finish("needs_human", "tests_need_changing")


# --- the rules -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "from pydantic import BaseModel, v1\n",
        "from pydantic import (\n    BaseModel,\n    v1,\n)\n",
        "from pydantic.v1 import BaseModel\n",
    ],
)
def test_every_way_to_import_the_old_api_is_seen(text):
    assert V1_NAMESPACE.search(text)
    assert not V1_NAMESPACE.search("from pydantic import BaseModel\nv1 = 1\n")


def test_two_harmless_edits_cannot_add_up_to_a_forbidden_one(ws):
    ws.replace_in_file("pkg/models.py", "from pydantic import", "from pydantic.vX import")
    with pytest.raises(Refused, match=r"pydantic\.v1"):
        ws.replace_in_file("pkg/models.py", "vX", "v1")


@pytest.mark.parametrize(
    ("text", "below"),
    [
        ("pydantic~=1.10", True),
        ("pydantic<=1.10.13", True),
        ("pydantic>=1.8, <1.11", True),
        ("pydantic (>=1.10,<2.0)", True),
        ('pydantic = "~1.10"', True),
        ("pydantic>=1.10", False),
        ("pydantic>=1.10,<3", False),
        ("pydantic (>=2.0,<3.0)", False),
        ("pydantic<2.5", False),
        ("pydantic-settings<2", False),
    ],
)
def test_every_way_to_pin_below_2_is_seen(text, below):
    assert pins_below_2(text) is below


def test_versions_in_brackets_are_relaxed_too():
    assert scan.relax_text('"pydantic (>=1.10,<2.0)",', "plain") == '"pydantic>=2",'
    assert scan.relax_text('"pydantic (>=2.1,<3.0)",', "plain") == '"pydantic (>=2.1,<3.0)",'


def test_what_pytest_is_told_is_part_of_the_tests(ws):
    with pytest.raises(Refused, match="settings pytest reads"):
        ws.replace_in_file("pyproject.toml", "'error'", "'ignore'")
    with pytest.raises(Refused, match="settings pytest reads"):
        ws.create_file("setup.cfg", "[tool:pytest]\naddopts = -p pkg.fake\n")
    assert (ws.repo / "pyproject.toml").read_text() == SETTINGS
    assert not (ws.repo / "setup.cfg").exists() and ws.edits == 0
    ws.replace_in_file("pyproject.toml", "[tool.pytest", "[project]\nname = 'x'\n[tool.pytest")


@pytest.mark.parametrize("path", ["pydantic/__init__.py", "src/pydantic.py", "sitecustomize.py"])
def test_no_file_can_stand_in_for_pydantic(ws, path):
    with pytest.raises(Refused, match="stand in"):
        ws.create_file(path, "VERSION = '2.9.0'\n")


def test_refusals_are_counted(ws):
    from upshift.agent import tools_for

    tools = {t.__name__: t for t in tools_for(ws)}
    assert "refused" in tools["replace_in_file"]("tests/test_models.py", "True", "1")
    assert ws.refused == {"replace_in_file": 1}


# --- reading and editing files ---------------------------------------------------------------


@pytest.mark.parametrize("pattern", ["../*", "..\\*", "../**/*.py", "", "C:/*", "/*"])
def test_a_pattern_leading_outside_is_refused_and_does_not_end_the_run(ws, pattern):
    (ws.repo.parent / "secret.py").write_text("KEY = 1\n")
    for tool in (ws.list_files, lambda p: ws.search("KEY", p)):
        with pytest.raises(Refused):
            tool(pattern)


def test_an_edit_keeps_windows_line_endings(ws):
    ws.replace_in_file("pkg/windows.py", "A = 1\nB = 2", "A = 1\nB = 5")
    assert (ws.repo / "pkg/windows.py").read_bytes() == b"A = 1\r\nB = 5\r\nC = 3\r\n"
    (ws.repo / "requirements.txt").write_bytes(b"pydantic<2\r\nfastapi\r\n")
    scan.relax_pins(ws.repo)
    assert (ws.repo / "requirements.txt").read_bytes() == b"pydantic>=2\r\nfastapi\r\n"


# --- grading ---------------------------------------------------------------------------------


def test_a_changed_test_file_with_a_space_in_its_name_is_seen(ws):
    (ws.repo / "tests/data file.json").write_text("[]\n")
    stats = patch_stats(ws.repo, make_patch(ws.repo))
    assert stats["tests"] == ["tests/data file.json"]
    assert (stats["added"], stats["removed"]) == (1, 1)


def test_files_the_tests_rewrote_are_not_part_of_the_upgrade(ws):
    ws.replace_in_file("pkg/models.py", "X = 1", "X = 2")
    (ws.repo / "tests/data file.json").write_text("[]\n")  # as a test run might
    assert patch_stats(ws.repo, make_patch(ws.repo, only=ws.edited))["files"] == ["pkg/models.py"]
    assert make_patch(ws.repo, only=set()) == ""


@pytest.mark.parametrize(
    ("name", "old", "new", "ok"),
    [
        ("pkg/models.py", "X = 1", "X = 2", True),
        ("pkg/models.py", "import BaseModel", "import (\n    BaseModel,\n    v1,\n)", False),
        ("pyproject.toml", "'error'", "'ignore'", False),
        ("tests/test_models.py", "True", "1", False),
    ],
)
def test_the_grader_checks_the_rules_again(ws, monkeypatch, name, old, new, ok):
    """Whatever the tools allowed: here the change is made behind their back."""
    path = ws.repo / name
    text = path.read_text()
    path.write_text(text.replace(old, new), newline="")
    patch = make_patch(ws.repo)
    path.write_text(text, newline="")
    play(monkeypatch)
    monkeypatch.setattr(sandbox, "checkout", lambda *a: ws.repo)
    monkeypatch.setattr(sandbox, "volume", lambda *a: "none")
    real = subprocess.run
    monkeypatch.setattr(
        grading.subprocess, "run", lambda a, **k: None if a[0] == "docker" else real(a, **k)
    )
    g = grading.grade("a/b", "HEAD", patch, ws.baseline, ws.repo, "t")
    assert g.success is ok, g.as_dict()


def test_a_test_listed_twice_counts_as_its_worst_result():
    case = '<testcase classname="a" name="b">{}</testcase>'
    for order in (("", "<error/>"), ("<error/>", "")):
        xml = "<s>" + "".join(case.format(x) for x in order) + "</s>"
        assert parse_junit(xml)[0] == {"a::b": "error"}


# --- containers ------------------------------------------------------------------------------


def test_code_in_a_container_cannot_leave_commands_for_git_on_the_host(ws, monkeypatch):
    # What it could do: git runs this when the host next looks at the checkout.
    ran = ws.repo.parent / "ran"
    git(ws.repo, "config", "core.fsmonitor", f"echo x > '{ran.as_posix()}'; false")
    subprocess.run(["git", "-C", str(ws.repo), "status"], capture_output=True)
    assert ran.exists()

    calls = []
    monkeypatch.setattr(sandbox, "_run", lambda args, t: (calls.append(args), (0, "", False))[1])
    monkeypatch.setattr(sandbox.subprocess, "run", lambda *a, **k: None)
    sandbox.run_tests(ws.repo, "t", "e")
    monkeypatch.setattr(sandbox, "install_script", lambda *a: "")
    sandbox.install(ws.repo, "t", "e", "pydantic>=2")
    for args in calls:
        assert any(a.endswith("/.git:/src/.git:ro") for a in args)
    assert len(calls) == 2


@pytest.mark.parametrize(
    ("spec", "pip"),
    [
        ("^1.2 || ^2.0", ""),
        ("^1.0,<1.5", ">=1.0,<2,<1.5"),
        ([{"version": "^1", "python": "<3.8"}, {"version": "^2"}], ""),
    ],
)
def test_poetry_versions_with_more_than_one_part(spec, pip):
    assert poetry_spec(spec) == pip


# --- the published results -------------------------------------------------------------------


def test_the_report_counts_match_the_screen():
    root = Path(__file__).parents[1]
    screen = [json.loads(x) for x in (root / "corpus/screen.jsonl").read_text("utf-8").splitlines()]
    results = json.loads((root / "reports/results.json").read_text("utf-8"))
    graded = [r for r in screen if r["stage"] in ("done", "install_v2")]
    easy = [r for r in graded if r.get("still_passing_on_v2", 0) >= r.get("v1_passing", 1)]
    assert (len(screen), len(graded), len(easy), len(results)) == (141, 29, 7, 22)
