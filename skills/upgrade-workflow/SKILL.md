---
name: upgrade-workflow
description: The order of work for upgrading a repository and the conditions for stopping. Use at the start of every upgrade and whenever unsure what to do next.
license: MIT
---

# Upgrading one repository

The goal: every test that passed before the upgrade passes with Pydantic 2 installed, with no
test changed. That is the only definition of done; the grader checks it again from a clean
install.

## Steps

1. Run the tests. The result lists the tests that passed before the upgrade and fail now, with
   their errors. Look at the errors before reading code.
2. Group the failures by cause. One v1 API in a shared model often breaks dozens of tests;
   fix causes, not tests.
3. Search the source for the API behind the largest group, read the surrounding code, and
   change it (the pydantic-v2-migration skill has the mapping).
4. Run the tests again. Repeat from step 2 until nothing that passed before fails.
5. Call `finish` with status `done` when the tests say so, never before.

## When to stop and hand over to a person

Call `finish` with status `needs_human` and the matching reason when:

- `test_code`: a failing test itself uses an API that Pydantic 2 removed, or asserts v1-only
  behaviour (an old error message, v1 coercion). Tests are read-only for you.
- `dependency`: a dependency has no version that supports Pydantic 2.
- `behaviour`: making a test pass would change what the code does for its users, for example
  accepting input that v2 rightly rejects, and the tests do not say which is intended.
- `environment`: the failure is not about Pydantic (a test needs the network, a missing system
  library) and was hidden before.
- `stuck`: the same failures remain after three different attempts.

Explain in one or two sentences what a person must decide. A clear hand-over is a good result;
a change that hides a failure is not.
