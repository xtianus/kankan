"""Durable per-card history for returning a started card to Normalization.

The lifecycle ref is independent of the card record so a completed card and an
interrupted reset retain their history. Callers include the returned operation
in the same transaction as the card transition and the acting lease.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from typing import Any, Literal

from kankan.errors import KankanError, Status
from kankan.refstore import NORMALIZATION_PREFIX, Create, Op, RefStore, RefValue, Update, normalization_ref, validate_card_id, validate_short_link

Stage = Literal["setting_up", "offered", "preserving", "authorized_cleanup", "finalizing", "settled"]
_STAGES = frozenset(("setting_up", "offered", "preserving", "authorized_cleanup", "finalizing", "settled"))
_VERSION = 1


@dataclass(frozen=True)
class Operation:
    """Journal for a single observed stay, including stage-specific recovery data."""

    stay_id: str
    operation_id: str
    stage: Stage
    data: dict[str, Any]


@dataclass(frozen=True)
class Lifecycle:
    card: str
    board: str
    short: str
    started: bool
    operation: Operation | None = None
    ignored_request: str | None = None
    retained_branch: dict[str, Any] | None = None
    historical_before: str | None = None

    def to_blob(self) -> dict[str, Any]:
        return {"schema": 2, "version": _VERSION, **asdict(self)}

    @classmethod
    def from_blob(cls, blob: dict[str, Any], card: str) -> Lifecycle:
        """Reject unknown versions, malformed identities and incomplete journals."""
        try:
            if type(blob.get("schema")) is not int or blob["schema"] != 2:
                raise ValueError("unknown schema")
            if type(blob.get("version")) is not int or blob["version"] != _VERSION:
                raise ValueError("unknown lifecycle version")
            if blob.get("card") != card:
                raise ValueError("card identity mismatch")
            validate_card_id(card)
            board = blob["board"]
            validate_card_id(board)
            short = blob["short"]
            validate_short_link(short)
            started = blob["started"]
            if type(started) is not bool:
                raise ValueError("invalid started flag")
            raw = blob.get("operation")
            operation = None
            if raw is not None:
                if not isinstance(raw, dict):
                    raise ValueError("invalid operation")
                stay_id, operation_id, stage, data = (
                    raw["stay_id"], raw["operation_id"], raw["stage"], raw["data"]
                )
                if not isinstance(stay_id, str) or not stay_id:
                    raise ValueError("invalid stay id")
                if not isinstance(operation_id, str) or not operation_id:
                    raise ValueError("invalid operation id")
                if not isinstance(stage, str) or stage not in _STAGES:
                    raise ValueError("invalid operation stage")
                if not isinstance(data, dict):
                    raise ValueError("invalid operation data")
                if stage in {"offered", "authorized_cleanup", "finalizing"}:
                    if not all(isinstance(data.get(key), str) and data[key]
                               for key in ("item_id", "checklist_id", "offer_activity")):
                        raise ValueError("invalid reset offer")
                if stage in {"authorized_cleanup", "finalizing"}:
                    authorization = data.get("authorization")
                    if not isinstance(authorization, dict) or not all(
                            isinstance(authorization.get(key), str) and authorization[key]
                            for key in ("action", "member", "date")):
                        raise ValueError("invalid reset authorization")
                    defaults = data.get("defaults")
                    if not isinstance(defaults, list) or not all(
                            isinstance(entry, (tuple, list)) and len(entry) == 2 and isinstance(entry[0], str)
                            and type(entry[1]) is bool for entry in defaults):
                        raise ValueError("invalid reset defaults")
                operation = Operation(stay_id, operation_id, stage, data)  # type: ignore[arg-type]  # validated against _STAGES above
            ignored_request = blob.get("ignored_request")
            if ignored_request is not None and not isinstance(ignored_request, str):
                raise ValueError("invalid ignored request")
            retained_branch = blob.get("retained_branch")
            if retained_branch is not None and not isinstance(retained_branch, dict):
                raise ValueError("invalid retained branch")
            historical_before = blob.get("historical_before")
            if historical_before is not None and not isinstance(historical_before, str):
                raise ValueError("invalid historical boundary")
            return cls(card, board, short, started, operation, ignored_request, retained_branch, historical_before)
        except (KeyError, TypeError, ValueError, KankanError) as err:
            raise KankanError(Status.NEEDS_RECONCILIATION,
                              f"malformed normalization lifecycle for {card}: {err}",
                              {"card": card}) from err


def read(store: RefStore, card: str) -> tuple[Lifecycle, RefValue] | None:
    """Read and validate a lifecycle and its expected ref value."""
    value = store.read(normalization_ref(card))
    if value is None:
        return None
    return Lifecycle.from_blob(value.meta, card), value


def write_op(store: RefStore, lifecycle: Lifecycle, expected: RefValue | None) -> Op:
    """Prepare a CAS write to combine with the caller's card and lease operations."""
    ref = normalization_ref(lifecycle.card)
    blob = lifecycle.to_blob()
    Lifecycle.from_blob(blob, lifecycle.card)
    oid = store.write_blob(blob)
    return Create(ref, oid) if expected is None else Update(ref, oid, expected.oid)


def started_op(store: RefStore, card: str, board: str, short: str) -> Op:
    """Prepare the started mark for an activation or automatic phase-exit transaction.

    A caller must retry the whole transaction on a ref mismatch and verify its
    actor lease in that transaction. Existing operation data is retained.
    """
    current = read(store, card)
    if current is None:
        return write_op(store, Lifecycle(card, board, short, True), None)
    lifecycle, value = current
    if lifecycle.board != board or lifecycle.short != short:
        raise KankanError(Status.NEEDS_RECONCILIATION,
                          f"normalization lifecycle identity changed for {card}", {"card": card})
    operation = lifecycle.operation
    if operation is not None and operation.stage != "settled":
        raise KankanError(Status.INELIGIBLE, f"Normalization reset is in progress for {card}.")
    return write_op(store, replace(lifecycle, started=True, operation=None), value)


def gated(store: RefStore, card: str) -> bool:
    """A journal whose external effects have not settled owns the card."""
    current = read(store, card)
    if current is None:
        return False
    operation = current[0].operation
    return operation is not None and operation.stage != "settled"


def request_marker(description: str) -> str | None:
    return next((line for line in description.splitlines() if line.startswith("kankan-merge-request: ")), None)


def ignores_request(store: RefStore, card: str, description: str) -> bool:
    marker = request_marker(description)
    if marker is None:
        return False
    current = read(store, card)
    return current is not None and current[0].ignored_request == marker


def retiring_instances(store: RefStore) -> set[str]:
    result = set()
    for ref, row in store.list_raw(NORMALIZATION_PREFIX).items():
        try:
            lifecycle = Lifecycle.from_blob(store._parse(ref, *row).meta, ref.removeprefix(NORMALIZATION_PREFIX))
        except KankanError:
            continue
        operation = lifecycle.operation
        if operation is not None and operation.stage == "setting_up" and not operation.data.get("retired"):
            holder = operation.data.get("holder")
            if isinstance(holder, str):
                result.add(holder)
    return result


def previous_branch(store: RefStore, card: str) -> dict[str, Any]:
    current = read(store, card)
    if current is None or current[0].retained_branch is None:
        return {}
    branch = current[0].retained_branch
    return {key: branch[key] for key in ("branch", "integration_branch", "label_snapshot") if key in branch}


def historical_boundary(store: RefStore, card: str) -> str:
    current = read(store, card)
    return (current[0].historical_before or "") if current is not None else ""
