"""Schema-2 card records (workflow technical §3.2, §3.3, §5.1)."""
import dataclasses
import re

import pytest

from kankan.errors import KankanError, Status
from kankan.refstore import RefStore
from kankan import cards
from kankan.cards import Record

CARD = "65a1" + "0" * 18 + "e3"


def make(**changes):
    return Record(card=CARD, short="Ab12Cd34", stage="impl", **changes)


def test_the_fields_are_those_of_the_specification():
    assert [field.name for field in dataclasses.fields(Record)] == [
        "card", "short", "stage", "kind", "holder", "assignment", "held", "session", "holder_type", "branch",
        "integration_branch", "label_snapshot", "implementer_type", "claim_order", "claim_assignment", "review_cycle",
        "review_seq",
        "test_failures", "test_failure_seq", "analysis", "plan", "conversation", "handoff", "merge_request", "target_list", "from_list",
        "pending_comment", "merge", "tested", "cause", "block", "pos", "limit_reassign",
        "qa_reassigned", "created", "updated",
        "schema", "nonce"]
    record = make()
    assert (record.schema, record.kind) == (2, "task")
    assert (record.review_cycle, record.review_seq, record.test_failures, record.test_failure_seq) == (0, 0, 0, 0)
    assert record.label_snapshot is None  # no card branch yet: nothing recorded


def test_a_record_round_trips_through_its_blob(git_repo):
    store = RefStore(git_repo, "main", schema=2)
    record = make(holder="impl-claude-1", held="active", branch="26kankan-Ab12Cd34", integration_branch="cms-rework",
                  label_snapshot=["integration:cms-rework"], claim_order=3, review_seq=2, pos=16384.5,
                  analysis={"approval_requested_at": "2026-12-06T10:00:00Z"},
                  pending_comment={"op_id": "done-0123456789abcdef", "text": "kankan: done"}, block={"comment": "c"})
    blob = store.write_blob(record.to_dict())
    back = Record.from_blob(store.read_blob(blob).meta)
    assert dataclasses.replace(back, nonce=None) == record
    assert back.nonce is not None
    assert Record.from_blob(back.to_dict()) == back


def test_a_record_still_holding_the_removed_stay_counter_is_read():
    """Renormalize T§2: unknown keys are ignored, so a record of the earlier version is read."""
    data = {**make().to_dict(), "normalization_stay": 3}
    assert "normalization_stay" not in Record.from_blob(data).to_dict()


def test_empty_fields_are_left_out_but_an_empty_label_snapshot_is_kept():
    data = make().to_dict()
    assert "holder" not in data and "pending_comment" not in data and "label_snapshot" not in data
    assert data["schema"] == 2 and data["review_cycle"] == 0 and data["kind"] == "task"
    # "no integration label when the card branch was created" is not "no card branch yet" (workflow T§15.3)
    recorded = make(label_snapshot=[]).to_dict()
    assert recorded["label_snapshot"] == []
    assert Record.from_blob(recorded).label_snapshot == []
    assert Record.from_blob(data).label_snapshot is None


def test_another_schema_or_a_malformed_blob_needs_reconciliation():
    data = make().to_dict()
    for bad in ({**data, "schema": 1}, {**data, "schema": 3}, {k: v for k, v in data.items() if k != "schema"},
                {k: v for k, v in data.items() if k != "card"}):
        with pytest.raises(KankanError) as exc:
            Record.from_blob(bad)
        assert exc.value.status == Status.NEEDS_RECONCILIATION


def test_unknown_keys_are_ignored():
    assert Record.from_blob({**make().to_dict(), "future": 1}) == make()


def test_evolve_keeps_the_card_and_drops_the_nonce():
    record = Record.from_blob({**make(claim_order=1).to_dict(), "nonce": "n" * 32, "updated": "2020-01-01T00:00:00Z"})
    newer = record.evolve(stage="review", holder=None, review_seq=1)
    assert (newer.stage, newer.review_seq, newer.claim_order, newer.card) == ("review", 1, 1, CARD)
    assert newer.nonce is None and newer.created == record.created
    assert newer.updated != "2020-01-01T00:00:00Z"
    assert record.stage == "impl"


def test_transition_ids_are_sixteen_hex_characters():
    ids = {cards.new_transition_id() for _ in range(50)}
    assert len(ids) == 50
    assert all(re.fullmatch(r"[0-9a-f]{16}", value) for value in ids)


def pending(op_id, text="kankan: moved to Review"):
    return {"op_id": op_id, "text": text}


def test_same_effect_ignores_nonce_updated_and_transition_id_only():
    first = make(pending_comment=pending("done-" + "a" * 16), target_list="L1")
    other_run = dataclasses.replace(first, nonce="n" * 32, updated="2030-01-01T00:00:00Z",
                                    pending_comment=pending("done-" + "b" * 16))
    assert cards.same_effect(first, other_run) and cards.same_effect(other_run, first)
    assert first.pending_comment == pending("done-" + "a" * 16)  # nothing was modified
    differ = {
        "kind prefix": dataclasses.replace(first, pending_comment=pending("changes-" + "a" * 16)),
        "text": dataclasses.replace(first, pending_comment=pending("done-" + "a" * 16, "kankan: moved to Done")),
        "no comment": dataclasses.replace(first, pending_comment=None),
        "target list": dataclasses.replace(first, target_list="L2"),
        "stage": dataclasses.replace(first, stage="review"),
        "created": dataclasses.replace(first, created="2001-01-01T00:00:00Z"),
        "claim order": dataclasses.replace(first, claim_order=4),
        "snapshot": dataclasses.replace(first, label_snapshot=[]),
    }
    for what, record in differ.items():
        assert not cards.same_effect(first, record), what
        assert not cards.same_effect(record, first), what
    # only a 16-hex suffix is a transition id: any other op-id must match as a whole
    odd = dataclasses.replace(first, pending_comment=pending("done-xyz"))
    assert cards.same_effect(odd, dataclasses.replace(odd, nonce="m" * 32))
    assert not cards.same_effect(odd, dataclasses.replace(odd, pending_comment=pending("done-xyw")))
    short_id = dataclasses.replace(first, pending_comment=pending("done-" + "a" * 15))
    assert not cards.same_effect(short_id, dataclasses.replace(short_id, pending_comment=pending("done-" + "b" * 15)))
    # a kind may contain hyphens: only the last 16 hex characters are the transition id
    hyphen = dataclasses.replace(first, pending_comment=pending("tests-failed-" + "a" * 16))
    assert cards.same_effect(hyphen, dataclasses.replace(hyphen, pending_comment=pending("tests-failed-" + "c" * 16)))
    assert not cards.same_effect(hyphen, dataclasses.replace(hyphen, pending_comment=pending("failed-" + "c" * 16)))
