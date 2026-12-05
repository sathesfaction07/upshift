# When the rename is done and a test still fails

- **The test runs with warnings as errors** (`filterwarnings = error` in the pytest config).
  Every deprecated v1 call then fails, even though it still works: replace it with the v2 name.
- **Field order in `model_dump()` and in error lists** can differ when fields are inherited or
  aliased. Do not reorder fields to match; check what the test actually compares.
- **`model_dump()` of a subclass instance held in a field typed as the parent** dumps only the
  parent's fields in v2 (v1 dumped all). Use `SerializeAsAny[Parent]` as the annotation, or
  `model_dump(serialize_as_any=True)`.
- **Mutable defaults** are copied in both versions, but `Field(default_factory=...)` is still
  the clear form.
- **`Union[int, str]`** keeps the input type in v2 ("smart" mode). v1 tried members left to
  right. A test that expects `"1"` to become `1` may now get `"1"`.
- **`float` to `int`**: v2 accepts `1.0` but rejects `1.5` for an `int` field. v1 truncated.
- **`datetime` parsing** is stricter: v2 rejects some formats v1 accepted, such as integers
  as strings with spaces.
- **`Config.json_encoders`** is applied by `model_dump_json()` but not by `model_dump()`.
- **Private attributes** (`_name`) must be declared with `PrivateAttr()` or a default; assigning
  an undeclared underscore attribute raises in v2.
- **`__init__` overrides** that read `**data` still work, but validators run inside
  `super().__init__`, after any code before it.
- **A dependency without v2 support** (an old FastAPI, SQLModel or a plugin pinned to
  `pydantic<2`): upgrade that dependency (see the dependency-upgrade skill). If no version
  supports v2, stop and report that a person must decide.
