"""Devin's model catalog as kankan model definitions (devin-harness technical §4): ``devin models list --format json``
lists families of models whose UIDs carry the effort and the speed (``claude-opus-5-5-high-fast``) and fusion models that
pair a lead with a sidekick (``fusion-<lead>-sidekick-<sidekick>``). ``parse`` names every model, ``validate`` checks
the definitions it returns (also when they come back from the cache). Pure: no process, no file."""

from __future__ import annotations

import re
from collections import Counter
from typing import NamedTuple

from kankan.adapters import ModelDefinition

# The levels of a Devin setting tree, in order (devin-harness F§8, T§6); ``ModelDefinition["levels"]`` holds one raw
# value per level: ``free`` or ``paid``, ``single`` or ``fusion``, then the family, version, variant, speed (empty:
# standard), effort and sidekick (``+<name><effort>`` for a fusion model, empty for a single one).
LEVELS = ("cost", "kind", "family", "version", "variant", "speed", "effort", "sidekick")
SPEEDS = ("fast", "lightning", "priority")
EFFORTS = ("max", "xhigh", "high", "medium", "low", "minimal", "none", "ultra")
DEFAULT_EFFORT = "default"  # the effort of a model whose UID names none
FUSION = "fusion"
UNNAMED = "unnamed"  # the model name of a placeholder definition
LISTED_TWICE = "listed more than once"
SIDEKICK = "-sidekick-"

_TOKEN = re.compile(r"[a-z0-9]+")
_FAMILY = re.compile(r"[a-z]+")
_PLAIN = re.compile(r"[a-z0-9]*")
_NAME = re.compile(r"[a-z][a-z0-9]*")
_EFFORT = re.compile(r"[a-z]+")
_NUMBER = re.compile(r"\d+")
_LINE = re.compile(r"[^\r\n\x00]+")


class _Single(NamedTuple):
    """A model of one family read from its UID: the parts of its name and its effort."""
    family: str
    version: str
    key: list[int]
    variant: str
    speed: str
    effort: str

    @property
    def name(self) -> str:
        return self.family + self.version + self.variant + self.speed


def tokens(text: str) -> list[str]:
    """The tokens of a slug or UID: split on ``-`` and ``.``, a leading ``claude`` dropped."""
    parts = [part for part in re.split(r"[-.]", text) if part]
    return parts[1:] if parts and parts[0] == "claude" else parts


def _single(family_tokens: list[str], uid_tokens: list[str]) -> _Single | str:
    """A single model of the family whose slug has ``family_tokens``, from the tokens of its UID; the reason it cannot
    be named otherwise (devin-harness T§4 step 2)."""
    if not family_tokens:
        return "the family has no name"
    rest = list(uid_tokens)
    for token in family_tokens:
        if token not in rest:
            return f"the model does not contain the family token {token!r}"
        rest.remove(token)
    if not all(_TOKEN.fullmatch(token) for token in family_tokens + rest):
        return "a token of the model is not lowercase letters and digits"
    end = 1
    while end < len(family_tokens) and any(char.isdigit() for char in family_tokens[end]):
        end += 1
    version_tokens = family_tokens[1:end]
    key = [int(number) for token in version_tokens for number in _NUMBER.findall(token)[:1]]
    variant = family_tokens[end:]
    speeds = [token for token in rest if token in SPEEDS]
    efforts = [token for token in rest if token in EFFORTS]
    if len(speeds) > 1 or len(efforts) > 1:
        return "the model names two speeds or two efforts"
    variant += [token for token in rest if token not in speeds and token not in efforts]
    return _Single(family_tokens[0], "".join(version_tokens), key, "".join(variant),
                   speeds[0] if speeds else "", efforts[0] if efforts else DEFAULT_EFFORT)


def _lead_family(lead: list[str], families: list[list[str]]) -> list[str] | None:
    """The longest family slug (by tokens) whose tokens are all in the lead's, the first in first place; the first of
    equal ones (devin-harness T§4 step 3)."""
    best: list[str] | None = None
    for family in families:
        if family and lead and family[0] == lead[0] and not Counter(family) - Counter(lead) \
                and (best is None or len(family) > len(best)):
            best = family
    return best


def _definition(label: str, cost: str, kind: str, lead: _Single, name: str, effort: str, sidekick: str) -> ModelDefinition:
    return {
        "family": lead.family, "version": lead.version, "variant": lead.variant, "display": label, "efforts": [effort],
        "name": name, "version_key": list(lead.key), "cost": cost, "kind": kind,
        "levels": [cost, kind, lead.family, lead.version, lead.variant, lead.speed, effort, sidekick],
    }


def _entries(data: object) -> list[tuple[str, str, str, str, dict[str, str]]]:
    """``(UID, family slug, label, cost, details)`` of each listed model, in the catalog's order, ``details`` holding
    Devin's own ``cost_tier`` and ``cost_summary`` when they are one line of text. Raises ValueError for an
    answer that is not ``{"families": [{"slug", "variants": [{"model_uid"}]}]}``."""
    if not isinstance(data, dict) or not isinstance(data.get("families"), list):
        raise ValueError("missing families array")
    entries: list[tuple[str, str, str, str, dict[str, str]]] = []
    for family in data["families"]:
        if not isinstance(family, dict) or not isinstance(family.get("slug"), str) or not family["slug"].strip() \
                or not isinstance(family.get("variants"), list):
            raise ValueError("malformed family")
        for variant in family["variants"]:
            uid = variant.get("model_uid") if isinstance(variant, dict) else None
            if not isinstance(uid, str) or not uid.strip() or not _LINE.fullmatch(uid):
                raise ValueError("invalid model_uid")
            label = variant.get("label")
            shown = label.strip() if isinstance(label, str) and _LINE.fullmatch(label.strip()) else uid
            details = {key: value for key in ("cost_tier", "cost_summary")
                       if isinstance((value := variant.get(key)), str) and _LINE.fullmatch(value)}
            entries.append((uid, family["slug"], shown, "free" if variant.get("cost_tier") == "Free" else "paid", details))
    return entries


def parse(data: object) -> tuple[dict[str, ModelDefinition], list[tuple[str, str]]]:
    """The models of Devin's catalog by model UID in the catalog's order, and the ``(UID, reason)`` of those left out
    (not nameable, a reserved name, a name another model has, failing ``validate``), in the catalog's order.
    Raises ValueError for a malformed answer (devin-harness T§4 "Parsing the catalog")."""
    models, skipped, _, _ = parse_all(data)
    return models, skipped


def parse_all(data: object) -> tuple[dict[str, ModelDefinition], list[tuple[str, str]], dict[str, ModelDefinition],
                                     dict[str, ModelDefinition]]:
    """``parse``, plus the definitions of the models left out only because another model derives the same type
    (``colliding``) and the placeholder definitions of the other models left out except those listed more than once
    (``unnamed``, see ``_placeholder``), each by UID in the catalog's order: a Devin list entry can still name them
    (devin-harness T§4 step 5, T§5)."""
    entries = _entries(data)
    count = Counter(uid for uid, _, _, _, _ in entries)
    reasons: dict[str, str] = {uid: LISTED_TWICE for uid, n in count.items() if n > 1}
    singles = [entry for entry in entries if entry[1] != FUSION and entry[0] not in reasons]
    families = [tokens(slug) for slug in dict.fromkeys(slug for _, slug, _, _, _ in entries if slug != FUSION)]
    read: dict[str, _Single] = {}
    for uid, slug, _, _, _ in singles:
        found = _single(tokens(slug), tokens(uid))
        if isinstance(found, str):
            reasons[uid] = found
        else:
            read[uid] = found
    built: dict[str, ModelDefinition] = {}
    for uid, slug, label, cost, details in entries:
        if uid in reasons:
            continue
        if slug != FUSION:
            if uid in read:
                single = read[uid]
                built[uid] = _definition(label, cost, "single", single, single.name, single.effort, "")
            continue
        lead_text, separator, sidekick_uid = uid[len(FUSION) + 1:].partition(SIDEKICK)
        sidekick = read.get(sidekick_uid)
        lead_tokens = tokens(lead_text)
        family = _lead_family(lead_tokens, families)
        if not uid.startswith(FUSION + "-") or not separator:
            reasons[uid] = "not of the form fusion-<lead>-sidekick-<sidekick>"
        elif sidekick is None:
            reasons[uid] = f"the sidekick {sidekick_uid} is not a listed single model that can be named"
        elif family is None:
            reasons[uid] = "the lead belongs to no listed family"
        else:
            lead = _single(family, lead_tokens)
            if isinstance(lead, str):
                reasons[uid] = lead
            else:
                tail = "" if sidekick.effort == DEFAULT_EFFORT else sidekick.effort
                built[uid] = _definition(label, cost, "fusion", lead, "f" + lead.name + sidekick.name + tail,
                                         lead.effort, "+" + sidekick.name + tail)
    for uid, _, _, _, details in entries:
        if uid in built:
            if "cost_tier" in details:
                built[uid]["cost_tier"] = details["cost_tier"]
            if "cost_summary" in details:
                built[uid]["cost_summary"] = details["cost_summary"]
    checked: dict[str, ModelDefinition] = {}
    for uid, model in built.items():
        try:
            if model["variant"] == "base" or model["version"] == "noversion":
                raise ValueError("the words base and noversion are reserved for setting cards")
            checked[uid] = _checked(uid, model)
        except ValueError as err:
            reasons[uid] = str(err)
    pairs = Counter(_pair(model) for model in checked.values())
    models: dict[str, ModelDefinition] = {}
    colliding: dict[str, ModelDefinition] = {}
    for uid, model in checked.items():
        if pairs[_pair(model)] > 1:
            reasons[uid] = f"another model has the type devin-{model['name']}-{model['efforts'][0]}"
            colliding[uid] = model
        else:
            models[uid] = model
    ordered = {uid: models[uid] for uid, _, _, _, _ in entries if uid in models}
    unnamed: dict[str, ModelDefinition] = {}
    for uid, slug, label, cost, details in entries:
        if uid in reasons and uid not in models and uid not in colliding and uid not in unnamed \
                and reasons[uid] != LISTED_TWICE:
            try:
                unnamed[uid] = _checked(uid, _placeholder(uid, slug, label, cost, details, families))
            except ValueError:
                continue  # nothing a list entry could build on
    return ordered, [(uid, reasons[uid]) for uid in dict.fromkeys(uid for uid, _, _, _, _ in entries)
                     if uid in reasons and uid not in models], \
        {uid: colliding[uid] for uid, _, _, _, _ in entries if uid in colliding}, unnamed


def _placeholder(uid: str, slug: str, label: str, cost: str, details: dict[str, str],
                 families: list[list[str]]) -> ModelDefinition:
    """The definition a model that kankan cannot name gets (devin-harness T§4 step 5): the name ``unnamed``, the effort
    ``default`` and, when its family slug (its lead's for a fusion model) can be read, that family and version, otherwise
    the family ``other`` and no version. A Devin list entry gives it a name (and an effort) in ``_apply_names``."""
    fusion = slug == FUSION
    family_tokens: list[str] | None
    if not fusion:
        family_tokens = tokens(slug)
    elif uid.startswith(FUSION + "-"):
        family_tokens = _lead_family(tokens(uid[len(FUSION) + 1:].partition(SIDEKICK)[0]), families)
    else:
        family_tokens = None
    family, version, key = "other", "", []
    found = _single(family_tokens, family_tokens) if family_tokens else None
    if isinstance(found, _Single) and _FAMILY.fullmatch(found.family) and _PLAIN.fullmatch(found.version):
        family, version, key = found.family, found.version, list(found.key)
    kind = "fusion" if fusion else "single"
    model: ModelDefinition = {
        "family": family, "version": version, "variant": "", "display": label, "efforts": [DEFAULT_EFFORT],
        "name": UNNAMED, "version_key": key, "cost": cost, "kind": kind,
        "levels": [cost, kind, family, version, "", "", DEFAULT_EFFORT, "+" if fusion else ""],
    }
    if "cost_tier" in details:
        model["cost_tier"] = details["cost_tier"]
    if "cost_summary" in details:
        model["cost_summary"] = details["cost_summary"]
    return model


def _pair(model: ModelDefinition) -> tuple[str, str]:
    return model["name"], model["efforts"][0]


def _text(value: object, pattern: re.Pattern[str], what: str) -> str:
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ValueError(f"{what} is invalid")
    return value


def _checked(uid: str, value: object) -> ModelDefinition:
    """One definition checked and copied without unknown keys (devin-harness T§4 "Validation")."""
    if not isinstance(value, dict):
        raise ValueError(f"{uid}: a model must be an object")
    try:
        efforts = value.get("efforts")
        if not isinstance(efforts, list) or len(efforts) != 1:
            raise ValueError("efforts must be a list of one effort")
        levels = value.get("levels")
        if not isinstance(levels, list) or len(levels) != len(LEVELS) or not all(isinstance(item, str) for item in levels):
            raise ValueError(f"levels must be {len(LEVELS)} strings")
        key = value.get("version_key")
        if not isinstance(key, list) or not all(isinstance(item, int) and not isinstance(item, bool) for item in key):
            raise ValueError("version_key must be a list of integers")
        display = value.get("display")
        if not isinstance(display, str) or not _LINE.fullmatch(display.strip()):
            raise ValueError("display must be one line of text")
        cost, kind = value.get("cost"), value.get("kind")
        if cost not in ("free", "paid") or kind not in ("single", "fusion"):
            raise ValueError("cost must be free or paid and kind single or fusion")
        if levels[0] != cost or levels[1] != kind:
            raise ValueError("levels disagree with cost and kind")
        model: ModelDefinition = {
            "family": _text(value.get("family"), _FAMILY, "family"),
            "version": _text(value.get("version"), _PLAIN, "version"),
            "variant": _text(value.get("variant"), _PLAIN, "variant"),
            "display": display.strip(),
            "efforts": [_text(efforts[0], _EFFORT, "effort")],
            "name": _text(value.get("name"), _NAME, "name"),
            "levels": list(levels), "version_key": list(key), "cost": cost, "kind": kind,
        }
        for field in ("cost_tier", "cost_summary"):
            if field in value:
                detail = value[field]
                if not isinstance(detail, str) or not _LINE.fullmatch(detail):
                    raise ValueError(f"{field} must be one line of text")
                model[field] = detail
        if "maker" in value:
            model["maker"] = _text(value["maker"], _NAME, "maker")
    except ValueError as err:
        raise ValueError(f"{uid}: {err}") from None
    return model


def validate(raw: object, *, unique: bool = True) -> dict[str, ModelDefinition]:
    """Devin model definitions checked: what ``parse`` returns, and what the cache holds. Raises ValueError. An empty
    object is valid (the catalog is not read yet). A ``(name, effort)`` is unique, unless ``unique`` is false (the
    colliding definitions of ``parse_all``)."""
    if not isinstance(raw, dict):
        raise ValueError("devin models must be an object")
    models: dict[str, ModelDefinition] = {}
    seen: dict[tuple[str, str], str] = {}
    for uid, value in raw.items():
        if not isinstance(uid, str) or not uid.strip() or not _LINE.fullmatch(uid):
            raise ValueError(f"invalid model {uid!r}")
        model = _checked(uid, value)
        pair = _pair(model)
        if unique and pair in seen:
            raise ValueError(f"{seen[pair]} and {uid} have the same type devin-{pair[0]}-{pair[1]}")
        seen[pair] = uid
        models[uid] = model
    return models
