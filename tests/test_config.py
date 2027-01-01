"""The schema-2 project configuration and the registry block's board version (operations technical §2.4, §3; workflow
technical §4.5; agents technical §7.3)."""
import json
import multiprocessing
import time

import pytest

from kankan.config import Paths, atomic_write_json, project_lock, read_json, registry_block, write_registry_block
from kankan.errors import KankanError, Status
from kankan import auditlog, faults, messages, tune
from kankan.config import BOARD_VERSION, BoardVersionError, Config, check_registry, load_config
from tests.helpers import bind_project


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch):
    return bind_project(git_repo, fake_trello, monkeypatch)


def rewrite(project, **changes):
    """Rewrite ``config.json`` with ``changes`` (a value of None removes the key)."""
    path = project.paths.kankan_dir / "config.json"
    raw = {**json.loads(path.read_text()), **changes}
    path.write_text(json.dumps({key: value for key, value in raw.items() if value is not None}))


def refusal(project):
    with pytest.raises(KankanError) as err:
        load_config(project.paths)
    return err.value


def block(**fields):
    return write_registry_block("a board", {"registry-id": "reg", "host": "h", "clone": "/p", **fields})


def test_board_version_is_2():
    assert BOARD_VERSION == 2


@pytest.mark.parametrize("key", ["board_id", "board_short", "registry_id", "lists", "labels"])
def test_a_missing_required_key_is_named(project, key):
    rewrite(project, **{key: None})
    err = refusal(project)
    assert err.status == Status.CONFIG_ERROR
    assert err.message.endswith(messages.CONFIG_FIELD_MISSING.format(field=key))
    assert "__init__" not in err.message and "positional" not in err.message


def test_a_missing_optional_key_takes_its_default(project):
    rewrite(project, agents=None, user_branch=None, normalization=None)
    cfg = load_config(project.paths)
    assert (cfg.agents, cfg.user_branch, cfg.normalization) == ({}, "main", True)


def test_a_missing_list_or_label_is_named(project):
    rewrite(project, lists={key: value for key, value in project.cfg.lists.items() if key != "review"})
    assert "lists.review is missing" in refusal(project).message


def test_a_configuration_that_is_not_an_object_is_refused(project):
    (project.paths.kankan_dir / "config.json").write_text("[1]")
    err = refusal(project)
    assert err.status == Status.CONFIG_ERROR and not isinstance(err, BoardVersionError)


def test_a_configuration_of_another_version_names_the_board_version(project):
    rewrite(project, schema=3)
    err = refusal(project)
    assert isinstance(err, BoardVersionError) and err.status == Status.CONFIG_ERROR
    assert err.message == "the board was set up by a newer kankan (board version 3): upgrade kankan"
    assert err.board_version == 3
    assert err.data == {"board_version": err.board_version}


@pytest.mark.parametrize("schema", [0, -1, "2", True, 2.5])
def test_an_invalid_schema_is_not_a_board_version(project, schema):
    rewrite(project, schema=schema)
    err = refusal(project)
    assert err.status == Status.CONFIG_ERROR and not isinstance(err, BoardVersionError)


def test_list_names_is_gone():
    assert not hasattr(Config, "list_names")


# ---------------------------------------------------------------------- the registry block (workflow technical §4.5)

def test_check_registry_accepts_the_current_board_version(project):
    check_registry(project.cfg, block(**{"registry-id": project.cfg.registry_id, "board-version": "2"}))


@pytest.mark.parametrize("version, expected", [("3", 3), (" 3 ", 3), ("12", 12)])
def test_check_registry_reads_the_board_version(project, version, expected):
    with pytest.raises(BoardVersionError) as err:
        check_registry(project.cfg, block(**{"registry-id": project.cfg.registry_id, "board-version": version}))
    assert err.value.board_version == expected and err.value.status == Status.CONFIG_ERROR
    assert "upgrade kankan" in err.value.message


@pytest.mark.parametrize("version", ["two", "", "2.0", "-1", "v2"])
def test_check_registry_refuses_an_invalid_board_version(project, version):
    with pytest.raises(KankanError) as err:
        check_registry(project.cfg, block(**{"registry-id": project.cfg.registry_id, "board-version": version}))
    assert err.value.status == Status.CONFIG_ERROR and not isinstance(err.value, BoardVersionError)
    assert repr(version) in err.value.message


def test_check_registry_checks_the_binding_before_the_version(project):
    with pytest.raises(KankanError) as err:
        check_registry(project.cfg, block(**{"registry-id": "another", "board-version": "3"}))
    assert err.value.message == messages.REGISTRY_OTHER_CLONE and not isinstance(err.value, BoardVersionError)
    assert err.value.data == {"board_registry": "another"}
    for desc in ("", "no block here"):
        with pytest.raises(KankanError) as err:
            check_registry(project.cfg, desc)
        assert err.value.message == messages.REGISTRY_MISSING


def test_registry_block_roundtrip():
    desc = write_registry_block("Free text\n", {"registry-id": "abc", "host": "h", "path": "/p"})
    assert desc.startswith("Free text\n")
    assert registry_block(desc) == {"registry-id": "abc", "host": "h", "path": "/p"}
    again = write_registry_block(desc + "more\n", {"registry-id": "def", "host": "h", "path": "/p"})
    assert again.count("--- kankan-registry ---") == 1 and "more" in again and "Free text" in again
    assert registry_block(again)["registry-id"] == "def"
    assert registry_block("nothing") is None


def _hold_lock(repo, ready, release):
    paths = Paths.discover(repo)
    with project_lock(paths):
        ready.set()
        release.wait(10)


def test_project_lock_serializes(git_repo):
    paths = Paths.discover(git_repo)
    ctx = multiprocessing.get_context("fork")
    ready, release = ctx.Event(), ctx.Event()
    proc = ctx.Process(target=_hold_lock, args=(git_repo, ready, release))
    proc.start()
    ready.wait(10)
    with pytest.raises(KankanError):
        with project_lock(paths, timeout=0.3):
            pass
    start = time.monotonic()
    ctx_timer = __import__("threading").Timer(0.3, release.set)
    ctx_timer.start()
    with project_lock(paths, timeout=10):
        assert time.monotonic() - start >= 0.25
        with project_lock(paths):  # reentrant
            pass
    proc.join()
    assert (paths.kankan_dir / "project.lock").exists()


def test_atomic_write_json_no_partial(tmp_path, monkeypatch):
    target = tmp_path / "x.json"
    atomic_write_json(target, {"a": 1})
    monkeypatch.setenv("KANKAN_FAULT", "before_replace")
    with pytest.raises(faults.SimulatedCrash):
        atomic_write_json(target, {"a": 2})
    assert read_json(target, None) == {"a": 1}
    assert read_json(tmp_path / "none.json", {"d": 1}) == {"d": 1}


def test_auditlog_append(git_repo):
    paths = Paths.discover(git_repo)
    auditlog.append(paths, "seat_recovered", seat="claude-1")
    auditlog.append(paths, "x")
    lines = (paths.kankan_dir / "log.jsonl").read_text().splitlines()
    assert len(lines) == 2 and '"seat_recovered"' in lines[0]


def power_up_settings(root, value):
    (root / tune.TUNE_DIR).mkdir()
    (root / tune.TUNE_DIR / tune.LOCAL_FILE).write_text(f"fast_poll_power_up_id={value}\n")
    return tune.Settings.load(root)


def test_the_power_up_id_is_empty_by_default_and_local(tmp_path):
    settings = tune.Settings.load(tmp_path)
    assert settings.get("fast_poll_power_up_id") == "" and settings.problems() == []
    assert tune.BY_KEY["fast_poll_power_up_id"].local


@pytest.mark.parametrize("value", ["", "off", "5f0000000000000000000001", "my_power-up"])
def test_a_valid_power_up_id_is_taken(tmp_path, value):
    settings = power_up_settings(tmp_path, value)
    assert settings.get("fast_poll_power_up_id") == value and settings.problems() == []


@pytest.mark.parametrize("value", ["OFF", "Off", "two words", "a/b", "id!"])
def test_an_invalid_power_up_id_takes_the_default_and_is_reported(tmp_path, value):
    settings = power_up_settings(tmp_path, value)
    assert settings.get("fast_poll_power_up_id") == ""
    assert any("fast_poll_power_up_id" in problem and value in problem for problem in settings.problems())
