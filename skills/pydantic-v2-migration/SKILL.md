---
name: pydantic-v2-migration
description: Rewrite Python code from the Pydantic v1 API to the Pydantic v2 API. Use when a test fails after upgrading to Pydantic 2, or when source code uses validators, class Config, .dict(), parse_obj, BaseSettings, __root__ or other v1 APIs.
license: MIT
---

# Migrating code from Pydantic v1 to v2

Work one failure at a time: read the failing test's error, find the v1 API behind it, change
the source, run the tests again.

## Rules

1. Change source code only. Test files are read-only: if a test itself needs a v1-only API,
   stop and report that a person must decide.
2. Use the real v2 API. Never import from `pydantic.v1`: that keeps v1 running inside v2 and is
   not an upgrade. The tools refuse it.
3. Keep behaviour. The tests encode what the code must do; change how, not what.
4. Make the smallest change that fixes the failure. Do not reformat or restructure code.
5. Deprecated v1 methods (`.dict()`, `.json()`, `parse_obj`) still work in v2 with a warning.
   Change them when you touch the code anyway, or when a test fails on the warning.

## The usual fixes, in order of how often they break tests

- **`Optional[X]` with no default is now required.** v1 gave it `None`. Write
  `x: Optional[X] = None`. Errors look like `Field required` for a field the test did not pass.
- **`class Config:`** becomes `model_config = ConfigDict(...)`, with renamed keys (see
  `references/api-map.md`). `orm_mode` is `from_attributes`.
- **`@validator`** becomes `@field_validator` plus `@classmethod`. `pre=True` is
  `mode="before"`. `values` is `info.data` (take `info: ValidationInfo` as the third
  argument). `always=True` becomes `Field(validate_default=True)` on the field.
- **`@root_validator`** becomes `@model_validator`. `pre=True`: `mode="before"`, a classmethod
  that takes and returns the raw data. Otherwise `mode="after"`, an instance method that takes
  `self` and returns `self`.
- **`BaseSettings`** moved to the `pydantic-settings` package:
  `from pydantic_settings import BaseSettings, SettingsConfigDict`. Add `pydantic-settings` to
  the dependencies. `Field(env="NAME")` becomes `Field(validation_alias="NAME")`.
- **`__root__`** models become `RootModel[T]`; the value is `.root`.
- **Stricter coercion.** v2 does not turn numbers into strings. If a test passes `123` to a
  `str` field and expects `"123"`, add a `mode="before"` validator that converts, or set
  `model_config = ConfigDict(coerce_numbers_to_str=True)`.
- **URLs** (`AnyUrl`, `HttpUrl`) are no longer `str`. Use `str(url)` where a string is needed.
  A bare host gains a trailing slash: `str(HttpUrl("https://a.com"))` is `"https://a.com/"`.
- **Error details changed.** `e.errors()` entries have new `type` and `msg` strings
  (`"missing"`, `"Field required"`). Code that inspects them must match the new values.

Read `references/api-map.md` for the full table of renames, and `references/pitfalls.md` when
a fix compiles but a test still fails.
