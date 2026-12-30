"""Parse and validate the model catalog returned by agy."""

from __future__ import annotations

import re
from collections import Counter
from typing import cast

from kankan.adapters import ModelDefinition

LEVELS = ("family", "version", "variant", "effort")
EFFORTS = ("max", "xhigh", "high", "medium", "low", "none", "default")


def validate(raw: object, *, unique: bool = True) -> dict[str, ModelDefinition]:
    if not isinstance(raw, dict):
        raise ValueError("agy models must be an object")
    result: dict[str, ModelDefinition] = {}
    seen: set[tuple[str, str]] = set()
    for uid, value in raw.items():
        if not isinstance(uid, str) or not uid.strip() or not isinstance(value, dict):
            raise ValueError("invalid model")
        for field, pattern in (("family", r"[a-z]+"), ("version", r"[a-z0-9]*"),
                               ("variant", r"[a-z0-9]*"), ("name", r"[a-z][a-z0-9]*")):
            if not isinstance(value.get(field), str) or not re.fullmatch(pattern, value[field]):
                raise ValueError(f"{uid}: invalid {field}")
        efforts = value.get("efforts")
        if not isinstance(efforts, list) or len(efforts) != 1 or not isinstance(efforts[0], str) or not re.fullmatch(r"[a-z]+", efforts[0]):
            raise ValueError(f"{uid}: invalid effort")
        levels = value.get("levels")
        if not isinstance(levels, list) or len(levels) != 4 or not all(isinstance(item, str) for item in levels):
            raise ValueError(f"{uid}: invalid levels")
        key = value.get("version_key")
        if not isinstance(key, list) or any(type(item) is not int for item in key):
            raise ValueError(f"{uid}: invalid version key")
        if not isinstance(value.get("display"), str) or not value["display"].strip() or "\n" in value["display"]:
            raise ValueError(f"{uid}: invalid display")
        pair = (value["name"], efforts[0])
        if unique and pair in seen:
            raise ValueError(f"{uid}: duplicate type")
        seen.add(pair)
        result[uid] = cast(ModelDefinition, value.copy())
    return result


def parse_all(text: str) -> tuple[dict[str, ModelDefinition], list[tuple[str, str]],
                                  dict[str, ModelDefinition], dict[str, ModelDefinition]]:
    entries = []
    for line in text.splitlines():
        if not line.strip():
            continue
        parts = line.split("\t")
        if len(parts) != 2 or not all(part.strip() for part in parts):
            raise ValueError("malformed catalog row")
        entries.append((parts[0].strip(), parts[1].strip()))
    if not entries:
        raise ValueError("empty catalog")
    counts = Counter(uid for uid, _ in entries)
    built: dict[str, ModelDefinition] = {}
    unnamed: dict[str, ModelDefinition] = {}
    reasons: dict[str, str] = {}
    for uid, display in entries:
        if counts[uid] > 1:
            reasons[uid] = "duplicate model id"
            continue
        parts = re.split(r"[-.]", uid.lower())
        effort = parts.pop() if len(parts) > 1 and parts[-1] in EFFORTS[:-1] else "default"
        if len(parts) > 1 and parts[0] == "claude":
            parts.pop(0)
        family = parts[0]
        index = 1
        while index < len(parts) and parts[index].isdigit():
            index += 1
        version = "".join(parts[1:index])
        variant = "".join(parts[index:])
        try:
            version_key = [int(token) for token in parts[1:index]]
        except ValueError:
            version_key = []
        model: ModelDefinition = {"family": family, "version": version, "variant": variant,
                                  "display": display, "efforts": [effort], "name": family + version + variant,
                                  "levels": [family, version, variant, effort],
                                  "version_key": version_key}
        try:
            if not all(parts) or variant == "base" or version == "noversion":
                raise ValueError("reserved or empty token")
            validate({uid: model})
            built[uid] = model
        except ValueError as err:
            reasons[uid] = str(err)
            unnamed[uid] = {"family": "other", "version": "", "variant": "", "display": display,
                            "efforts": ["default"], "name": "unnamed", "levels": ["other", "", "", "default"],
                            "version_key": []}
    pairs = Counter((model["name"], model["efforts"][0]) for model in built.values())
    colliding = {uid: model for uid, model in built.items() if pairs[(model["name"], model["efforts"][0])] > 1}
    for uid in colliding:
        reasons[uid] = "another model has the same type"
        del built[uid]
    return built, [(uid, reasons[uid]) for uid in dict.fromkeys(uid for uid, _ in entries) if uid in reasons], colliding, unnamed
