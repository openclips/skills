"""The check of a shape: the arguments of a call, or a stored file, against its schema.

It reads the few schema words that the tool table and the stored files use, and it answers with
every fault at once, each as a field, a rule, the value it got and a fix.
"""
from __future__ import annotations

import math
import re

from core.answer import fault

TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "array": list, "object": dict}


def faults(value, schema: dict, field: str = "", what: str = "it") -> list[dict]:
    """Every place where `value` does not fit `schema`. `what` names the whole in a rule's words."""
    kind = schema.get("type")
    wrong_type = kind and (not isinstance(value, TYPES[kind]) or (isinstance(value, bool) and kind != "boolean"))
    if wrong_type:
        return [fault("shape", field, f"`{field}` is {_a(kind)}", value, f"Give `{field}` as {_a(kind)}.")]
    out: list[dict] = []
    if "enum" in schema and value not in schema["enum"]:
        allowed = list(schema["enum"])
        out.append(fault("shape", field, f"`{field}` is one of the allowed values", value,
                         f"Set `{field}` to one of: {', '.join(map(str, allowed))}.", allowed=allowed))
    if isinstance(value, str):
        if len(value.strip()) < schema.get("minLength", 0):
            out.append(fault("shape", field, f"`{field}` is not empty", value, f"Give `{field}` some text."))
        if "pattern" in schema and not re.fullmatch(schema["pattern"], value):
            form = schema.get("form")   # the pattern in plain words, where a schema gives them
            out.append(fault("shape", field, f"`{field}` is {form}" if form else f"`{field}` matches {schema['pattern']}", value,
                             f"Give `{field}` as {form}." if form else f"Give `{field}` in the form {schema['pattern']}."))
    if isinstance(value, float) and not math.isfinite(value):   # no limit holds it: every comparison with it is false
        return [fault("shape", field, f"`{field}` is a finite number", str(value),
                      f"Give `{field}` a finite number, or leave it out where it may be left out.")]
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        low, high = schema.get("minimum"), schema.get("maximum")
        if (low is not None and value < low) or (high is not None and value > high):
            span = f"from {low} to {high}" if None not in (low, high) else f"at least {low}" if high is None else f"at most {high}"
            out.append(fault("shape", field, f"`{field}` is {span}", value, f"Give `{field}` a number {span}."))
    if isinstance(value, list):
        if len(value) < schema.get("minItems", 0):
            out.append(fault("shape", field, f"`{field}` holds at least {schema['minItems']}", value,
                             f"Give `{field}` at least {schema['minItems']} value(s)."))
        for i, item in enumerate(value):
            out += faults(item, schema.get("items", {}), f"{field}[{i}]", what)
    if isinstance(value, dict) and "properties" in schema:
        out += _object(value, schema, field, what)
    elif isinstance(value, dict) and isinstance(schema.get("additionalProperties"), dict):   # a map: each value has one schema
        dot = f"{field}." if field else ""
        for name, sub in value.items():
            out += faults(sub, schema["additionalProperties"], dot + name, what)
    return out


def _object(value: dict, schema: dict, field: str, what: str) -> list[dict]:
    out: list[dict] = []
    known = list(schema["properties"])
    dot = f"{field}." if field else ""
    if schema.get("additionalProperties") is False:
        for name in value:
            if name not in known:
                out.append(fault("shape", dot + name, f"{what} takes only the names that are allowed", name,
                                 f"Remove `{name}`. The allowed names are: {', '.join(known)}.", allowed=known))
    for name in schema.get("required", ()):
        if name not in value:
            says = schema["properties"][name].get("description", "")
            out.append(fault("shape", dot + name, f"{what} needs `{name}`", None,
                             f"Add `{name}`{': ' + says if says else '.'}"))
    for name, sub in schema["properties"].items():
        if name in value:
            out += faults(value[name], sub, dot + name, what)
    return out


def _a(kind: str) -> str:
    return {"string": "a text", "integer": "a whole number", "number": "a number", "boolean": "true or false",
            "array": "a list", "object": "an object"}[kind]
