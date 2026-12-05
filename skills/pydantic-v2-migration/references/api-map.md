# Pydantic v1 to v2: renames

## Model methods and attributes

| v1 | v2 |
|:--|:--|
| `m.dict(...)` | `m.model_dump(...)` |
| `m.json(...)` | `m.model_dump_json(...)` |
| `M.parse_obj(d)` | `M.model_validate(d)` |
| `M.parse_raw(s)` | `M.model_validate_json(s)` |
| `M.parse_file(p)` | `M.model_validate_json(Path(p).read_text())` |
| `M.from_orm(o)` | `M.model_validate(o)` with `from_attributes=True` in config |
| `M.construct(...)` | `M.model_construct(...)` |
| `m.copy(update=...)` | `m.model_copy(update=...)` |
| `M.schema()` | `M.model_json_schema()` |
| `M.schema_json()` | `json.dumps(M.model_json_schema())` |
| `M.validate(v)` | `M.model_validate(v)` |
| `M.update_forward_refs()` | `M.model_rebuild()` |
| `M.__fields__` | `M.model_fields` (values are `FieldInfo`; `.annotation`, `.is_required()`, `.default`) |
| `m.__fields_set__` | `m.model_fields_set` |
| `field.outer_type_`, `field.type_` | `M.model_fields[name].annotation` |
| `field.required` | `M.model_fields[name].is_required()` |
| `parse_obj_as(T, v)` | `TypeAdapter(T).validate_python(v)` |
| `@validate_arguments` | `@validate_call` |
| `GenericModel` | `class M(BaseModel, Generic[T])` |
| `class M(BaseModel): __root__: T` | `class M(RootModel[T])`, value at `.root` |
| `from pydantic import BaseSettings` | `from pydantic_settings import BaseSettings` |
| `from pydantic.error_wrappers import ErrorWrapper` | removed; raise `ValueError` in a validator |
| `from pydantic.fields import ModelField` | removed; use `FieldInfo` from `pydantic.fields` |
| `from pydantic.typing import ...` | removed; import from `typing` |

## Config keys (`class Config:` to `model_config = ConfigDict(...)`)

| v1 | v2 |
|:--|:--|
| `orm_mode = True` | `from_attributes=True` |
| `allow_population_by_field_name = True` | `populate_by_name=True` |
| `allow_mutation = False` | `frozen=True` |
| `validate_all = True` | `validate_default=True` |
| `anystr_strip_whitespace` | `str_strip_whitespace` |
| `anystr_lower` | `str_to_lower` |
| `min_anystr_length` / `max_anystr_length` | `str_min_length` / `str_max_length` |
| `schema_extra` | `json_schema_extra` |
| `keep_untouched` | `ignored_types` |
| `extra = Extra.forbid` | `extra="forbid"` |
| `use_enum_values`, `arbitrary_types_allowed`, `validate_assignment` | unchanged |
| `underscore_attrs_are_private` | removed: underscore attributes are always private |
| `fields = {...}` | removed: use `Field(alias=...)` on each field |
| `json_encoders` | still works but deprecated; prefer `@field_serializer` |
| `copy_on_model_validation` | `revalidate_instances` |
| `smart_union` | removed: v2 unions are smart by default |
| BaseSettings `env_prefix`, `env_file` | `model_config = SettingsConfigDict(env_prefix=..., env_file=...)` |

## Field arguments

| v1 | v2 |
|:--|:--|
| `Field(..., const=True)` | annotate as `Literal[value]` |
| `Field(regex=...)` | `Field(pattern=...)` |
| `Field(min_items=, max_items=)` | `Field(min_length=, max_length=)` |
| `Field(allow_mutation=False)` | `Field(frozen=True)` |
| `Field(env="X")` (settings) | `Field(validation_alias="X")` |
| `Field(example=...)` or other extra keywords | `Field(json_schema_extra={"example": ...})` |
| `constr(regex=...)` | `constr(pattern=...)` |
| `conlist(T, min_items=, max_items=)` | `conlist(T, min_length=, max_length=)` |

## Validators

```python
# v1
@validator("name", pre=True)
def clean(cls, v, values):
    return v.strip()


# v2
@field_validator("name", mode="before")
@classmethod
def clean(cls, v, info: ValidationInfo):  # info.data holds fields validated so far
    return v.strip()
```

```python
# v1
@root_validator
def check(cls, values):
    if values.get("a") and values.get("b"):
        raise ValueError("a and b")
    return values


# v2
@model_validator(mode="after")
def check(self):
    if self.a and self.b:
        raise ValueError("a and b")
    return self
```

`@validator(..., each_item=True)` has no direct equivalent: validate the list in a
`field_validator`, or put the check on the item type with `Annotated[T, AfterValidator(f)]`.
