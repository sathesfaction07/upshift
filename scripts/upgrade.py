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
from upshift.grade import grade, make_patch, write_patch  # noqa: E402
from upshift.workspace import Workspace  # noqa: E402

RUNS = ROOT / "runs"
OUT = RUNS / "upgrades.jsonl"
WORK = ROOT / "work"
NUDGE = (
    "Continue the upgrade: run the tests, fix what fails, and call finish when the tests pass "
    "or a person must decide."
)
DAILY = "PerDay"  # in the quota id of a 429 that lasts until the daily reset
TRANSIENT = ("RESOURCE_EXHAUSTED", "429", "503", "UNAVAILABLE", "overloaded", "ReadError",
             "ConnectError", "RemoteProtocolError", "getaddrinfo")  # fmt: skip
MAX_TRANSIENT = 8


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
        nudges, waits = 0, 0
        text = "Upgrade this repository to Pydantic 2."
        while nudges < 4:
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
                nudges += 1
            except Exception as e:
                full = f"{type(e).__name__}: {e}"
                error = full[:600]
                if DAILY in full:  # ends the whole run; it resumes after the reset
                    error = "daily quota: " + error
                    break
                if not any(x in full for x in TRANSIENT) or waits >= MAX_TRANSIENT:
                    break
                # A per-minute limit (requests or input tokens) or an overloaded model: wait,
                # then continue the same conversation.
                waits += 1
                log.write(json.dumps({"waited": 70, "after": full[:300]}) + "\n")
                await asyncio.sleep(70)
                error = ""
            if ws.finished:
                break
            text = NUDGE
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
    write_patch(RUNS / "patches" / f"{slug(name)}.codemod.patch", patch)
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
    if ws.infra_error:
        raise sandbox.InfraError(ws.infra_error)
    # What the pins, the codemod and the agent changed, and nothing the tests wrote.
    touched = {*rec["pins_changed"], *cm["files_changed"], *ws.edited}
    patch = make_patch(repo, ws.created, only=touched)
    write_patch(RUNS / "patches" / f"{slug(name)}.agent.patch", patch)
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
        try:
            rec = upgrade(c, args.model, args.budget, not args.no_agent)
        except sandbox.InfraError as e:
            print(f"{c['name']}: stopped, Docker failed ({e}); run again to resume", flush=True)
            return 4
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as e:
            # Not recorded, so the next run tries this repository again.
            print(f"{c['name']}: skipped for now ({e})", flush=True)
            continue
        err = (rec.get("agent") or {}).get("error", "")
        if err.startswith("daily quota"):
            print(f"{c['name']}: stopped on the daily quota; run again after it resets")
            return 3
        if err and not rec["agent"]["finished"]:
            # The model was away or the program broke. Neither says anything about the upgrade.
            print(f"{c['name']}: not recorded, the attempt broke off ({err[:200]})", flush=True)
            continue
        with out.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec) + "\n")
        print(f"{c['name']:<50} {rec['result']}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
