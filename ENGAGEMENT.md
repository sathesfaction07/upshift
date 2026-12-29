# Engagement readout: Upshift

The customer is a composite: a company with 40 services on a framework version that is no longer
supported, and no engineers to spare. The repositories and the numbers are real; the customer and
the rollout are not.

## What they asked for, and what they need

**The ask:** "Can an agent upgrade all of them?"

**The answer from 22 real repositories:** about half, with no one's help. The harder question is
what the other half costs. A hand-over is only useful if its reason is right, and the agent's was
right for 3 of the 8 it explained.

| Found | What it means |
|:--|:--|
| 90 of 141 candidates could not be installed or had no passing tests | The first job is finding out which services *can* be checked. Without tests there is no safe automation |
| 7 of 29 needed only the version limit raised | Do these first, with no agent |
| The codemod alone fixed 1 of 22 | It is a good start and not a solution |
| 5 of the 11 failures were not the agent's to fix: tests written for v1, or a dependency | Sort services by dependency before starting |

**Deliberately not built:** changing tests (it could then pass anything), opening pull requests by
itself, and the `pydantic.v1` fallback, which makes tests pass without upgrading.

## Proof

| Claim | Evidence |
|:--|:--|
| 11 of 22 upgraded | `reports/results.md`, graded from clean clones without a network |
| No success came from editing a test, pytest's settings or using the fallback | The grader checks all three, whatever the agent's tools allowed. Its checks had gaps; the 11 successes were checked again after they were closed |
| The reasons were checked | `reports/causes.yaml`, read from test output and patches |

## Rollout

| Phase | What happens | Move on when |
|:--|:--|:--|
| 1. Sort | Run the screen on all 40 services | Every service is marked: easy, gradeable, or needs tests first |
| 2. Easy | Raise the limits. People merge | These are in production for two weeks |
| 3. Agent | It opens a draft for each gradeable service; its owner reviews it as they would a colleague's | Owners accept most drafts with small changes |
| 4. Hand-overs | An engineer starts from the agent's branch and the test output, **not** from its stated reason | - |

**Next experiment:** make it run the tests after every few edits, and refuse "the tests need
changing" unless it names the line in the test that uses v1. Both answer failures seen here.

## Risks

- **Weak tests.** An upgrade that passes 3 tests is weak evidence. Review effort should follow the
  size of the test suite.
- **Running strangers' code.** Containers with no credentials and a memory limit. They have a network
  only while packages install, and cannot write to the `.git` folder that the host uses.

## Feedback for the product team

- **Agent skills worked as intended:** the know-how stayed out of the prompt until it was needed,
  and is usable outside ADK. Seeing which skills were loaded needed our own log.
- **Two limits share one error.** The per-minute and the daily limit both arrive as a 429; only an
  id inside the message tells them apart. We first took one for the other.
