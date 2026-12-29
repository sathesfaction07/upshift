"""Turn the runs and the causes into reports/results.json and reports/results.md.

The published results come from runs/ on the author's computer, which is not in the repository.
With your own runs, pass --out to keep yours apart. A repository that was not upgraded and has no
cause in reports/causes.yaml is listed as "not looked at yet": a person has to read why.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
CAUSES = {
    "tests_use_v1": "The tests themselves use v1. A person has to change them",
    "dependency": "A dependency does not work with v2",
    "agent_mistake": "The agent's change was wrong, and it blamed the tests",
    "budget": "It used up its 40 model calls",
    "gave_up": "It gave up on a library built on Pydantic's internals",
    "not_read": "Not looked at yet",
}


def rows(path: Path) -> dict[str, dict]:
    lines = path.read_text("utf-8").splitlines()
    return {r["name"]: r for r in (json.loads(line) for line in lines if line.strip())}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--out", type=Path, default=ROOT / "reports", help="folder for the two files")
    folder = p.parse_args().out
    folder.mkdir(parents=True, exist_ok=True)
    for name, script in (("upgrades", "upgrade"), ("regraded", "regrade")):
        if not (ROOT / f"runs/{name}.jsonl").exists():
            raise SystemExit(f"runs/{name}.jsonl is missing: run scripts/{script}.py first")
    runs, final = rows(ROOT / "runs/upgrades.jsonl"), rows(ROOT / "runs/regraded.jsonl")
    causes = yaml.safe_load((ROOT / "reports/causes.yaml").read_text("utf-8"))
    out = []
    for name, r in runs.items():
        if name not in final:
            raise SystemExit(f"{name} has not been graded again: run scripts/regrade.py")
        g, agent = final[name]["grade"], r.get("agent") or {}
        by = final[name]["by"] if g["success"] else None
        said = (agent.get("finished") or {}).get("reason", "")
        unread = {"cause": "not_read", "said": said, "why": "Not looked at yet"}
        cause = {} if by else causes.get(name, unread)
        out.append({
            "name": name, "commit": r["commit"], "upgraded_by": by, "baseline": g["baseline"],
            "passing": g["still_passing"], "codemod_alone": r["codemod_grade"]["still_passing"],
            "pydantic": g["pydantic"], "model_calls": agent.get("model_calls"),
            "test_runs": agent.get("test_runs"), "seconds": agent.get("seconds"),
            "files_changed": g["files_changed"], "lines_added": g["lines_added"],
            "lines_removed": g["lines_removed"], **cause,
        })  # fmt: skip
    (folder / "results.json").write_text(json.dumps(out, indent=1) + "\n", "utf-8")

    def link(r: dict) -> str:
        return f"[{r['name']}](https://github.com/{r['name']}/tree/{r['commit']})"

    done = [r for r in out if r["upgraded_by"]]
    left = sorted(
        (r for r in out if not r["upgraded_by"]), key=lambda r: list(CAUSES).index(r["cause"])
    )
    by = Counter(r["upgraded_by"] for r in done)
    text = [
        "# Results",
        "",
        f"**{len(done)} of {len(out)} upgraded:** {by['agent']} by the agent, {by['codemod']} by "
        "the codemod alone. Every figure comes from a clean clone with the final patch applied, in "
        "a new environment, without a network.",
        "",
        "| Upgraded | By | Tests | After the codemod alone | Model calls | Lines |",
        "|:--|:--|--:|--:|--:|--:|",
    ]
    for r in sorted(done, key=lambda r: -r["baseline"]):
        text.append(
            f"| {link(r)} | {r['upgraded_by']} | {r['passing']}/{r['baseline']} "
            f"| {r['codemod_alone']}/{r['baseline']} | {r['model_calls'] or '-'} "
            f"| +{r['lines_added']} -{r['lines_removed']} |"
        )
    text += ["", "| Not upgraded | Tests | What stopped it | The agent said |", "|:--|--:|:--|:--|"]
    for r in left:
        said = f"`{r['said']}`" if r["said"] else "nothing"
        text.append(f"| {link(r)} | {r['passing']}/{r['baseline']} | {r['why']} | {said} |")
    text += ["", "| Cause | Repositories |", "|:--|--:|"]
    counts = Counter(r["cause"] for r in left)
    text += [f"| {label} | {counts[c]} |" for c, label in CAUSES.items() if counts[c]]
    (folder / "results.md").write_text("\n".join(text) + "\n", "utf-8")
    print(text[2], dict(counts))


if __name__ == "__main__":
    main()
