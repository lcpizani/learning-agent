"""The response format checker: a structured output checked against its schema before a correction is spent.

A model can mean the right answer and still write it wrong. Those format slips are undone here, in code,
with no model call:

- a value wrapped in an extra pair of quotes: "\\"read_video\\"" for read_video, also with ' or `
- an allowed word in the wrong case or spacing: "Read Video", "READ-VIDEO", "readVideo"
- an object or list sent as a JSON string, as in "requests": "[{...}]"
- one object where a list of objects belongs
- an empty string where a list belongs
- a null where the field has a default
- a field name with stray spaces, quotes, case or camelCase: " Tool", "itemId"
- the whole answer wrapped in one extra key: {"arguments": {...}} or {"SourceRequests": {...}}
- a number where text belongs: "item_id": 123
- a date with a time on it: "2026-11-02T00:00:00Z" for a date

Everything else is a content mistake and goes back to the model, listed by describe(): an unknown tool or
operation, a number out of range, a missing field, or a field the schema does not have. Unknown fields are
never dropped: a change_set sent as "changes" would otherwise vanish without a word. Every fix is named, so
the trace shows exactly what the code changed.
"""

from __future__ import annotations

import json
import re
import types
from datetime import date, datetime
from typing import Annotated, Any, Literal, Union, get_args, get_origin

from pydantic import BaseModel, ValidationError

QUOTES = "\"'`"
DATE_WITH_TIME = re.compile(r"^(\d{4}-\d{2}-\d{2})[T ]\d")
TRAILING_COMMA = re.compile(r"\s*[}\]]")


def repair(schema: type[BaseModel], value: Any) -> tuple[Any, list[str]]:
    """The value with every format slip undone, and one note per fix. The value passed in is not changed."""
    fixes: list[str] = []
    value = _json_value(value, "", fixes)
    if isinstance(value, dict) and len(value) == 1:
        [(key, inner)] = value.items()
        inner = _json_value(inner, "", [])
        if (_field_name(key, schema.model_fields, value) is None and isinstance(inner, dict)
                and any(_field_name(k, schema.model_fields, inner) for k in inner)):
            fixes.append(f"unwrapped the answer from the extra key {_short(key)}")
            value = inner
    return _fix_model(schema, value, "", fixes), fixes


def describe(error: ValidationError, limit: int = 8) -> list[str]:
    """The problems in a few plain lines for the model: where, what is wrong, and what was sent.

    The same problem at many places (all nine requests) is one line, and there are no documentation links."""
    groups: dict[tuple[str, str], list[str]] = {}
    for e in error.errors(include_url=False):
        place = ".".join(map(str, e["loc"])) or "the answer"
        sent = "" if e["type"] == "missing" else f" (sent {_short(e.get('input'))})"
        groups.setdefault((e["msg"], sent), []).append(place)
    lines = []
    for (message, sent), places in groups.items():
        more = f" and {len(places) - 3} more" if len(places) > 3 else ""
        lines.append(f"{', '.join(places[:3])}{more}: {message}{sent}")
    if len(lines) > limit:
        lines = lines[:limit] + [f"and {len(lines) - limit} more problems"]
    return lines


def without_trailing_commas(text: str) -> str:
    """JSON text with the commas some models leave before a } or ] removed; commas inside strings stay."""
    out, in_string, escaped = [], False, False
    for i, ch in enumerate(text):
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
        elif ch == '"':
            in_string = True
        elif ch == "," and TRAILING_COMMA.match(text, i + 1):
            continue
        out.append(ch)
    return "".join(out)


# The walk: each value is fixed by the type its field declares.


def _fix(annotation: Any, value: Any, path: str, fixes: list[str]) -> Any:
    origin, args = get_origin(annotation), get_args(annotation)
    if origin is Annotated:
        discriminator = next((m.discriminator for m in args[1:] if isinstance(getattr(m, "discriminator", None), str)), None)
        if _is_union(args[0]):
            return _fix_union(get_args(args[0]), value, path, fixes, discriminator)
        return _fix(args[0], value, path, fixes)
    if _is_union(annotation):
        return _fix_union(args, value, path, fixes, None)
    if origin is Literal:
        return _fix_literal(args, value, path, fixes)
    if origin is list:
        return _fix_list(args[0] if args else Any, value, path, fixes)
    if origin is dict:
        return _fix_dict(args[1] if len(args) == 2 else Any, value, path, fixes)
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return _fix_model(annotation, value, path, fixes)
    if annotation is str:
        return _fix_text(value, path, fixes)
    if annotation in (bool, int, float, date, datetime):
        return _fix_scalar(annotation, value, path, fixes)
    if annotation is Any or annotation is object:
        return _fix_any(value, path, fixes)
    return value


def _fix_model(schema: type[BaseModel], value: Any, path: str, fixes: list[str]) -> Any:
    value = _json_value(value, path, fixes)
    if not isinstance(value, dict):
        return value
    fields = schema.model_fields
    out: dict[str, Any] = {}
    for key, item in value.items():
        name = _field_name(key, fields, value)
        if name is None or name in out:
            out[key] = item  # not a field: kept, so the validator names it
            continue
        if name != key:
            fixes.append(f"{_join(path, name)}: field name {_short(key)} read as {_short(name)}")
        out[name] = item
    for name, field in fields.items():
        if name not in out:
            continue
        place = _join(path, name)
        if out[name] is None and not field.is_required() and not _allows_none(field.annotation):
            del out[name]
            fixes.append(f"{place}: null left out, so the default applies")
            continue
        out[name] = _fix(field.annotation, out[name], place, fixes)
    return out


def _fix_union(members: tuple[Any, ...], value: Any, path: str, fixes: list[str], discriminator: str | None) -> Any:
    if value is None:
        return None
    options = [m for m in members if m is not type(None)]
    if len(options) == 1:
        return _fix(options[0], value, path, fixes)
    models = [m for m in options if _is_model(m)]
    if discriminator and models and len(models) == len(options) and all(discriminator in m.model_fields for m in models):
        value = _json_value(value, path, fixes)
        if isinstance(value, dict):
            key = next((k for k in value if _key(k) == discriminator), None)
            by_tag = {get_args(m.model_fields[discriminator].annotation)[0]: m for m in models}
            tag = _match(list(by_tag), value[key]) if key is not None else None
            if tag is not None:
                return _fix_model(by_tag[tag], value, path, fixes)
    return value  # no member is clear: the validator says what fits


def _fix_literal(allowed: tuple[Any, ...], value: Any, path: str, fixes: list[str]) -> Any:
    match = _match(list(allowed), value)
    if match is None or (match == value and type(match) is type(value)):
        return value
    fixes.append(f"{path}: {_short(value)} read as {_short(match)}")
    return match


def _fix_list(item: Any, value: Any, path: str, fixes: list[str]) -> Any:
    value = _json_value(value, path, fixes)
    if isinstance(value, str) and not value.strip():
        fixes.append(f"{path}: empty text read as an empty list")
        return []
    if isinstance(value, dict) and _takes_objects(item):
        fixes.append(f"{path}: one object read as a list of one")
        value = [value]
    if not isinstance(value, list):
        return value
    return [_fix(item, v, f"{path}.{i}", fixes) for i, v in enumerate(value)]


def _fix_dict(item: Any, value: Any, path: str, fixes: list[str]) -> Any:
    value = _json_value(value, path, fixes)
    if not isinstance(value, dict):
        return value
    out = {}
    for key, v in value.items():
        name = _unquoted(key) if isinstance(key, str) else key
        if name != key:
            fixes.append(f"{path}: key {_short(key)} read as {_short(name)}")
        out[name] = _fix(item, v, _join(path, str(name)), fixes)
    return out


def _fix_text(value: Any, path: str, fixes: list[str]) -> Any:
    if isinstance(value, str):
        text = _unquoted(value)
        if text != value:
            fixes.append(f"{path}: extra quotes removed from {_short(value)}")
        return text
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        fixes.append(f"{path}: the number {value} read as text")
        return str(value)
    return value


def _fix_scalar(kind: type, value: Any, path: str, fixes: list[str]) -> Any:
    if not isinstance(value, str):
        return value
    text = _unquoted(value)
    if kind is date and (found := DATE_WITH_TIME.match(text.strip())):
        text = found.group(1)
    if text != value:
        fixes.append(f"{path}: {_short(value)} read as {_short(text)}")
    return text


def _fix_any(value: Any, path: str, fixes: list[str]) -> Any:
    # A tool's free-form arguments: only the extra quotes, at any depth. JSON in a string may be meant as text.
    if isinstance(value, str):
        return _fix_text(value, path, fixes)
    if isinstance(value, list):
        return [_fix_any(v, f"{path}.{i}", fixes) for i, v in enumerate(value)]
    if isinstance(value, dict):
        return _fix_dict(Any, value, path, fixes)
    return value


# Small helpers


def _unquoted(text: str) -> str:
    """The text without the extra pairs of quotes around all of it; quotes inside the text stay."""
    while True:
        t = text.strip()
        if len(t) >= 4 and t.startswith('\\"') and t.endswith('\\"'):
            inner = t[2:-2]
        elif len(t) >= 2 and t[0] == t[-1] and t[0] in QUOTES and (
                t[0] not in t[1:-1] or _wrapped_in(t[1:-1].strip(), t[0])):
            inner = t[1:-1]  # '"a" and "b"' stays: its quotes belong to the text
        else:
            return text
        text = inner


def _wrapped_in(text: str, quote: str) -> bool:
    """Another whole layer of the same quotes: '""x""' peels twice."""
    if len(text) < 2 or text[0] != quote or text[-1] != quote:
        return False
    inner = text[1:-1]
    return quote not in inner or _wrapped_in(inner.strip(), quote)


def _json_value(value: Any, path: str, fixes: list[str]) -> Any:
    """An object or list sent as a JSON string, parsed; anything else as it was."""
    if not isinstance(value, str):
        return value
    text = _unquoted(value).strip()
    if text[:1] not in ("{", "["):
        return value
    try:
        parsed = json.loads(text)
    except ValueError:
        return value
    if not isinstance(parsed, (dict, list)):
        return value
    fixes.append(f"{path or 'the answer'}: JSON sent as text, read as JSON")
    return parsed


def _key(text: str) -> str:
    """A name in snake_case: "readVideo", "Read Video" and "READ-VIDEO" are all read_video."""
    text = _unquoted(text).strip()
    text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", text)
    return re.sub(r"[\s\-_]+", "_", text).strip("_").lower()


def _field_name(key: Any, fields: dict[str, Any], value: dict[str, Any]) -> str | None:
    """The field a key means, when exactly one does; a key the answer also sends as itself is not taken over."""
    if not isinstance(key, str):
        return None
    if key in fields:
        return key
    name = _key(key)
    return name if name in fields and name not in value else None


def _match(allowed: list[Any], value: Any) -> Any:
    """The allowed value that value means: itself, without extra quotes, or the one with the same snake_case."""
    if any(value == a and type(value) is type(a) for a in allowed):
        return value
    if not isinstance(value, str):
        return None
    text = _unquoted(value).strip()
    if text in allowed:
        return text
    found = [a for a in allowed if isinstance(a, str) and _key(a) == _key(text)]
    return found[0] if len(found) == 1 else None


def _is_union(annotation: Any) -> bool:
    return get_origin(annotation) in (Union, types.UnionType)


def _is_model(annotation: Any) -> bool:
    return isinstance(annotation, type) and issubclass(annotation, BaseModel)


def _takes_objects(annotation: Any) -> bool:
    if get_origin(annotation) is Annotated:
        annotation = get_args(annotation)[0]
    if _is_union(annotation):
        return all(_is_model(m) for m in get_args(annotation) if m is not type(None))
    return _is_model(annotation)


def _allows_none(annotation: Any) -> bool:
    if get_origin(annotation) is Annotated:
        annotation = get_args(annotation)[0]
    if annotation in (None, type(None), Any, object):
        return True
    return _is_union(annotation) and type(None) in get_args(annotation)


def _join(path: str, name: str) -> str:
    return f"{path}.{name}" if path else name


def _short(value: Any) -> str:
    text = json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= 60 else text[:57] + "..."
