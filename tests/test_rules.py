from pathlib import Path

import pytest

from upshift import scan
from upshift.sandbox import installable, parse_junit
from upshift.workspace import PIN_BELOW_2, Refused, Workspace, group_failures, signature


@pytest.mark.parametrize(
    ("text", "caps_below_2"),
    [
        ("pydantic<2", True),
        ("pydantic>=1.8,<2.0", True),
        ('"pydantic>=1.10,<2",', True),
        ("pydantic==1.10.2", True),
        ("pydantic[email]<2", True),
        ('pydantic = "^1.10"', True),
        ('pydantic = {version = "^1.10", extras = ["email"]}', True),
        ("pydantic>=2", False),
        ("pydantic>=2,<3", False),
        ("pydantic<2.5", False),
        ("pydantic-settings<2.5", False),
        ('pydantic = ">=2"', False),
    ],
)
def test_pin_below_2(text, caps_below_2):
    assert bool(PIN_BELOW_2.search(text)) is caps_below_2


@pytest.mark.parametrize(
    ("before", "kind", "after"),
    [
        ("pydantic<2\nfastapi\n", "plain", "pydantic>=2\nfastapi\n"),
        ("pydantic[email]>=1.8,<2.0 ; python_version>'3'\n", "plain",
         "pydantic[email]>=2; python_version>'3'\n"),
        ('install_requires=["pydantic>=1.10,<2", "x"]', "plain",
         'install_requires=["pydantic>=2", "x"]'),
        ('pydantic = "^1.10"\n', "poetry", 'pydantic = ">=2"\n'),
        ('pydantic = {version = "^1.9", extras = ["dotenv"]}\n', "poetry",
         'pydantic = {version = ">=2", extras = ["dotenv"]}\n'),
        ("pydantic\n", "plain", "pydantic\n"),
        ("pydantic-settings<2\n", "plain", "pydantic-settings<2\n"),
        ("pydantic>=2.1\n", "plain", "pydantic>=2.1\n"),
    ],
)  # fmt: skip
def test_relax_text(before, kind, after):
    assert scan.relax_text(before, kind) == after


def test_poetry_line_is_not_mangled_by_the_plain_pass():
    text = scan.relax_text('pydantic = "^1.10"\n', "poetry")
    assert scan.relax_text(text, "plain") == 'pydantic = ">=2"\n'


def make_repo(tmp_path: Path) -> Workspace:
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "models.py").write_text("from pydantic import BaseModel\nX = 1\n")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_models.py").write_text("def test_x():\n    assert True\n")
    (tmp_path / "requirements.txt").write_text("pydantic<2\n")
    return Workspace(repo=tmp_path, slug="t", baseline={"tests.test_models::test_x"})


def test_tests_are_read_only(tmp_path):
    ws = make_repo(tmp_path)
    with pytest.raises(Refused, match="test file"):
        ws.replace_in_file("tests/test_models.py", "assert True", "assert 1")
    with pytest.raises(Refused, match="test file"):
        ws.create_file("tests/conftest.py", "x = 1\n")


def test_no_v1_namespace_and_no_pin_back(tmp_path):
    ws = make_repo(tmp_path)
    with pytest.raises(Refused, match=r"pydantic.v1"):
        ws.replace_in_file("pkg/models.py", "from pydantic import", "from pydantic.v1 import")
    with pytest.raises(Refused, match="pin below 2"):
        ws.replace_in_file("requirements.txt", "pydantic<2", "pydantic<2.0")
    ws.replace_in_file("requirements.txt", "pydantic<2", "pydantic>=2")
    assert (tmp_path / "requirements.txt").read_text() == "pydantic>=2\n"


def test_paths_stay_inside(tmp_path):
    ws = make_repo(tmp_path)
    with pytest.raises(Refused, match="outside"):
        ws.read_file("../secret.txt")
    with pytest.raises(Refused, match="exactly once"):
        ws.replace_in_file("pkg/models.py", "missing text", "y")


def test_cannot_finish_done_with_failures(tmp_path):
    ws = make_repo(tmp_path)
    with pytest.raises(Refused, match="still has failures"):
        ws.finish("done")
    ws.test_runs, ws.last_failing = 1, {"tests.test_models::test_x"}
    with pytest.raises(Refused, match="still has failures"):
        ws.finish("done")
    ws.finish("needs_human", "test_code", "the test asserts a v1 error message")
    assert ws.finished["status"] == "needs_human"


def test_installable(tmp_path):
    (tmp_path / "setup.cfg").write_text("[flake8]\nmax-line-length = 100\n")
    assert not installable(tmp_path)
    (tmp_path / "pyproject.toml").write_text("[tool.ruff]\nline-length = 100\n")
    assert not installable(tmp_path)
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "x"\n')
    assert installable(tmp_path)


def test_junit_and_grouping():
    xml = """<testsuites><testsuite>
      <testcase classname="tests.test_a" name="test_ok"/>
      <testcase classname="tests.test_a" name="test_bad"><failure message="boom">E   pydantic_core._pydantic_core.ValidationError: 1 validation error for User
E   TypeError: x</failure></testcase>
      <testcase classname="tests.test_a" name="test_bad2"><failure message="boom">E   pydantic_core._pydantic_core.ValidationError: 3 validation error for User</failure></testcase>
      <testcase classname="tests.test_a" name="test_skip"><skipped/></testcase>
    </testsuite></testsuites>"""  # noqa: E501
    outcomes, messages = parse_junit(xml)
    assert outcomes == {
        "tests.test_a::test_ok": "passed",
        "tests.test_a::test_bad": "failed",
        "tests.test_a::test_bad2": "failed",
        "tests.test_a::test_skip": "skipped",
    }
    groups = group_failures(["tests.test_a::test_bad", "tests.test_a::test_bad2"], messages)
    assert len(groups) == 1 and groups[0]["tests"] == 2
    assert "ValidationError: N validation error" in groups[0]["error"]
    assert signature("") == "no message"


@pytest.mark.parametrize(
    ("spec", "pip"),
    [
        ("^1.10", ">=1.10,<2"),
        ("^0.95.1", ">=0.95.1,<0.96"),
        ("~1.2", ">=1.2,<1.3"),
        ("1.4.2", "==1.4.2"),
        (">=1,<3", ">=1,<3"),
        ("*", ""),
        ({"version": "^2.0", "extras": ["x"]}, ">=2.0,<3"),
    ],
)
def test_poetry_spec(spec, pip):
    from upshift.sandbox import poetry_spec

    assert poetry_spec(spec) == pip


def test_patch_round_trips_byte_for_byte(tmp_path):
    from upshift.grade import read_patch, write_patch

    patch = "-a\n+b\r\n+caf\udce9\n"  # LF, CRLF and a byte that is not UTF-8
    write_patch(tmp_path / "p.patch", patch)
    assert (tmp_path / "p.patch").read_bytes() == b"-a\n+b\r\n+caf\xe9\n"
    assert read_patch(tmp_path / "p.patch") == patch


def test_docker_failure_is_not_a_repository_failure(tmp_path, monkeypatch):
    from upshift import sandbox

    ws = make_repo(tmp_path)

    def down(*a, **k):
        raise sandbox.InfraError("docker daemon is not running")

    monkeypatch.setattr(sandbox, "install", down)
    with pytest.raises(sandbox.InfraError):
        ws.run_tests()
    assert ws.infra_error


def test_dev_tool_versions_are_honoured_only_when_the_upgrade_changed_them(tmp_path):
    import subprocess

    from upshift.sandbox import extras_and_groups

    def write(httpx: str) -> None:
        (tmp_path / "pyproject.toml").write_text(
            '[tool.poetry]\nname = "x"\n[tool.poetry.dev-dependencies]\n'
            f'pytest = "==6.1.2"\n{httpx}'
        )

    git = ["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@example.com"]
    write("")
    for args in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "x"]):
        subprocess.run([*git, *args], check=True, capture_output=True)
    assert extras_and_groups(tmp_path)[1] == ["pytest"]
    write('httpx = "<0.28"\n')
    assert extras_and_groups(tmp_path)[1] == ["pytest", "httpx<0.28"]


@pytest.mark.parametrize(
    "stderr",
    [
        "Error response from daemon: Docker Desktop is unable to start",
        "request returned 500 for http://%2F%2F.%2Fpipe%2FdockerDesktopLinuxEngine/v1.56",
        "Cannot connect to the Docker daemon",
    ],
)
def test_docker_failures_are_not_test_failures(stderr):
    from upshift.sandbox import DOCKER_DOWN

    assert DOCKER_DOWN.search(stderr)
    assert not DOCKER_DOWN.search("ERROR: No matching distribution found for foo==1.0")
