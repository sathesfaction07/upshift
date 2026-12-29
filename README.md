# Upshift

## In plain words

Programs are built on parts made by other people. When a part is replaced by a new version, every program
using it has to be changed. A company with 40 such programs may have nobody free to do it.

- **Why it matters:** old parts stop getting security fixes, and the longer the update waits, the harder
  it gets.
- **Why the usual fix isn't enough:** the standard tool for this update fixed 1 of 22 real programs.
- **What this does:** an AI makes the change, with a strict referee. An update only counts if everything
  that worked before still works, and the AI can't alter the tests.
- **Result:** 11 of 22 programs updated with no one's help. When the AI gave up, its explanation was
  often wrong, so a person still needs to look.
- **Why a forward deployed engineer:** this is closer to ordinary engineering than my other engagements.
  The FDE part is working out which of one company's programs are safe to hand to an AI, and which
  aren't.

## See it work

Three real public programs, updated by the standard tool alone and then by Upshift. An update counts only if every test that passed before still passes.

<picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="docs/demo/demo-dark-narrow.svg">
  <source media="(max-width: 600px)" srcset="docs/demo/demo-light-narrow.svg">
  <source media="(prefers-color-scheme: dark)" srcset="docs/demo/demo-dark-wide.svg">
  <img src="docs/demo/demo-light-wide.svg" width="860" alt="Upshift demo: updating real programs to a new version of a part they depend on. The same scenes are written out below.">
</picture>

<details>
<summary>Read the demo as text</summary>

**1. A program with 280 tests.** A real program, hashicorp-forge/grove: Update it, and break nothing

- *The standard tool alone:* Rewrites what it recognises. 0 of 280 tests still pass. **✗ Not one test passes any more.**
- *With Upshift:* Reads the failures, edits, tests again. Took about 5 minutes. 280 of 280 tests still pass. **✓ Updated, with no one’s help.**

**2. Half done isn’t done.** A real program, vangorra/python_withings_api: Update it, and break nothing

- *The standard tool alone:* 15 of 32 tests still pass. **✗ Someone has to finish it by hand.**
- *With Upshift:* Rewrites two special parts the tool can’t. 32 of 32 tests still pass. **✓ Updated in 74 seconds.**

**3. One it couldn’t do.** A real program, ourzora/offchain: Update it, and break nothing

- *The standard tool alone:* 72 of 79 tests still pass. **✗ Not finished.**
- *With Upshift:* Gives up and blames the tests. 73 of 79 tests still pass, so it doesn’t count. **✗ Handed to a person. The fault was its own.**

22 real programs: 1 updated (The standard tool alone), 11 updated (With Upshift). It isn’t allowed to change the tests. When it gave up, its reason was often wrong, so a person still needs to look.

These are real results on public programs, from `reports/results.json`. [All 22 are listed here](reports/results.md).

</details>

## For engineers

An agent that upgrades real Python repositories from Pydantic v1 to v2. An upgrade counts only
if every test that passed before still passes afterwards, in a clean copy, with no test changed.

**Result: 11 of 22 repositories upgraded.** The agent did 10, and the Pydantic team's own
rewriting tool (bump-pydantic, the "codemod") did 1 without help. With 22 repositories the
true rate could plausibly be anywhere from about 30% to 70%.

[All results](reports/results.md) · [Engagement readout](ENGAGEMENT.md)

## How the 22 were chosen

| | Repositories |
|:--|--:|
| Public repositories using Pydantic v1, found by search | 141 |
| Nothing to migrate, or nothing testable, on a first scan | -22 |
| Could not be installed with v1 on Python 3.11 | -45 |
| No usable passing tests with v1 | -45 |
| **Can be graded** | **29** |
| Already pass once the version limit is raised | -7 |
| **Really break, and were given to the codemod and the agent** | **22** |

So 11 of 22 is the rate on repositories that have working tests and actually break. Counting the
7 easy ones would give 18 of 29, which flatters the agent.

## What it is good and bad at

- **It beat the codemod clearly.** Alone, the codemod left 1 of the 22 passing.
- **Its reasons cannot be trusted.** It handed 8 of the 11 failures back with "the tests need
  changing". That was true of 3. In two it had made a mistake itself: in `offchain`, restoring one
  line it had loosened takes the result from 73 of 79 to 78.
- **It reads too long and tests too little.** The three that ran out of model calls had each run
  the tests once.

## How it works

1. `scripts/screen.py` installs each repository with Pydantic v1 and records which tests pass.
2. The version limit is raised and the codemod runs.
3. The agent (Google ADK, `gemini-3.5-flash-lite`) gets 40 model calls. What it knows is in
   [`skills/`](skills), in the open SKILL.md format; it loads a skill when it needs one.
4. Its tools enforce the rules in code: tests and the settings pytest reads are read-only,
   `pydantic.v1` and limits below version 2 are refused, and it cannot say "done" while a test
   fails or after a change it has not tested.
5. `scripts/regrade.py` applies the final patch to a fresh clone in a new container without a
   network, and compares test by test.

Strangers' code runs only in containers. It has network access only while its packages install.
It cannot write to the repository's `.git` folder, because git on the host obeys what is in there.

## What went wrong on the way

The grader had more bugs than the agent, and nearly all of them made the agent look worse:

- Windows line endings broke a patch that was right.
- Version limits on development tools were ignored, so a right answer failed.
- My fix for that then installed test tools from 2019 that do not run on Python 3.11.
- A slow install, and later Docker running out of memory, were recorded as failing tests.

After the fixes every final patch was graded again in the same way. **This gave some
repositories more than one attempt:** 9 that had failed were run again after the first fixes, and
6 of them a third time. Of those 9, one was upgraded in the end (`fastapi-ml-template`); its first
attempt tried a version that works, my installer ignored it, and the agent moved on to one that
does not. The other 9 of the agent's 10
come from its first attempt.

### Found later, by reading the code

The referee had gaps, although all its tests passed. Each now has a test that failed before its
fix (`tests/test_found_by_reading.py`). **I checked the 11 successes against the stricter rules:
none had used a gap,** so the result stands.

- A changed test file with a space in its name was not noticed.
- The old version could be brought back with `from pydantic import BaseModel, v1`, or by raising the
  limit in some ways of writing it, such as `~=1.10`.
- The agent could have switched off warnings in the settings pytest reads, or added its own
  `pydantic` folder.
- It could say "done" after a failed install, or after changing a file without testing again.
- A repository's install script could leave a command that git then ran on my computer, outside the
  container. Nothing suggests that one did.
- Editing a file with Windows line endings changed every line of it.
- An attempt that broke off because the AI service was down would have counted as a failure. None
  had.

Not run since: the upgrades themselves. The new agent tools have only been tested without Docker
and without an AI.

## Limits

- One model, one migration, and one counted attempt each. Another run would differ a little.
- Passing tests do not prove that an upgrade is right. A weak test suite lets mistakes through:
  one of the successes has only 3 tests.
- No upgrade has been offered to the projects themselves.

## Run it

Needs Docker, and `GOOGLE_API_KEY` for the agent. The free tier is enough, over several days.

```bash
pip install -e ".[dev,agent]" && pytest
docker build -t upshift-runner:1 runner
python scripts/upgrade.py --only jasujm/hrefs --no-agent   # the codemod alone
python scripts/upgrade.py                                  # resumes where it stopped
python scripts/regrade.py && python scripts/report.py --out my-results
```

The first upgrade command writes to `runs/codemod.jsonl`; the last line needs the full run.
