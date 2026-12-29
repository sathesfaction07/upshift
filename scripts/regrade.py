"""Grade every final patch again with the current grader. Uses no model calls.

All of them, successes included: re-checking only the failures could only raise the score.
The earlier grade is kept beside the new one. Writes runs/regraded.jsonl (resumable).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from upshift.grade import grade, read_patch  # noqa: E402

RUNS = ROOT / "runs"
OUT = RUNS / "regraded.jsonl"


def main() -> int:
    def rows(p: Path) -> list[dict]:
        return [json.loads(x) for x in p.read_text("utf-8").splitlines() if x] if p.exists() else []

    done = {r["name"] for r in rows(OUT)}
    for r in rows(RUNS / "upgrades.jsonl"):
        if r["name"] in done:
            continue
        slug = r["name"].replace("/", "__")
        by = "agent" if "agent_grade" in r else "codemod"
        base = json.loads((ROOT / "corpus" / "baselines" / f"{slug}.json").read_text("utf-8"))
        patch = read_patch(RUNS / "patches" / f"{slug}.{by}.patch")
        # Patches written before write_patch existed have CRLF endings added by Windows, on
        # every line. In a later patch they belong to the repository's own files.
        if patch.split("\n", 1)[0].endswith("\r"):
            patch = patch.replace("\r\n", "\n")
        g = grade(
            r["name"], r["commit"], patch, set(base["passed"]), ROOT / "work" / "regrade", "regrade"
        )
        rec = {"name": r["name"], "by": by, "before": r[f"{by}_grade"], "grade": g.as_dict()}
        with OUT.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec) + "\n")
        print(
            f"{r['name']:<48} {by:<8} before={rec['before']['success']!s:<6} now={g.success!s:<6} "
            f"{g.still_passing}/{g.baseline} devfailed={g.dev_failed} {g.note[:80]!r}",
            flush=True,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
