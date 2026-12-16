"""Screen candidate repositories: which can be graded, and what bumping the pin alone does.

For each candidate, at its pinned commit:
1. Count its Pydantic v1 API uses (source and tests).
2. Install it with pydantic<2 and run its tests with no network. A repository is gradeable
   only if some tests pass this way: those passing tests are the target the upgrade must keep.
3. Allow Pydantic 2 in its dependency files, reinstall with pydantic>=2 and run the tests
   again. This is the "bump the pin and see" baseline: what breaks with no code change.

Results append to corpus/screen.jsonl (resumable); passing test ids per repository go to
corpus/baselines/. Usage:

    python scripts/screen.py --limit 40 --workers 4
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from upshift import sandbox, scan  # noqa: E402

WORK = ROOT / "work" / "repos"
OUT = ROOT / "corpus" / "screen.jsonl"
BASELINES = ROOT / "corpus" / "baselines"


def slug(name: str) -> str:
    return name.replace("/", "__")


def screen(c: dict) -> dict:
    name, commit = c["nameWithOwner"], c["defaultBranchRef"]["target"]["oid"]
    rec: dict = {"name": name, "commit": commit, "license": c["licenseInfo"]["spdxId"]}
    started = time.time()
    try:
        repo = sandbox.checkout(name, commit, WORK)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as e:
        return {**rec, "stage": "clone", "error": str(e)[:300]}
    use = scan.usages(repo)
    rec["usages"] = {k: dict(v) for k, v in use.items()}
    if not use["source"]:
        return {**rec, "stage": "scan", "error": "no source file imports pydantic"}

    ok, version, log, _ = sandbox.install(repo, slug(name), "v1", "pydantic<2")
    rec["v1_pydantic"] = version
    if not ok:
        return {**rec, "stage": "install_v1", "error": log[-1500:]}
    v1 = sandbox.run_tests(repo, slug(name), "v1")
    rec["v1"] = v1.counts()
    if not v1.passed:
        return {**rec, "stage": "test_v1", "error": v1.output[-1500:]}
    BASELINES.mkdir(parents=True, exist_ok=True)
    (BASELINES / f"{slug(name)}.json").write_text(
        json.dumps({"name": name, "commit": commit, "pydantic": version,
                    "passed": sorted(v1.passed)}, indent=1),
        "utf-8",
    )  # fmt: skip

    rec["pins_changed"] = scan.relax_pins(repo)
    ok, version, log, _ = sandbox.install(repo, slug(name), "v2", "pydantic>=2")
    rec["v2_pydantic"] = version
    if not ok:
        rec.update(stage="install_v2", v2_install_error=log[-1500:])
    else:
        v2 = sandbox.run_tests(repo, slug(name), "v2")
        kept = v1.passed & v2.passed
        rec.update(
            stage="done",
            v2=v2.counts(),
            v1_passing=len(v1.passed),
            still_passing_on_v2=len(kept),
            v2_output=v2.output[-1500:],
        )
    subprocess.run(["git", "-C", str(repo), "checkout", "-q", "-f", commit], check=False)
    rec["seconds"] = round(time.time() - started)
    return rec


def screen_and_clean(c: dict) -> dict:
    try:
        return screen(c)
    finally:  # environments are rebuilt for each upgrade; keeping 2 per repository fills the disk
        s = slug(c["nameWithOwner"])
        for env in ("v1", "v2"):
            subprocess.run(["docker", "volume", "rm", "-f", sandbox.volume(s, env)],
                           capture_output=True)  # fmt: skip


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--limit", type=int, default=40)
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--only", nargs="*", help="repository names to screen")
    args = p.parse_args()
    candidates = json.loads((ROOT / "corpus" / "candidates.json").read_text("utf-8"))
    done = set()
    if OUT.exists():
        done = {json.loads(x)["name"] for x in OUT.read_text("utf-8").splitlines() if x}
    todo = [c for c in candidates if c["nameWithOwner"] not in done]
    if args.only:
        todo = [c for c in todo if c["nameWithOwner"] in args.only]
    todo = todo[: args.limit]
    print(f"{len(todo)} to screen ({len(done)} already in {OUT.name})", flush=True)
    with ThreadPoolExecutor(args.workers) as pool:
        futures = {pool.submit(screen_and_clean, c): c["nameWithOwner"] for c in todo}
        for f in as_completed(futures):
            try:
                rec = f.result()
            except Exception as e:  # a harness bug for one repository must not stop the rest
                rec = {"name": futures[f], "stage": "crash", "error": f"{type(e).__name__}: {e}"}
            with OUT.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec) + "\n")
            print(
                f"{rec['name']:<50} {rec['stage']:<11} v1={rec.get('v1', '')} "
                f"kept={rec.get('still_passing_on_v2', '')}/{rec.get('v1_passing', '')}",
                flush=True,
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
