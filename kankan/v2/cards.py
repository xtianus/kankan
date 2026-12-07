"""Card records of the phase workflow (workflow technical §3.2, §3.3, §5.1): the schema-2 ``Record`` that the ref
``refs/agent-cards/<cardId>`` points to, the transition id and the comparison that recognizes one's own earlier change.
The transitions themselves are added by a later task."""
from __future__ import annotations

import re
import secrets
from copy import deepcopy
from dataclasses import asdict, dataclass, field, fields, replace
from typing import Any

from kankan import clock
from kankan.errors import KankanError, Status

SCHEMA = 2


def _now() -> str:
    return clock.iso(clock.now())


@dataclass
class Record:
    """The fields of workflow T§3.2, in its order. A field that is ``None`` is left out of the blob, so ``None`` and a
    missing key mean the same, except where an empty value is itself a value: ``label_snapshot`` is ``None`` while the
    card has no card branch and ``[]`` when the branch was created for a card without an ``integration:`` label."""
    card: str
    short: str
    stage: str  # analysis, impl, review, integration, normalization, blocked, done
    kind: str = "task"  # task, question, merge_request
    holder: str | None = None
    assignment: str | None = None
    held: str | None = None  # assigned, active
    session: str | None = None
    holder_type: str | None = None
    branch: str | None = None
    integration_branch: str | None = None
    label_snapshot: list[str] | None = None
    implementer_type: str | None = None
    claim_order: int | None = None
    review_cycle: int = 0
    review_seq: int = 0
    test_failures: int = 0
    analysis: dict[str, Any] | None = None
    plan: dict[str, Any] | None = None
    conversation: str | None = None
    handoff: dict[str, Any] | None = None
    merge_request: dict[str, Any] | None = None
    target_list: str | None = None
    from_list: str | None = None
    pending_comment: dict[str, str] | None = None  # {"op_id": "<kind>-<transition id>", "text": ...}
    merge: str | None = None
    tested: str | None = None
    cause: str | None = None
    block: dict[str, Any] | None = None
    pos: float | None = None
    normalization_stay: int | None = None  # workflow T§6: the Normalization stay that normalized the card
    created: str = field(default_factory=_now)
    updated: str = field(default_factory=_now)
    schema: int = SCHEMA
    nonce: str | None = None  # set by ``RefStore.write_blob``

    def to_dict(self) -> dict[str, Any]:
        return {key: value for key, value in asdict(self).items() if value is not None}

    @classmethod
    def from_blob(cls, data: dict[str, Any]) -> "Record":
        """The record of a blob read from a card ref; a record of another schema, or one without its card, is
        ``needs_reconciliation``. Keys this version does not know are ignored."""
        if not isinstance(data, dict) or data.get("schema") != SCHEMA:
            raise KankanError(Status.NEEDS_RECONCILIATION, "a card record of another schema",
                              {"schema": data.get("schema") if isinstance(data, dict) else None})
        known = {item.name for item in fields(cls)}
        try:
            return cls(**{key: value for key, value in data.items() if key in known})
        except TypeError as err:
            raise KankanError(Status.NEEDS_RECONCILIATION, f"a malformed card record: {err}") from err

    def evolve(self, **changes: Any) -> "Record":
        """A copy with ``changes`` applied (a name that is not a field is a ``TypeError``), no ``nonce`` (the new blob
        gets its own) and ``updated`` now."""
        return replace(deepcopy(self), **{"nonce": None, "updated": _now(), **changes})


def new_transition_id() -> str:
    """16 random hex characters, generated before the record's blob is written: the transition's op-id is
    ``"<kind>-<transition id>"`` (workflow T§5.1)."""
    return secrets.token_hex(8)


_TRANSITION_ID = re.compile(r"-[0-9a-f]{16}$")


def _effect(record: Record) -> dict[str, Any]:
    data = record.to_dict()
    data.pop("nonce", None)
    data.pop("updated", None)
    pending = data.get("pending_comment")
    if isinstance(pending, dict) and isinstance(pending.get("op_id"), str):
        data["pending_comment"] = {**pending, "op_id": _TRANSITION_ID.sub("-", pending["op_id"])}
    return data


def same_effect(first: Record, second: Record) -> bool:
    """Whether two records are the same change (workflow T§3.3): equal but for the ``nonce``, ``updated`` and the
    16-hex transition id at the end of ``pending_comment["op_id"]``, which each run generates for itself. The
    comment's text and the ``<kind>-`` before the id still have to match."""
    return _effect(first) == _effect(second)
