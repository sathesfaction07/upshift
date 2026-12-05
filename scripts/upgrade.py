"""Upgrade the screened repositories: codemod first, then the agent on what the codemod left.

For each gradeable repository that bumping the pin alone breaks:
1. Fresh checkout; allow Pydantic 2 in the dependency files; run bump-pydantic (source only).
2. Grade that patch from a clean clone. If it already succeeds, the agent is not needed.
3. Otherwise the agent continues from the codemod's result, and its final patch is graded the
   same way.

Results append to runs/upgrades.jsonl (resumable), patches go to runs/patches/ and each
agent's tool calls to runs/transcripts/. Usage:

    python scripts/upgrade.py --limit 5            # needs GOOGLE_API_KEY
    python scripts/upgrade.py --only owner/repo --budget 40
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from upshift import codemod, sandbox, scan  # noqa: E402
from upshift.grade import grade, make_patch  # noqa: E402
from upshift.workspace import Workspace  # noqa: E402

RUNS = ROOT / "runs"
OUT = RUNS / "upgrades.jsonl"
WORK = ROOT / "work"
NUDGE = (
    "Continue the upgrade: run the tests, fix what fails, and call finish when the tests pass "
    "or a person must decide."
)
QUOTA = ("RESOURCE_EXHAUSTED", "PerDay", "per day")


def slug(name: str) -> str:
    return name.replace("/", "__")


def targets() -> list[dict]:
    """Screened repositories with passing v1 tests that the pin bump alone breaks."""
    out = []
    for line in (ROOT / "corpus" / "screen.jsonl").read_text("utf-8").splitlines():
        r = json.loads(line) if line else {}
        if r.get("stage") == "install_v2" or (
            r.get("stage") == "done" and r["still_passing_on_v2"] < r["v1_passing"]
        ):
            out.append(r)
    return out


async def run_agent(model: str, ws: Workspace, budget: int, transcript: Path) -> dict:
    from google.adk.runners import Runner
    from google.adk.sessions import InMemorySessionService
    from google.genai import types

    from upshift.agent import build

    agent, pacer = build(model, ws, budget)
    sessions = InMemorySessionService()
    runner = Runner(app_name="upshift", agent=agent, session_service=sessions)
    session = await sessions.create_session(app_name="upshift", user_id="upshift")
    error = ""
    with transcript.open("w", encoding="utf-8") as log:
        for turn in range(4):
            text = "Upgrade this repository to Pydantic 2." if turn == 0 else NUDGE
            try:
                async for event in runner.run_async(
                    user_id="upshift",
                    session_id=session.id,
                    new_message=types.Content(role="user", parts=[types.Part(text=text)]),
                ):
                    for part in (event.content.parts if event.content else None) or []:
                        if part.function_call:
                            fc = part.function_call
                            log.write(json.dumps({"t": round(time.time()), "call": fc.name,
                                                  "args": dict(fc.args or {})}) + "\n")  # fmt: skip
                        elif part.function_response:
                            resp = json.dumps(part.function_response.response, default=str)
                            log.write(json.dumps({"result": resp[:4000]}) + "\n")
                        elif part.text and not part.thought:
                            log.write(json.dumps({"said": part.text[:2000]}) + "\n")
            except Exception as e:  # an outage ends the attempt; quota ends the whole run
                error = f"{type(e).__name__}: {str(e)[:300]}"
                break
            if ws.finished:
                break
    await runner.close()
    return {"model_calls": pacer.calls, "error": error}


def upgrade(c: dict, model: str, budget: int, use_agent: bool) -> dict:
    name, commit = c["name"], c["commit"]
    baseline = set(
        json.loads((ROOT / "corpus" / "baselines" / f"{slug(name)}.json").read_text("utf-8"))[
            "passed"
        ]
    )
    rec: dict = {"name": name, "commit": commit, "baseline": len(baseline), "model": model}
    repo = sandbox.checkout(name, commit, WORK / "agent")
    rec["pins_changed"] = scan.relax_pins(repo)
    cm = codemod.run(repo)
    rec["codemod"] = {k: v for k, v in cm.items() if k != "log"}
    patch = make_patch(repo)
    (RUNS / "patches" / f"{slug(name)}.codemod.patch").write_text(patch, "utf-8")
    g = grade(name, commit, patch, baseline, WORK / "grade", "grade")
    rec["codemod_grade"] = g.as_dict()
    if g.success or not use_agent:
        rec["result"] = "codemod" if g.success else "not_attempted"
        return rec

    ws = Workspace(repo=repo, slug=slug(name), baseline=baseline)
    started = time.time()
    rec["agent"] = asyncio.run(
        run_agent(model, ws, budget, RUNS / "transcripts" / f"{slug(name)}.jsonl")
    )
    rec["agent"].update(
        seconds=round(time.time() - started), test_runs=ws.test_runs, edits=ws.edits,
        finished=ws.finished, refused=dict(ws.refused),
    )  # fmt: skip
    patch = make_patch(repo, ws.created)
    (RUNS / "patches" / f"{slug(name)}.agent.patch").write_text(patch, "utf-8")
    g = grade(name, commit, patch, baseline, WORK / "grade", "grade")
    rec["agent_grade"] = g.as_dict()
    rec["result"] = "agent" if g.success else "needs_human"
    subprocess.run(["docker", "volume", "rm", "-f", sandbox.volume(slug(name), "agent")],
                   capture_output=True)  # fmt: skip
    return rec


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--model", default="gemini-3.5-flash-lite")
    p.add_argument("--budget", type=int, default=40, help="model calls per repository")
    p.add_argument("--limit", type=int, default=100)
    p.add_argument("--only", nargs="*")
    p.add_argument("--no-agent", action="store_true", help="codemod baseline only")
    p.add_argument("--out", type=Path, default=None, help="default runs/upgrades.jsonl")
    args = p.parse_args()
    out = args.out or (RUNS / "codemod.jsonl" if args.no_agent else OUT)
    if not args.no_agent and not os.environ.get("GOOGLE_API_KEY"):
        print("GOOGLE_API_KEY is not set")
        return 2
    for d in ("patches", "transcripts"):
        (RUNS / d).mkdir(parents=True, exist_ok=True)
    done = set()
    if out.exists():
        done = {json.loads(x)["name"] for x in out.read_text("utf-8").splitlines() if x}
    todo = [c for c in targets() if c["name"] not in done]
    if args.only:
        todo = [c for c in todo if c["name"] in args.only]
    todo = todo[: args.limit]
    print(f"{len(todo)} to upgrade ({len(done)} already in {out.name})", flush=True)
    for c in todo:
        rec = upgrade(c, args.model, args.budget, not args.no_agent)
        err = (rec.get("agent") or {}).get("error", "")
        if any(q in err for q in QUOTA) and "PerMinute" not in err:
            print(f"{c['name']}: stopped on the daily quota; run again after it resets")
            return 3
        with out.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec) + "\n")
        print(f"{c['name']:<50} {rec['result']}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
