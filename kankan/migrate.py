"""Convert a quiescent seat-layout board and clone to the phase workflow (operations technical §3)."""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from kankan import faults, gitutil, listnames
from kankan.boardreader import LIVE, BoardReader
from kankan.config import Paths, atomic_write_json, project_lock, read_json, registry_block, write_registry_block
from kankan.errors import KankanError, Status
from kankan.refstore import (CARD_PREFIX, DISPATCHER_REF, INSTANCE_PREFIX, SEAT_PREFIX, Delete, Op, RefStore,
                             RefValue, Update, card_ref, validate_seat, validate_short_link)
from kankan.tmux import Tmux
from kankan.trello import Card, Snapshot, TrelloClient
from kankan import (activation, boardconfig, config, fastpoll_titles, init, instances, messages, model_catalog,
                    settings_setup)
from kankan import tmux_names, tune, worktrees
from kankan.adapters import Adapter, adapter_types, load_adapter
from kankan.cards import Record
from kankan.config import BOARD_VERSION, BoardVersionError, Config
from kankan.project import Project

OLD_IMPL = "Implementation Agents"
OLD_REVIEW = "Review Agents"
OLD_SETTINGS = (OLD_IMPL, OLD_REVIEW, "Q&A Agents")
OBSOLETE_FILES = ("qa.json", "qa-answered.json", "qa-pool.json", "title-prefixes.json", "board-settings.json",
                  "card-sections.json")
SEAT_LIST_ROLES = {"in_progress": "leftover", "implemented": "implemented", "review": "leftover"}


def _version(cfg: Config, desc: str) -> int:
    try:
        config.check_registry(cfg, desc)
    except BoardVersionError as err:
        if err.board_version != 1:
            raise
        return 1
    except KankanError as err:
        if (err.data or {}).get("board_registry") is not None:
            raise KankanError(Status.NEEDS_ACTION, messages.MIGRATE_OTHER_CLONE) from err
        raise
    return BOARD_VERSION


def _cards_in(snap: Snapshot, list_id: str) -> list[Card]:
    return sorted((card for card in snap.cards.values() if card.list_id == list_id and not card.closed),
                  key=lambda card: card.pos)


def _effective_names(project: Project, cards: list[Card]) -> dict[str, str]:
    """The logical names of ``cards``: raw titles with any owned fast-poll indicator projected away."""
    journal = fastpoll_titles.view(project)
    return {card.id: fastpoll_titles.effective_name(card.id, card.name, journal,
                                                    sent_at=project.board.last_card_sent_at.get(card.id))
            for card in cards}


def _records(refs: RefStore, prefix: str = CARD_PREFIX) -> dict[str, RefValue]:
    """A restart partway through migration can see both schemas."""
    result: dict[str, RefValue] = {}
    for ref, (oid, kind, body) in refs.list_raw(prefix).items():
        try:
            meta = json.loads(body) if kind == "blob" else None
        except ValueError:
            meta = None
        if not isinstance(meta, dict) or meta.get("schema") not in (1, 2):
            raise KankanError(Status.NEEDS_RECONCILIATION, messages.MIGRATE_CARD_CHANGED.format(card=ref))
        result[ref] = RefValue(oid, meta)
    return result


@dataclass
class Migration:
    project: Project
    raw: dict[str, Any] | None
    journal: dict[str, Any]
    ask: init._Asker
    say: init.Say
    tmux: Tmux

    @property
    def cfg(self) -> Config:
        return self.project.cfg

    @property
    def paths(self) -> Paths:
        return self.project.paths

    @property
    def refs(self) -> RefStore:
        return self.project.refs

    @property
    def client(self) -> TrelloClient:
        return self.project.trello

    @property
    def old(self) -> dict[str, Any]:
        assert self.raw is not None
        return self.raw

    def snapshot(self) -> Snapshot:
        snap = self.project.board.snapshot(LIVE)
        if _version(self.cfg, snap.desc) != 1:
            raise KankanError(Status.NEEDS_ACTION, messages.MIGRATE_BOARD_CHANGED)
        return snap

    def save(self) -> None:
        if self.raw is None:
            self.cfg.migration = self.journal
            config.save_config(self.paths, self.cfg)
        else:
            self.raw["migration"] = self.journal
            atomic_write_json(config.config_path(self.paths), self.raw)

    def mark(self, step: int) -> None:
        self.journal["done"].append(step)
        self.save()
        self.say(f"{step}. {messages.MIGRATE_STEPS[step - 1]}")
        faults.point(f"migrate_step_{step}")

    def seat_names(self) -> set[str]:
        names = set(self.old.get("seats", {})) if self.raw is not None else set()
        names.update(ref[len(SEAT_PREFIX):] for ref in self.refs.list_raw(SEAT_PREFIX))
        names.update(path.stem for path in self.paths.seats_dir.glob("*.lock") if "." not in path.stem)
        names.update(path.name.removesuffix(".proc.json") for path in self.paths.seats_dir.glob("*.proc.json"))
        return {validate_seat(name) for name in names}

    def seat_lists(self) -> dict[str, str]:
        lists = {self.old[key]: role for key, role in (("backlog", "backlog"), ("qa_list", "qa"))
                 if self.old.get(key)}
        for seat in self.old.get("seats", {}).values():
            for key, role in SEAT_LIST_ROLES.items():
                if seat.get(key):
                    lists[seat[key]] = role
        return lists

    def gate(self) -> None:
        """Repeat the safety checks before resuming any previous attempt."""
        running = tmux_names.project_sessions(self.tmux, self.paths.repo)
        instance_dir = self.paths.kankan_dir / "instances"
        new_instances = {path.stem for path in instance_dir.glob("*.lock") if "." not in path.stem}
        new_instances.update(path.name.removesuffix(".proc.json") for path in instance_dir.glob("*.proc.json"))
        new_instances.update(ref[len(INSTANCE_PREFIX):] for ref in self.refs.list_raw(INSTANCE_PREFIX))
        for folder, names in ((self.paths.seats_dir, self.seat_names()), (instance_dir, new_instances)):
            running.extend(name for name in sorted(names)
                           if instances.running_files(folder / f"{name}.lock", folder / f"{name}.proc.json"))
        if instances.running_files(self.paths.kankan_dir / "dispatcher.lock",
                                   self.paths.kankan_dir / "dispatcher.proc.json", ("supervisor", "dispatcher")):
            running.append(DISPATCHER_REF.rsplit("/", 1)[-1])
        if running:
            raise KankanError(Status.NEEDS_ACTION, messages.MIGRATE_RUNNING.format(names=", ".join(running)))
        for ref, record in _records(self.refs).items():
            meta = record.meta
            if meta.get("owner") or meta.get("holder"):
                raise KankanError(Status.NEEDS_ACTION, messages.MIGRATE_HELD.format(card=ref[len(CARD_PREFIX):]))
            # v1 confirm_move clears from_list but keeps target_list after the handoff reaches Backlog.
            if meta.get("schema") == 1 and meta.get("cause") == "handoff" and meta.get("from_list"):
                self.pending(ref)
        pending = next((self.paths.kankan_dir / "qa").glob("*/pending.json"), None)
        if pending is not None:
            self.pending(pending)
        for name in sorted(self.seat_names()):
            state = self.paths.seats_dir / f"{name}.state.json"
            if (read_json(state, {}) or {}).get("block_journal"):
                self.pending(state)

    @staticmethod
    def pending(path: str | Path) -> None:
        raise KankanError(Status.NEEDS_ACTION, messages.MIGRATE_PENDING.format(path=path))

    def lists(self) -> None:
        kept = {key: self.old[old_key] for key, old_key in (("blocked", "blocked"), ("kankan", "settings_list"),
                                                          ("done", "done")) if self.old.get(old_key)}
        if "normalization" not in self.journal:
            self.journal["normalization"] = self.ask.yes(messages.INIT_ASK_NORMALIZATION, True)
            self.save()
        self.cfg.normalization = self.journal["normalization"]
        snap = self.snapshot()
        phase_keys = [key for key in config.LIST_KEYS if self.cfg.normalization or key != "normalization"]
        for key, ident in kept.items():
            current = snap.lists.get(ident)
            if current is None:
                raise KankanError(Status.CONFIG_ERROR, messages.MIGRATE_LIST_MISSING.format(name=config.LIST_NAMES[key]))
            if current.closed:
                self.client.unarchive_list(ident)
                current.closed = False
        # The existing list IDs are authoritative. Adopt the other phase lists by name, or create them.
        self.cfg.lists = kept
        known = self.list_prefix()
        init.ensure_lists(self.cfg, self.client, snap, init._Asker(input, False), list_prefix=known,
                          old_list_prefix=known, exclude_adopt=self.seat_lists())
        if "list_positions" not in self.journal:
            old_ids = set(kept.values()) | set(self.seat_lists())
            old = [lst.pos for lst in snap.lists.values() if not lst.closed and lst.id in old_ids]
            anchor = min(old, default=init.LIST_GAP)
            managed = old_ids | set(self.cfg.lists.values())
            next_pos = min((lst.pos for lst in snap.lists.values() if not lst.closed and lst.id not in managed
                            and lst.pos > anchor), default=anchor + init.LIST_GAP)
            gap = (next_pos - anchor) / len(phase_keys)
            self.journal["list_positions"] = {key: anchor + index * gap for index, key in enumerate(phase_keys)}
            self.save()
        fresh = self.snapshot()
        for key, ident in self.cfg.lists.items():
            current = fresh.lists[ident]
            name = listnames.title(key, known)
            if current.name != name:
                self.client.rename_list(ident, name)
            pos = self.journal["list_positions"][key]
            if current.pos != pos:
                self.client.set_list_pos(ident, pos)
        self.journal["lists"] = self.cfg.lists

    def list_prefix(self) -> str:
        """The prefix of the phase lists: the one ``kankan.tune`` sets, else version 1's (which ``carry_properties``
        saves later), else the default."""
        folder = self.paths.repo / tune.TUNE_DIR
        if any(tune.file_value(path, "list_prefix") is not None for path in (folder / tune.LOCAL_FILE,
                                                                             folder / tune.COMMITTED_FILE)):
            return listnames.current(self.paths.repo)
        old = self.old.get("list_prefix")
        return old.strip() if isinstance(old, str) else listnames.current(self.paths.repo)

    def labels(self) -> None:
        snap = self.snapshot()
        self.cfg.labels = {key: self.old[old_key] for key, old_key in
                           (("hold", "label_hold"), ("error", "label_error"), ("answer_needed", "label_question"))
                           if self.old.get(old_key)}
        answer_name = config.LABEL_NAMES["answer_needed"]
        answer = snap.labels.get(self.cfg.labels.get("answer_needed", ""))
        if answer is None:
            answer = next((label for label in snap.labels.values() if label.name == "Question"), None)
        if answer is not None:
            if answer.name != answer_name:
                self.client.rename_label(answer.id, answer_name)
            self.cfg.labels["answer_needed"] = answer.id
        init.ensure_labels(self.cfg, self.client, snap)
        self.journal["labels"] = self.cfg.labels

    def read_old_settings(self, adapters: dict[str, Adapter]) -> None:
        if "ticks" in self.journal:
            return
        cards = self.project.board.settings_cards(self.cfg.lists["kankan"], LIVE).cards
        effective = _effective_names(self.project, cards)
        originals: dict[str, Card] = {}
        for card in cards:
            name = effective.get(card.id, card.name)
            if card.closed or name not in OLD_SETTINGS:
                continue
            if name in originals:
                raise KankanError(Status.NEEDS_ACTION, messages.MIGRATE_SETTING_DUPLICATE.format(title=name))
            originals[name] = card
        self.journal["ticks"] = {title: _ticks(originals[title], adapters) if title in originals else {}
                                 for title in (OLD_IMPL, OLD_REVIEW)}
        self.journal["old_settings_cards"] = [card.id for card in originals.values()]
        self.save()

    def move_cards(self, adapters: dict[str, Adapter]) -> None:
        snap = self.snapshot()
        self.read_old_settings(adapters)
        seats = self.seat_lists()
        entries = self.journal["cards"]
        if not self.journal.get("card_plan"):
            plan: list[str] = []
            for group in ("backlog", "qa", "implemented", "leftover"):
                for list_id, role in seats.items():
                    if role != group:
                        continue
                    cards = _cards_in(snap, list_id)
                    if role == "backlog":
                        cards.reverse()
                    for card in cards:
                        entries[card.id] = {"from": list_id, "role": role}
                        plan.append(card.id)
            self.journal["card_plan"] = plan
            self.save()
        for card_id in self.journal["card_plan"]:
            entry = entries[card_id]
            if not entry.get("done"):
                self.move_card(card_id, entry)
                entry["done"] = True
                self.save()

    def move_card(self, card_id: str, entry: dict[str, Any]) -> None:
        card = self.project.board.card(card_id, LIVE)
        role = entry["role"]
        stage = "review" if role == "implemented" else "analysis"
        destination = self.cfg.lists[stage]
        if card is None or card.closed or card.list_id not in (entry["from"], destination):
            return  # the card was removed from the migration's source and destination by the user
        if role == "implemented":
            rec = self.save_implemented(card)
            if rec.implementer_type:
                activation.implementer_label(self.project, card.id, rec.implementer_type, snapshot=self.snapshot())
        elif role == "qa" and self.cfg.labels["question"] not in card.label_ids:
            self.client.add_label(card.id, self.cfg.labels["question"])
        if card.list_id != destination:
            faults.point("migrate_card_before")
            try:
                self.client.move_card(card.id, destination, pos="bottom" if role in ("qa", "implemented") else "top",
                                      retry=False)
            except KankanError as err:
                if err.status != Status.NETWORK_ERROR:
                    raise
                fresh = self.project.board.card(card.id, LIVE)
                if fresh is None or fresh.closed or fresh.list_id != destination:
                    raise
            faults.point("migrate_card_after")
        if role == "leftover":
            self.client.comment_once(card.id, messages.MIGRATE_LEFTOVER, f"migrate-leftover-{card.id}")

    def save_implemented(self, card: Card) -> Record:
        ref = card_ref(card.id)
        previous = _records(self.refs, ref).get(ref)
        if previous is not None and previous.meta["schema"] == 2:
            return Record.from_blob(previous.meta)
        meta = previous.meta if previous else {}
        branch = meta.get("branch")
        if branch is None:
            candidates = worktrees.find_branches(self.paths.repo, card.short)
            branch = candidates[0] if len(candidates) == 1 else None
        record = self.convert(card, "review", meta, branch=branch)
        oid = self.refs.write_blob(record.to_dict())
        if previous is None:
            self.refs.create(ref, oid)
        elif not self.refs.update(ref, oid, previous.oid):
            raise KankanError(Status.NEEDS_RECONCILIATION, messages.MIGRATE_CARD_CHANGED.format(card=card.id))
        return record

    def convert(self, card: Card, stage: str, meta: dict[str, Any], *, branch: str | None) -> Record:
        implementer = meta.get("implementer_type")
        if not implementer and meta.get("implementer"):
            implementer = meta["implementer"].split("-", 1)[0]
        migrated = self.journal["ticks"][OLD_IMPL].get(implementer)
        handoff = {"comments": meta["handoff"]} if isinstance(meta.get("handoff"), list) else None
        return Record(card=card.id, short=card.short, stage=stage, branch=branch,
                      integration_branch=meta.get("integration_branch") or self.cfg.integration_branch,
                      implementer_type=migrated, cause=meta.get("cause"), block=meta.get("block"), handoff=handoff,
                      **({"created": meta["created"]} if meta.get("created") else {}))

    def settings_cards(self) -> None:
        self.snapshot()
        list_id = self.cfg.lists["kankan"]
        old_ids = self.journal["old_settings_cards"]
        cards = self.project.board.settings_cards(list_id, LIVE).cards
        for card in cards:
            if card.id in old_ids and not card.closed:
                self.client.archive_card(card.id)
        for phase in boardconfig.PHASES:
            title = boardconfig.TITLES[phase]
            source = OLD_REVIEW if phase == "review" else OLD_IMPL
            self.seed_card(list_id, title, self.journal["ticks"][source])

    def seed_card(self, list_id: str, title: str, ticks: dict[str, str]) -> None:
        def matches() -> list[Card]:
            cards = self.project.board.settings_cards(list_id, LIVE).cards
            effective = _effective_names(self.project, cards)
            return [c for c in cards if effective.get(c.id, c.name) == title and not c.closed]

        cards = matches()
        if len(cards) > 1:
            raise KankanError(Status.NEEDS_ACTION, messages.MIGRATE_SETTING_DUPLICATE.format(title=title))
        card = cards[0] if cards else self.client._write_once(
            lambda: self.client.create_card(list_id, title, messages.SETTINGS_HELP, pos="bottom"),
            lambda: next(iter(matches()), None))
        for harness, agent_type in ticks.items():
            checklist = next((c for c in card.checklists if c.name == harness), None)
            if checklist is None:
                checklist = self.client.create_checklist(card.id, harness)
            item = next((i for i in checklist.items if i.name == agent_type), None)
            if item is None:
                self.client.create_check_item(checklist.id, agent_type, True, card_id=card.id)
            elif item.state != "complete":
                self.client.set_check_item(card.id, item.id, True)

    def cleanup(self) -> None:
        snap = self.snapshot()
        for list_id in self.seat_lists():
            current = snap.lists.get(list_id)
            if current is not None and not current.closed:
                remaining = _cards_in(snap, list_id)
                if remaining:
                    raise KankanError(Status.NEEDS_ACTION, messages.MIGRATE_LIST_NOT_EMPTY.format(
                        name=current.name, cards=", ".join(card.short for card in remaining)))
                self.client.archive_list(list_id)
        self.remove_seat_worktrees()
        self.convert_records(snap)
        self.carry_properties()
        self.move_blocked_worktrees()
        hook = init.install_hook(self.paths)
        if hook:
            self.say(hook)
        gitutil.run(self.paths.repo, ["config", "kankan.integrationBranch", self.cfg.integration_branch])
        init.add_excludes(self.paths)
        help_updated = settings_setup.ensure_instructions_card(self.project, write=True)
        if help_updated:
            self.say(help_updated)
        old_refs = {ref: oid for ref, (oid, _, _) in self.refs.list_raw(SEAT_PREFIX).items()}
        if old_refs:
            error = self.refs.delete_exact(old_refs)
            if error is not None:
                raise KankanError(Status.NEEDS_RECONCILIATION, error)
        if self.paths.seats_dir.exists():
            shutil.rmtree(self.paths.seats_dir)
        for name in OBSOLETE_FILES:
            (self.paths.kankan_dir / name).unlink(missing_ok=True)
        # mark(6) saves the complete schema-2 configuration and the step together.
        self.raw = None

    def remove_seat_worktrees(self) -> None:
        for name in sorted(self.seat_names()):
            path = self.paths.seat_worktree(name)
            if not path.exists() and not path.is_symlink():
                continue
            if not worktrees.registered_linked(self.paths.repo, path):
                raise KankanError(Status.NEEDS_ACTION, messages.INSTANCE_WORKTREE_UNREGISTERED.format(path=path))
            result = gitutil.run(self.paths.repo, ["worktree", "remove", str(path)], check=False)
            if result.returncode:
                raise KankanError(Status.NEEDS_ACTION, messages.MIGRATE_WORKTREE_DIRTY.format(path=path),
                                  {"worktree": str(path), "git": result.stderr.strip()})

    def convert_records(self, snap: Snapshot) -> None:
        by_list = {ident: stage for stage, ident in self.cfg.lists.items() if stage not in ("kankan", "done")}
        branches = {Path(entry["worktree"]): entry.get("branch") for entry in worktrees.worktree_list(self.paths.repo)}
        ops: list[Op] = []
        for ref, previous in _records(self.refs).items():
            meta = previous.meta
            if meta["schema"] != 1:
                continue
            card = snap.cards.get(ref[len(CARD_PREFIX):])
            stage = by_list.get(card.list_id) if card else None
            if card is None or stage is None or card.closed:
                ops.append(Delete(ref, previous.oid))
                continue
            record = self.convert(card, stage, meta, branch=meta.get("branch"))
            if stage == "blocked" and record.block is None and record.branch:
                # v1 relied on the worktree alone. v2 also needs the marker to recover a resolve after its removal.
                blocked = self.paths.blocked_worktree(validate_short_link(card.short)).resolve()
                if branches.get(blocked) == f"refs/heads/{record.branch}" and (blocked / ".git").is_file():
                    record.block = {"comment": None, "merge": True, "phase": "integration"}
            ops.append(Update(ref, self.refs.write_blob(record.to_dict()), previous.oid))
        if ops and not self.refs.transaction(ops):
            raise KankanError(Status.NEEDS_RECONCILIATION, messages.MIGRATE_CARD_CHANGED.format(card=CARD_PREFIX))

    def carry_properties(self) -> None:
        tune.ensure_structure(self.paths.repo)
        folder = self.paths.repo / tune.TUNE_DIR
        committed, local = folder / tune.COMMITTED_FILE, folder / tune.LOCAL_FILE
        for setting in tune.SETTINGS:
            name = setting.key
            if name not in self.old or any(tune.file_value(path, name) is not None for path in (local, committed)):
                continue
            value = self.old[name]
            if value is None:
                continue  # these unset v1 settings have their equivalent v2 defaults
            if isinstance(value, bool):
                value = "yes" if value else "no"
            elif isinstance(value, list):
                value = ", ".join(value)
            elif setting.kind == "list_prefix":
                value = str(value).strip()  # version 1 kept the space; version 2 adds it
            target = local if name in ("project_name", "worktree_root") else committed
            tune.write_value(target, name, str(value))

    def move_blocked_worktrees(self) -> None:
        new = config.discover(self.paths.repo)
        if new.worktree_root.resolve() == self.paths.worktree_root.resolve():
            return
        registered = {Path(entry["worktree"]) for entry in worktrees.worktree_list(self.paths.repo)}
        for path in sorted(registered):
            if path.parent != self.paths.worktree_root.resolve() or not path.name.startswith("blocked-"):
                continue
            validate_short_link(path.name.removeprefix("blocked-"))
            target = new.worktree_root / path.name
            if target.exists() or target.is_symlink():
                raise KankanError(Status.NEEDS_ACTION, messages.MIGRATE_BLOCKED_WORKTREE.format(
                    source=path, target=target, detail=messages.MIGRATE_WORKTREE_TARGET_EXISTS))
            target.parent.mkdir(parents=True, exist_ok=True)
            result = gitutil.run(self.paths.repo, ["worktree", "move", str(path), str(target)], check=False)
            if result.returncode:
                raise KankanError(Status.NEEDS_ACTION, messages.MIGRATE_BLOCKED_WORKTREE.format(
                    source=path, target=target, detail=result.stderr.strip()))

    def finish_board(self) -> None:
        desc = self.project.board.snapshot(LIVE).desc
        if _version(self.cfg, desc) == 1:
            block = registry_block(desc)
            assert block is not None
            self.client.set_board_desc(self.cfg.board_id, write_registry_block(desc, {**block, "board-version": "2"}))
            config.check_registry(self.cfg, self.project.board.snapshot(LIVE).desc)
        self.complete()

    def complete(self) -> None:
        for field in ("normalization", "lists", "list_positions", "labels", "card_plan", "old_settings_cards", "ticks"):
            self.journal.pop(field, None)
        self.mark(7)


def _ticks(card: Card, adapters: dict[str, Adapter]) -> dict[str, str]:
    ticks: dict[str, str] = {}
    for harness, adapter in adapters.items():
        checklists = [c for c in card.checklists if c.name == harness]
        if len(checklists) != 1:
            continue
        checked = [item.name for item in checklists[0].items if item.state == "complete"]
        if len(checked) != 1:
            continue
        model, sep, effort = checked[0].partition("·")
        if not sep:
            continue
        slug = model_catalog.resolve_alias(adapter, model.strip())
        chosen = next((agent_type for agent_type in model_catalog.offered_types(adapter)
                       if agent_type.model == slug and agent_type.effort == effort.strip()), None)
        if chosen is not None:
            ticks[harness] = chosen.name
    return ticks


def _journal(raw: Any) -> dict[str, Any]:
    if raw is None:
        return {"from": 1, "done": [], "cards": {}}
    if not isinstance(raw, dict) or raw.get("from") != 1 or not isinstance(raw.get("done"), list) \
            or raw["done"] != list(range(1, len(raw["done"]) + 1)) or len(raw["done"]) > 7 \
            or not isinstance(raw.get("cards"), dict):
        raise KankanError(Status.CONFIG_ERROR, messages.MIGRATE_JOURNAL)
    return raw


def _v1_paths(paths: Paths, raw: dict[str, Any]) -> Paths:
    for key in ("worktree_root", "project_name"):
        if raw.get(key) is not None and not isinstance(raw[key], str):
            raise KankanError(Status.CONFIG_ERROR, messages.CONFIG_FIELD_INVALID.format(field=key))
    seats = raw.get("seats", {})
    if not isinstance(seats, dict) or any(not isinstance(seat, dict) for seat in seats.values()):
        raise KankanError(Status.CONFIG_ERROR, messages.CONFIG_FIELD_INVALID.format(field="seats"))
    return Paths.discover(paths.repo, raw=raw)


def migrate(cwd: str | Path, *, prompt: init.Prompt = input, say: init.Say = init._say, interactive: bool = True,
            tmux: Tmux | None = None) -> bool:
    """Return whether migration changed the board. A rerun resumes from the local journal."""
    paths = Paths.discover(cwd, raw={})
    # Adapter discovery can call a harness. Do that outside the project lock and only before ticks are saved.
    adapters: dict[str, Adapter] = {}
    try:
        config.load_config(paths)
    except BoardVersionError as err:
        if err.board_version == 1:
            raw = config.read_v1(paths)
            if "ticks" not in _journal(raw.get("migration")):
                for harness in adapter_types(paths.repo):
                    model_catalog.refresh(paths.repo, harness)
                    adapters[harness] = load_adapter(paths.repo, harness)
        else:
            raise
    with project_lock(paths):
        return _migrate_locked(paths, adapters, init._Asker(prompt, interactive), say, tmux or Tmux())


def _migrate_locked(paths: Paths, adapters: dict[str, Adapter], ask: init._Asker, say: init.Say, tmux: Tmux) -> bool:
    raw = None
    try:
        cfg = config.load_config(paths)
    except BoardVersionError as err:
        if err.board_version != 1:
            raise
        raw = config.read_v1(paths)
        paths = _v1_paths(paths, raw)
        cfg = Config.v1_binding(raw)
    timeout = config.v1_trello_timeout(raw) if raw is not None else tune.Settings.load(paths.repo).get("trello_timeout")
    key, token = config.load_credentials(cfg)
    client = TrelloClient(key, token, base_url=cfg.trello_base_url, timeout=timeout)
    board = BoardReader(paths.kankan_dir, client, cfg.board_id)
    client.on_write = board.on_write
    store = RefStore(paths.repo, cfg.integration_branch, schema=2)
    project = Project(paths, cfg, paths.repo, store, client, board)
    entry = raw.get("migration") if raw is not None else cfg.migration or None
    migration = Migration(project, raw, _journal(entry), ask, say, tmux)
    done = migration.journal["done"]
    if _version(cfg, board.snapshot(LIVE).desc) == BOARD_VERSION:
        if raw is None and 6 in done and 7 not in done:
            migration.complete()  # a successful board write may have lost its response
        return False
    if raw is None and (6 not in done or 7 in done):
        raise KankanError(Status.NEEDS_ACTION, messages.MIGRATE_NO_V1)
    migration.gate()
    if 1 not in done:
        migration.mark(1)
    if 2 not in done:
        migration.lists()
        migration.mark(2)
    if raw is not None:
        cfg.lists = migration.journal["lists"]
        cfg.normalization = migration.journal["normalization"]
    if 3 not in done:
        migration.labels()
        migration.mark(3)
    if raw is not None:
        cfg.labels = migration.journal["labels"]
    if 4 not in done:
        migration.move_cards(adapters)
        migration.mark(4)
    if 5 not in done:
        migration.settings_cards()
        migration.mark(5)
    if 6 not in done:
        migration.cleanup()
        migration.mark(6)
    migration.finish_board()
    return True
