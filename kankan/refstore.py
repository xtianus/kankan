"""The only module that reads and writes kankan refs (workflow technical §3.3).

Refs under ``refs/agent-cards/`` and ``refs/agent-seats/`` point to immutable JSON
blobs; so do the v0.2 refs ``refs/agent-instances/``, ``refs/agent-integration/`` and ``refs/agent-dispatcher``
(workflow T§3.3). Every change is a compare-and-swap ``git update-ref`` or an atomic ``git update-ref --stdin``
transaction. A store reads blobs of one schema (``schema``: 1 for v1, 2 for v0.2); a ``migrate`` run reads with one
store and writes with the other.
"""

from __future__ import annotations

import json
import re
import secrets
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Union

from kankan import gitutil
from kankan.errors import KankanError, Status

ZERO = "0" * 40
CARD_PREFIX = "refs/agent-cards/"
NORMALIZATION_PREFIX = "refs/agent-normalization/"
SEAT_PREFIX = "refs/agent-seats/"
INSTANCE_PREFIX = "refs/agent-instances/"
INTEGRATION_PREFIX = "refs/agent-integration/"
DISPATCHER_REF = "refs/agent-dispatcher"

_CARD_RE = re.compile(r"^[0-9a-f]{24}$")
_SHORT_RE = re.compile(r"^[A-Za-z0-9]{8}$")
_SEAT_RE = re.compile(r"^[a-z]+-([0-9]+|qa([2-9]|[1-9][0-9]+)?)$")
_INSTANCE_RE = re.compile(r"^(analysis|impl|review|integration)-[a-z][a-z0-9]*-[1-9][0-9]*$")
# expected-value mismatches and lock-file contention only; anything else (permissions...) is an error
_MISMATCH = ("but expected", "reference already exists", "unable to resolve reference", "File exists")


def _validate(regex: re.Pattern, value: str, what: str) -> str:
    if not isinstance(value, str) or not regex.match(value):
        raise KankanError(Status.USAGE_ERROR, f"invalid {what}: {value!r}")
    return value


def validate_card_id(value: str) -> str:
    return _validate(_CARD_RE, value, "card id")


def validate_short_link(value: str) -> str:
    return _validate(_SHORT_RE, value, "shortLink")


def validate_seat(value: str) -> str:
    return _validate(_SEAT_RE, value, "seat")


def validate_instance(value: str) -> str:
    return _validate(_INSTANCE_RE, value, "instance")


def validate_branch(value: str) -> str:
    """A branch name that ``git check-ref-format --branch`` accepts. It prints the name back: inside a repository it
    expands a shorthand such as ``@{-1}`` to a branch name, which is not the name given, so that is refused."""
    if isinstance(value, str) and value and "\0" not in value:
        proc = subprocess.run(["git", "check-ref-format", "--branch", value], capture_output=True, text=True)
        if proc.returncode == 0 and proc.stdout.strip() == value:
            return value
    raise KankanError(Status.USAGE_ERROR, f"invalid branch name: {value!r}")


def card_ref(card_id: str) -> str:
    return CARD_PREFIX + validate_card_id(card_id)


def normalization_ref(card_id: str) -> str:
    return NORMALIZATION_PREFIX + validate_card_id(card_id)


def seat_ref(seat: str) -> str:
    return SEAT_PREFIX + validate_seat(seat)


def instance_ref(instance: str) -> str:
    return INSTANCE_PREFIX + validate_instance(instance)


def integration_ref(branch: str) -> str:
    """The ownership ref of an integration branch (workflow T§15.2)."""
    return INTEGRATION_PREFIX + validate_branch(branch)


def dispatcher_ref() -> str:
    return DISPATCHER_REF


@dataclass
class RefValue:
    oid: str
    meta: dict


@dataclass
class Verify:
    ref: str
    oid: Optional[str]  # None: the ref must not exist


@dataclass
class Create:
    ref: str
    oid: str


@dataclass
class Update:
    ref: str
    new: str
    old: str


@dataclass
class Delete:
    ref: str
    old: str


@dataclass
class Main:
    new: str
    old: str


@dataclass
class Integration:
    """A move of ``refs/heads/<branch>`` for any integration branch, the default one or one kankan owns (workflow
    T§3.3): ``update`` from ``old``, or ``create`` when ``old`` is None (the branch must not exist)."""
    branch: str
    new: str
    old: Optional[str] = None


@dataclass
class VerifyBranch:
    """``refs/heads/<branch>`` must be at ``oid`` (a card branch the transaction depends on, limit-reassign T§4)."""
    branch: str
    oid: str


Op = Union[Verify, Create, Update, Delete, Main, Integration, VerifyBranch]


def _check_ref(ref: str) -> str:
    if ref.startswith(CARD_PREFIX):
        validate_card_id(ref[len(CARD_PREFIX):])
    elif ref.startswith(NORMALIZATION_PREFIX):
        validate_card_id(ref[len(NORMALIZATION_PREFIX):])
    elif ref.startswith(SEAT_PREFIX):
        validate_seat(ref[len(SEAT_PREFIX):])
    elif ref.startswith(INSTANCE_PREFIX):
        validate_instance(ref[len(INSTANCE_PREFIX):])
    elif ref.startswith(INTEGRATION_PREFIX):
        validate_branch(ref[len(INTEGRATION_PREFIX):])
    elif ref == DISPATCHER_REF:
        pass
    else:
        raise KankanError(Status.INTERNAL_ERROR, f"not a kankan ref: {ref}")
    return ref


class RefStore:
    def __init__(self, repo: Path, integration_branch: str, schema: int = 1) -> None:
        self.repo: Path = Path(repo)
        self.integration_branch: str = integration_branch
        self.schema: int = schema  # the only schema this store reads

    def write_blob(self, meta: dict) -> str:
        meta = dict(meta)
        meta.setdefault("nonce", secrets.token_hex(16))
        text = json.dumps(meta, sort_keys=True, separators=(",", ":"))
        return gitutil.out(self.repo, ["hash-object", "-w", "--stdin"], input=text)

    def _parse(self, ref: str, oid: str, kind: str, body: str) -> RefValue:
        if kind != "blob":
            raise KankanError(Status.NEEDS_RECONCILIATION, f"{ref} points to a {kind}, not a blob", {"ref": ref})
        try:
            meta = json.loads(body)
        except ValueError:
            raise KankanError(Status.NEEDS_RECONCILIATION, f"{ref} points to a malformed blob", {"ref": ref})
        if not isinstance(meta, dict) or meta.get("schema") != self.schema:
            raise KankanError(Status.NEEDS_RECONCILIATION, f"{ref} has an unknown schema", {"ref": ref})
        return RefValue(oid, meta)

    def read_blob(self, oid: str) -> RefValue:
        body = gitutil.out(self.repo, ["cat-file", "blob", oid])
        return self._parse(oid, oid, "blob", body)

    def read(self, ref: str) -> Optional[RefValue]:
        _check_ref(ref)
        return self.list(ref).get(ref)

    def list(self, prefix: str) -> Dict[str, RefValue]:
        """Read every ref under ``prefix`` (or the exact ref); malformed ones raise NEEDS_RECONCILIATION."""
        raw = self.list_raw(prefix)
        return {ref: self._parse(ref, oid, kind, body) for ref, (oid, kind, body) in raw.items()}

    def list_raw(self, prefix: str) -> Dict[str, tuple]:
        """Like ``list`` but returns ``(oid, type, text)`` without validation (for diagnostics)."""
        lines = gitutil.out(self.repo, ["for-each-ref", "--format=%(refname) %(objectname) %(objecttype)", prefix])
        entries = [line.split(" ") for line in lines.splitlines() if line]
        if not prefix.endswith("/"):
            entries = [e for e in entries if e[0] == prefix]
        if not entries:
            return {}
        batch = subprocess.run(["git", "-C", str(self.repo), "cat-file", "--batch"],
                               input="".join(f"{oid}\n" for _, oid, _ in entries).encode(),
                               capture_output=True, check=True).stdout
        result = {}
        pos = 0
        for ref, oid, kind in entries:
            header_end = batch.index(b"\n", pos)
            size = int(batch[pos:header_end].split(b" ")[2])
            body = batch[header_end + 1:header_end + 1 + size]
            pos = header_end + 1 + size + 1
            result[ref] = (oid, kind, body.decode("utf-8", "replace") if kind == "blob" else "")
        return result

    def create(self, ref: str, oid: str) -> None:
        """Create ``ref``; a ref already at ``oid`` is our own earlier success, else ALREADY_CLAIMED."""
        _check_ref(ref)
        proc = gitutil.run(self.repo, ["update-ref", ref, oid, ZERO], check=False)
        if proc.returncode == 0:
            return
        current = gitutil.rev(self.repo, ref)
        if current == oid:
            return
        if current is None:
            raise KankanError(Status.INTERNAL_ERROR, f"cannot create {ref}: {proc.stderr.strip()}")
        raise KankanError(Status.ALREADY_CLAIMED, f"{ref} already exists", {"ref": ref})

    def update(self, ref: str, new: str, old: str) -> bool:
        return self.transaction([Update(ref, new, old)])

    def delete(self, ref: str, old: str) -> bool:
        return self.transaction([Delete(ref, old)])

    def delete_exact(self, refs: Dict[str, str]) -> Optional[str]:
        """Delete every ref of ``refs`` (name -> expected OID) in one ``update-ref --no-deref --stdin`` transaction:
        a symbolic ref is never followed, and a ref whose value changed fails the whole transaction. Any name under
        ``refs/agent-cards/``, ``refs/agent-seats/``, ``refs/agent-instances/`` or ``refs/agent-integration/`` is
        accepted, and ``refs/agent-dispatcher`` itself (``kankan destroy`` deletes leftovers whose names kankan would
        not write). Returns git's error text when the transaction fails, else None."""
        for ref in refs:
            if ref != DISPATCHER_REF and not ref.startswith((CARD_PREFIX, SEAT_PREFIX, INSTANCE_PREFIX,
                                                             INTEGRATION_PREFIX, NORMALIZATION_PREFIX)):
                raise KankanError(Status.INTERNAL_ERROR, f"not a kankan ref: {ref}")
        lines = "start\n" + "".join(f"delete {ref} {oid}\n" for ref, oid in sorted(refs.items())) + "prepare\ncommit\n"
        proc = gitutil.run(self.repo, ["update-ref", "--no-deref", "--stdin"], input=lines, check=False)
        return None if proc.returncode == 0 else (proc.stderr.strip() or f"exit {proc.returncode}")

    def transaction(self, ops: List[Op]) -> bool:
        """Apply all ops atomically; False only on a value mismatch or a locked ref."""
        lines = ["start"]
        for op in ops:
            if isinstance(op, Verify):
                lines.append(f"verify {_check_ref(op.ref)} {op.oid or ZERO}")
            elif isinstance(op, Create):
                lines.append(f"create {_check_ref(op.ref)} {op.oid}")
            elif isinstance(op, Update):
                lines.append(f"update {_check_ref(op.ref)} {op.new} {op.old}")
            elif isinstance(op, Delete):
                lines.append(f"delete {_check_ref(op.ref)} {op.old}")
            elif isinstance(op, Main):
                lines.append(f"update refs/heads/{self.integration_branch} {op.new} {op.old}")
            elif isinstance(op, VerifyBranch):
                lines.append(f"verify refs/heads/{validate_branch(op.branch)} {op.oid}")
            elif isinstance(op, Integration):
                head = f"refs/heads/{validate_branch(op.branch)}"  # the name comes from a label: never trusted
                lines.append(f"create {head} {op.new}" if op.old is None else f"update {head} {op.new} {op.old}")
            else:
                raise KankanError(Status.INTERNAL_ERROR, f"unknown op {op!r}")
        lines += ["prepare", "commit", ""]
        with gitutil.uninterrupted():  # never cut off half-way: a killed update-ref leaves its ref locked
            proc = gitutil.run(self.repo, ["update-ref", "--stdin"], input="\n".join(lines), check=False)
        if proc.returncode == 0:
            return True
        if any(marker in proc.stderr for marker in _MISMATCH):
            return False
        raise KankanError(Status.INTERNAL_ERROR, f"ref transaction failed: {proc.stderr.strip()}")
