"""``kankan.tune`` settings (operations technical §2.5): the table, the two properties files, their sshd-like layout,
resolution and invalid values; and the folder structure (skills technical §3.4)."""
import os
import stat
from pathlib import Path

import pytest

from kankan.errors import KankanError, Status
from kankan import checklists, messages, skiprules, tune

COMMITTED = "config.properties"
LOCAL = "config.local.properties"
SKIP_DEFAULT = ("likelihood < possible and effects < serious and fix effort > small; "
                "likelihood < certain and effects < serious and fix effort > medium")


@pytest.fixture
def main(tmp_path):
    (tmp_path / "kankan.tune").mkdir()
    return tmp_path


_ticks = iter(range(10**9, 10**12, 10**6))


def put(main, name, text):
    """Write a properties file with a modification time of its own: two writes within one clock tick of the same
    size would otherwise look unchanged to the settings cache."""
    path = main / "kankan.tune" / name
    path.write_text(text)
    tick = next(_ticks)
    os.utime(path, ns=(tick, tick))


def read(main, name):
    return (main / "kankan.tune" / name).read_text()


def lines(main, name):
    return read(main, name).splitlines()


def by_key():
    return {setting.key: setting for setting in tune.SETTINGS}


# ------------------------------------------------------------------------------------------------ the table

def test_table_has_the_sections_in_order_and_one_workflow_key_per_fixed_item():
    sections = []
    for setting in tune.SETTINGS:
        if setting.section not in sections:
            sections.append(setting.section)
    assert sections == ["Workflow", "Tests", "Documents", "Board", "Integration", "Overlap", "Review", "Agents", "Usage",
                        "Login", "Board polling", "Alerts", "Attachments"]
    keys = [setting.key for setting in tune.SETTINGS]
    assert len(keys) == len(set(keys))
    workflow = [s for s in tune.SETTINGS if s.section == "Workflow"]
    assert [s.key for s in workflow] == ["workflow." + item.replace(" ", "-") for item in checklists.WORKFLOW_ITEMS]
    assert all(s.default == "no" and not s.local for s in workflow)
    setting = by_key()["workflow.skip-affected-files-check"]
    assert (setting.default, setting.local, setting.kind) == ("no", False, "bool")
    assert len(keys) == 17 + 51  # the 17 workflow defaults and the 51 other rows of the table


def test_table_defaults_and_local_markers_are_those_of_the_specification():
    table = by_key()
    expected = {"test_command": "", "test_timeout": "1800", "suite_warden": "yes",
                "suite_turn_folder": "~/.config/kankan/suitewarden", "suite_longest_turn_minutes": "120",
                "suite_short_wait_minutes": "5", "spec_dir": "aispecs", "plan_dir": "aiplans",
                "push_main": "no", "main_moved_retries": "5", "delete_card_branches": "no", "project_name": "",
                "worktree_root": "~/coding/.kankan", "session_prefix": "kk-", "idle_ready_minutes": "10",
                "idle_exit_minutes": "", "screen_blocked_minutes": "3", "ready_settle_seconds": "10",
                "start_failure_threshold": "3", "harness_ready_seconds": "30", "write_quiet_seconds": "20", "tail_lines": "30",
                "teamreview_timeout_minutes": "15", "inspector_enabled": "no", "partner_timeout_minutes": "20", "partner_max_parallel": "4",
                "login_poll_minutes": "2", "login_attempt_minutes": "15",
                "login_probe_seconds": "20", "poll_seconds": "60", "wait_poll_seconds": "20",
                "settings_poll_seconds": "20", "fast_poll_seconds": "3", "fast_window_seconds": "60",
                "fast_poll_power_up_id": "", "turbo_mode": "yes", "turbo_idle_minutes": "30", "trello_timeout": "5.0", "alert_min_interval_minutes": "5",
                "attachment_max_bytes": "26214400", "list_prefix": "kk:", "add_card_members": "no",
                "overlap_ignore": "", "overlap_small_bytes": "100", "skip_objections_when": SKIP_DEFAULT,
                "phase_check_command": "",

                "usage_limits": "claude: 80, codex: 80, devin: 80", "usage_reserve_short_minutes": "30",
                "usage_reserve_week_minutes": "60"}
    assert {key: table[key].default for key in expected} == expected
    assert table["doc_globs"].default == "*.md, *.txt, *.doc, *.docx, *.pdf, docs/**, aispecs/**, aiplans/**, aiknowledge/**"
    local = {s.key for s in tune.SETTINGS if s.local}
    assert local == {"suite_turn_folder", "push_main", "project_name", "worktree_root", "session_prefix", "idle_exit_minutes",
                     "screen_blocked_minutes", "ready_settle_seconds", "start_failure_threshold", "harness_ready_seconds",
                     "write_quiet_seconds", "tail_lines", "login_poll_minutes", "login_attempt_minutes", "login_probe_seconds",
                     "poll_seconds", "wait_poll_seconds", "settings_poll_seconds", "fast_poll_seconds", "fast_window_seconds",
                     "turbo_mode", "turbo_idle_minutes", "trello_timeout", "fast_poll_power_up_id",
                     "alert_min_interval_minutes", "usage_limits", "usage_reserve_short_minutes",
                     "usage_reserve_week_minutes"}
    assert all(s.description and s.values and "\n" not in s.description for s in tune.SETTINGS)


def test_defaults_resolve_to_typed_values_without_files(tmp_path):
    settings = tune.Settings.load(tmp_path)
    assert settings.problems() == []
    assert settings.get("test_command") == "" and settings.get("test_timeout") == 1800
    assert settings.get("doc_globs") == ["*.md", "*.txt", "*.doc", "*.docx", "*.pdf", "docs/**", "aispecs/**",
                                         "aiplans/**", "aiknowledge/**"]
    assert settings.get("overlap_ignore") == [] and settings.get("overlap_small_bytes") == 100
    assert settings.get("push_main") is False and settings.get("trello_timeout") == 5.0
    assert settings.get("idle_exit_minutes") is None and settings.get("session_prefix") == "kk-"
    assert settings.get("list_prefix") == "kk:"
    assert settings.get("worktree_root") == "~/coding/.kankan" and settings.get("project_name") == ""
    assert settings.workflow_default("skip review phase") is False
    assert settings.workflow_default("do not use claude for analysis") is False
    with pytest.raises(KeyError):
        settings.get("no_such_setting")


# ------------------------------------------------------------------------------------------------ reading

def test_values_are_everything_after_the_first_equals_trimmed_with_whole_line_comments(main):
    put(main, COMMITTED, "# a comment\n  # another\n\n  test_timeout =  90  \nspec_dir=docs/specs\n"
                         "test_command=echo a=b # not a comment\n")
    settings = tune.Settings.load(main)
    assert settings.get("test_timeout") == 90 and settings.get("spec_dir") == "docs/specs"
    assert settings.get("test_command") == "echo a=b # not a comment"
    assert settings.problems() == []


def test_test_command_preserves_backslashes_and_colons(main):
    command = r"pytest -k 'a\|b' && echo C:\tmp\new: done \\ \u00e9 \n"
    put(main, COMMITTED, f"test_command={command}\n")
    assert tune.Settings.load(main).get("test_command") == command.strip()
    # a value written by kankan comes back unchanged, and the file stays plain text
    tune.maintain_file(main / "kankan.tune" / COMMITTED, False)
    tune.write_value(main / "kankan.tune" / COMMITTED, "test_command", command)
    assert tune.Settings.load(main).get("test_command") == command.strip()
    assert f"test_command={command}" in read(main, COMMITTED).splitlines()


FORMER_WORKFLOW_KEYS = [
    ("skip focused tests", "workflow.skip-all-tests", "workflow.skip-focused-tests"),
    ("skip partner in implementation", "workflow.skip-strong-weak-collaboration-in-implementation",
     "workflow.skip-partner-in-implementation"),
]


@pytest.mark.parametrize(("item", "former", "new"), FORMER_WORKFLOW_KEYS)
def test_the_former_workflow_key_is_an_alias_of_the_new_one_and_reported(main, item, former, new):
    """strong-weak F§3, skip-focused-tests F§4 test 10: the former key applies when its file does not set the new one,
    and `problems()` asks to rename it, naming its line; the new key wins when both are set in a file."""
    put(main, COMMITTED, f"# a comment\n{former}=yes\n")
    settings = tune.Settings.load(main)
    assert settings.workflow_default(item) is True
    assert settings.workflow_default("skip full test suite and kankan verify") is False
    assert settings.problems() == [messages.TUNE_RENAMED_KEY.format(
        file=f"kankan.tune/{COMMITTED}", line=2, key=former, new=new)]
    put(main, COMMITTED, f"{former}=yes\n{new}=no\n")
    assert tune.Settings.load(main).workflow_default(item) is False
    put(main, COMMITTED, f"{new}=no\n")
    put(main, LOCAL, f"{former}=yes\n")  # a file's alias overrides the other file's value, like its new key would
    assert tune.Settings.load(main).workflow_default(item) is True
    put(main, COMMITTED, f"{former}=yes\n")
    put(main, LOCAL, f"{former}=no\n")
    settings = tune.Settings.load(main)
    assert settings.workflow_default(item) is False
    assert settings.problems() == [messages.TUNE_RENAMED_KEY.format(file=f"kankan.tune/{name}", line=1, key=former,
                                                                    new=new) for name in (COMMITTED, LOCAL)]


def test_the_partner_items_of_review_and_integration_are_workflow_defaults(main):
    """partner-tests F§3.1: one `skip partner in <phase>` item per partner phase, each with its own workflow key."""
    put(main, COMMITTED, "workflow.skip-partner-in-review=yes\n")
    settings = tune.Settings.load(main)
    assert settings.workflow_default("skip partner in review") is True
    assert settings.workflow_default("skip partner in integration") is False
    assert settings.workflow_default("skip partner in implementation") is False
    assert not settings.problems()
    tune.maintain_file(main / "kankan.tune" / COMMITTED, False)
    text = read(main, COMMITTED)
    assert "#workflow.skip-partner-in-integration=no" in text and "workflow.skip-partner-in-review=yes" in text


@pytest.mark.parametrize(("item", "former", "new"), FORMER_WORKFLOW_KEYS)
def test_maintain_keeps_a_former_key_line_and_documents_the_new_key(main, item, former, new):
    put(main, COMMITTED, f"{former}=yes\n")
    tune.maintain_file(main / "kankan.tune" / COMMITTED, False)
    text = read(main, COMMITTED)
    assert text.splitlines().count(f"{former}=yes") == 1 and f"#{new}=no" in text


def test_fast_window_default_and_explicit_overrides(main):
    assert tune.Settings.load(main).get("fast_window_seconds") == 60
    put(main, COMMITTED, "fast_window_seconds=30\n")
    assert tune.Settings.load(main).get("fast_window_seconds") == 30
    put(main, COMMITTED, "fast_window_seconds=0\n")
    assert tune.Settings.load(main).get("fast_window_seconds") == 0
    put(main, LOCAL, "fast_window_seconds=30\n")
    assert tune.Settings.load(main).get("fast_window_seconds") == 30
    put(main, COMMITTED, "fast_window_seconds=30\n")
    put(main, LOCAL, "fast_window_seconds=0\n")
    assert tune.Settings.load(main).get("fast_window_seconds") == 0


def test_local_overrides_committed_and_duplicate_key_reported(main):
    put(main, COMMITTED, "test_timeout=10\npoll_seconds=30\npoll_seconds=45\nspec_dir=a\n")
    put(main, LOCAL, "test_timeout=20\ntest_timeout=25\n")
    settings = tune.Settings.load(main)
    assert settings.get("test_timeout") == 25  # local file, its last line
    assert settings.get("poll_seconds") == 45 and settings.get("spec_dir") == "a"  # committed, the last line wins
    problems = settings.problems()
    assert len(problems) == 2
    assert "kankan.tune/config.properties" in problems[0] and "poll_seconds" in problems[0]
    assert "kankan.tune/config.local.properties" in problems[1] and "test_timeout" in problems[1]


def test_invalid_value_takes_default_and_is_reported(main):
    put(main, COMMITTED, "test_timeout=0\npoll_seconds=4\ntrello_timeout=-1\npush_main=maybe\n"
                         "workflow.skip-focused-tests=true\n"
                         "main_moved_retries=1.5\ntail_lines=abc\ndoc_globs=\nidle_exit_minutes=0\nattachment_max_bytes=-5\n"
                         "unknown_key=1\nthis line has no equals sign\nspec_dir=ok\n")
    put(main, LOCAL, "login_poll_minutes=\nready_settle_seconds=0\nalert_min_interval_minutes=0\n")
    settings = tune.Settings.load(main)
    assert settings.get("test_timeout") == 1800 and settings.get("poll_seconds") == 60
    assert settings.get("trello_timeout") == 5.0 and settings.get("push_main") is False
    assert settings.get("main_moved_retries") == 5 and settings.get("tail_lines") == 30
    assert settings.get("doc_globs")[0] == "*.md" and settings.get("idle_exit_minutes") is None
    assert settings.get("attachment_max_bytes") == 26214400
    assert settings.workflow_default("skip focused tests") is False  # an invalid workflow default is no
    assert settings.get("spec_dir") == "ok"
    assert settings.get("login_poll_minutes") == 2  # empty is not a number
    assert settings.get("ready_settle_seconds") == 0 and settings.get("alert_min_interval_minutes") == 0  # minimum 0
    text = "\n".join(settings.problems())
    for fragment in ("`test_timeout`", "`poll_seconds`", "`trello_timeout`", "`push_main`",
                     "`workflow.skip-focused-tests`",
                     "`main_moved_retries`", "`tail_lines`", "`doc_globs`", "`idle_exit_minutes`", "`attachment_max_bytes`",
                     "`login_poll_minutes`", "unknown_key", "line 12"):
        assert fragment in text, fragment
    assert "ready_settle_seconds" not in text and "alert_min_interval_minutes" not in text
    assert text.count("\n") + 1 == 13  # one problem each


def test_add_card_members_is_off_by_default_takes_yes_and_no_and_the_local_file_wins(main):
    setting = by_key()["add_card_members"]
    assert (setting.section, setting.default, setting.local, setting.kind) == ("Board", "no", False, "bool")
    assert tune.Settings.load(main).get("add_card_members") is False
    put(main, COMMITTED, "add_card_members=true\n")
    settings = tune.Settings.load(main)
    assert settings.get("add_card_members") is False
    assert len(settings.problems()) == 1 and "`add_card_members`" in settings.problems()[0]
    put(main, COMMITTED, "add_card_members=yes\n")
    assert tune.Settings.load(main).get("add_card_members") is True
    put(main, LOCAL, "add_card_members=no\n")
    assert tune.Settings.load(main).get("add_card_members") is False


def test_start_failure_threshold_defaults_to_3_and_is_at_least_1(main):
    """Assignment fallback T§6: an integer >= 1; 0 or a word is invalid and takes the default."""
    assert tune.Settings.load(main).get("start_failure_threshold") == 3
    for value in ("0", "x"):
        put(main, LOCAL, f"start_failure_threshold={value}\n")
        settings = tune.Settings.load(main)
        assert settings.get("start_failure_threshold") == 3
        assert "`start_failure_threshold`" in "\n".join(settings.problems())
    put(main, LOCAL, "start_failure_threshold=1\n")
    assert tune.Settings.load(main).get("start_failure_threshold") == 1


@pytest.mark.parametrize("key, default", [("partner_timeout_minutes", 20), ("partner_max_parallel", 4)])
def test_partner_settings_default_and_are_at_least_1(main, key, default):
    """strong-weak T§11: integers >= 1 in the committed file; 0 or a word is invalid and takes the default."""
    assert tune.Settings.load(main).get(key) == default
    for value in ("0", "x"):
        put(main, COMMITTED, f"{key}={value}\n")
        settings = tune.Settings.load(main)
        assert settings.get(key) == default
        assert f"`{key}`" in "\n".join(settings.problems())
    put(main, COMMITTED, f"{key}=1\n")
    assert tune.Settings.load(main).get(key) == 1


def test_list_prefix_is_stripped(main):
    """Whatever spaces surround the prefix, kankan reads it without them (it adds the one space itself)."""
    for raw, value in (("kk:", "kk:"), ("kk: ", "kk:"), ("  ai:   ", "ai:"), ("", "")):
        put(main, COMMITTED, f"list_prefix = {raw}\n")
        settings = tune.Settings.load(main)
        assert settings.get("list_prefix") == value and settings.problems() == []


@pytest.mark.parametrize("key, good, bad", [
    ("session_prefix", ["kk-", "ai-", "My_1-"], ["kk", "-", "k-k-", "k k-", "", "kk--"]),
    ("project_name", ["", "my-project_1"], ["my project", "a/b", "a.b"]),
    ("worktree_root", ["/srv/work", "~/coding/.kankan", "~/x"], ["", "relative/dir", "~other/x", "."]),
])
def test_invalid_session_prefix_project_name_and_worktree_root_are_config_error(main, key, good, bad):
    for value in good:
        put(main, LOCAL, f"{key}={value}\n")
        settings = tune.Settings.load(main)
        assert settings.get(key) == value and settings.problems() == []
    for value in bad:
        put(main, LOCAL, f"{key}={value}\n")
        settings = tune.Settings.load(main)
        with pytest.raises(KankanError) as error:
            settings.get(key)
        assert error.value.status == Status.CONFIG_ERROR and key in error.value.message
        assert any(f"`{key}`" in problem for problem in settings.problems())  # doctor and status still report it
        assert settings.get("test_timeout") == 1800  # the other keys still read
        with pytest.raises(KankanError):
            settings.require_valid()


def test_a_committed_invalid_name_is_overruled_by_a_valid_local_value(main):
    put(main, COMMITTED, "session_prefix=bad\nworktree_root=relative\n")
    put(main, LOCAL, "session_prefix=ok-\nworktree_root=/srv/ok\n")
    settings = tune.Settings.load(main)
    assert settings.get("session_prefix") == "ok-" and settings.get("worktree_root") == "/srv/ok"
    settings.require_valid()
    assert len(settings.problems()) == 2  # but both files are still reported


def test_worktree_root_inside_the_projects_kankan_directory_is_refused(main, monkeypatch):
    (main / ".git" / "kankan").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(main / ".git"))  # so that ``~/kankan`` is the project's directory
    for value in (f"{main}/.git/kankan", f"{main}/.git/kankan/trees", f"{main}/.git/x/../kankan", "~/kankan"):
        put(main, LOCAL, f"worktree_root={value}\n")
        with pytest.raises(KankanError) as error:
            tune.Settings.load(main).get("worktree_root")
        assert error.value.status == Status.CONFIG_ERROR, value
    put(main, LOCAL, f"worktree_root={main}/.git/kankan-trees\n")
    assert tune.Settings.load(main).get("worktree_root") == f"{main}/.git/kankan-trees"


@pytest.mark.parametrize("key", ["spec_dir", "plan_dir"])
def test_spec_dir_and_plan_dir_reject_absolute_and_dotdot(main, key):
    for good in ("docs", "docs/specs", ".", "a..b/c", "aispecs/v0.2"):
        put(main, COMMITTED, f"{key}={good}\n")
        settings = tune.Settings.load(main)
        assert settings.get(key) == good and settings.problems() == [], good
    default = by_key()[key].default
    for bad in ("/abs/specs", "../outside", "docs/../../x", "a/..", "..", "~/x", ""):
        put(main, COMMITTED, f"{key}={bad}\n")
        settings = tune.Settings.load(main)
        assert settings.get(key) == default, bad
        assert len(settings.problems()) == 1, bad


def test_settings_are_cached_by_modification_and_follow_a_saved_edit(main):
    put(main, COMMITTED, "test_timeout=10\n")
    first = tune.Settings.load(main)
    assert tune.Settings.load(main) is first  # unchanged files: the same object
    put(main, COMMITTED, "test_timeout=11\n")  # same size, possibly the same mtime tick
    os.utime(main / "kankan.tune" / COMMITTED, ns=(1, 1))
    assert tune.Settings.load(main).get("test_timeout") == 11
    again = tune.Settings.load(main)
    put(main, LOCAL, "test_timeout=12\n")  # the local file appears
    assert tune.Settings.load(main) is not again and tune.Settings.load(main).get("test_timeout") == 12
    (main / "kankan.tune" / LOCAL).unlink()
    assert tune.Settings.load(main).get("test_timeout") == 11


# ------------------------------------------------------------------------------------------------ the files

def sections_of(text):
    return [line for line in text.splitlines() if line.startswith("# === ")]


def test_maintain_creates_a_complete_commented_out_file(main):
    path = main / "kankan.tune" / COMMITTED
    added = tune.maintain_file(path, local=False)
    text = path.read_text()
    assert sections_of(text) == [f"# === {name} ===" for name in [
        "Workflow", "Tests", "Documents", "Board", "Integration", "Overlap", "Review", "Agents", "Usage", "Login",
        "Board polling", "Alerts", "Attachments"]]
    assert text.endswith("\n") and "\r" not in text
    for setting in tune.SETTINGS:
        default_line = f"#{setting.key}={setting.default}"
        assert text.splitlines().count(default_line) == 1
        description = text.splitlines()[text.splitlines().index(default_line) - 1]
        assert description.startswith("# ") and description.endswith(setting.description + (
            " (usually set in config.local.properties)" if setting.local else ""))
    assert "#test_timeout=1800" in text and "#test_command=" in text.splitlines()
    assert all(line in text for line in added) and "#test_timeout=1800" in added
    # every key is commented out: nothing is set
    assert tune.Settings.load(main).problems() == []
    assert not [line for line in text.splitlines() if line.strip() and not line.startswith("#")]
    # a key's block is: description, default line, then (when set) the value line
    index = text.splitlines().index("#test_timeout=1800")
    assert text.splitlines()[index - 1].startswith("# ")
    # the layout is stable
    assert tune.maintain_file(path, local=False) == [] and path.read_text() == text


def test_local_file_has_its_own_header_and_the_same_keys(main):
    committed, local = main / "kankan.tune" / COMMITTED, main / "kankan.tune" / LOCAL
    tune.maintain_file(committed, False)
    tune.maintain_file(local, True)
    assert committed.read_text().splitlines()[0] != local.read_text().splitlines()[0]
    assert [l for l in committed.read_text().splitlines() if l.startswith("#") and "=" in l and not l.startswith("# ")] == [
        l for l in local.read_text().splitlines() if l.startswith("#") and "=" in l and not l.startswith("# ")]


def test_maintain_adds_new_key_in_section_and_keeps_user_lines(main):
    path = main / "kankan.tune" / COMMITTED
    tune.maintain_file(path, False)
    # an older kankan file: it lacks main_moved_retries; the user wrote lines of their own
    text = path.read_text().splitlines(keepends=True)
    index = next(i for i, l in enumerate(text) if l == "#main_moved_retries=5\n")
    del text[index - 1:index + 1]
    with_user = []
    for line in text:
        with_user.append(line)
        if line == "#test_timeout=1800\n":
            with_user.append("test_timeout=60\n")
        if line == "# === Integration ===\n":
            with_user.append("# my own note on the integration keys\n")
    with_user += ["\n", "# trailing note by the user\n", "something_else=1\n", "main_moved_retries=7\n"]
    path.write_text("".join(with_user))
    before = path.read_text().splitlines()
    added = tune.maintain_file(path, False)
    after = path.read_text().splitlines()
    assert "#main_moved_retries=5" in added and len(added) == 2
    # the user's lines are all still there, in the same relative order; only the two new lines appeared
    assert [l for l in after if l.strip() and l not in added] == [l for l in before if l.strip()]
    new_index = after.index("#main_moved_retries=5")
    section = after.index("# === Integration ===")
    next_section = after.index("# === Agents ===")
    assert section < new_index < next_section  # in its own section
    assert after[after.index("#test_timeout=1800") + 1] == "test_timeout=60"
    assert tune.Settings.load(main).get("main_moved_retries") == 7  # the user's value line still counts
    assert tune.maintain_file(path, False) == []


def test_changed_default_line_rewritten(main):
    path = main / "kankan.tune" / COMMITTED
    tune.maintain_file(path, False)
    text = path.read_text().replace("#test_timeout=1800\n", "#test_timeout=600\ntest_timeout=60\n")
    text = text.replace("#poll_seconds=60", "#poll_seconds=15")  # (a local key, here in the committed file)
    path.write_text(text)
    added = tune.maintain_file(path, False)
    assert added == ["#test_timeout=1800", "#poll_seconds=60"]
    after = path.read_text()
    assert "#test_timeout=1800\ntest_timeout=60\n" in after  # the value line is untouched
    assert "#test_timeout=600" not in after and "#poll_seconds=15" not in after
    assert path.read_text().count("\n") == text.count("\n")


def test_maintain_keeps_line_endings_and_a_missing_final_newline_and_reports_without_writing(main):
    path = main / "kankan.tune" / COMMITTED
    path.write_bytes(b"# === Tests ===\r\ntest_command=make test\r\n# user note")
    preview = tune.maintain_file(path, False, write=False)
    assert path.read_bytes() == b"# === Tests ===\r\ntest_command=make test\r\n# user note"  # report only
    assert "#test_timeout=1800" in preview and "# === Workflow ===" in preview
    added = tune.maintain_file(path, False)
    assert added == preview
    data = path.read_bytes()
    assert data.startswith(b"# === Workflow ===\r\n")  # a section the file lacks goes where the table puts it
    assert b"# === Tests ===\r\ntest_command=make test\r\n# user note\r\n" in data  # the user's lines stay together
    assert b"\n" not in data.replace(b"\r\n", b"")
    assert tune.Settings.load(main).get("test_command") == "make test"
    assert tune.maintain_file(path, False) == []


def test_maintain_writes_with_the_normal_umask_and_keeps_an_existing_mode(main):
    path = main / "kankan.tune" / COMMITTED
    old = os.umask(0o022)
    try:
        tune.maintain_file(path, False)
    finally:
        os.umask(old)
    assert stat.S_IMODE(path.stat().st_mode) == 0o644  # readable by the team that clones the repository
    path.chmod(0o664)
    tune.write_value(path, "test_timeout", "5")
    assert stat.S_IMODE(path.stat().st_mode) == 0o664


def test_maintain_creates_the_folder_when_missing(tmp_path):
    path = tmp_path / "kankan.tune" / LOCAL
    assert tune.maintain_file(path, True)
    assert path.is_file()


def test_write_value_goes_right_after_the_default_line_replacing_the_one_there(main):
    path = main / "kankan.tune" / COMMITTED
    tune.maintain_file(path, False)
    tune.write_value(path, "test_timeout", "90")
    out = lines(main, COMMITTED)
    assert out[out.index("#test_timeout=1800") + 1] == "test_timeout=90"
    tune.write_value(path, "test_timeout", "120")
    out = lines(main, COMMITTED)
    assert out[out.index("#test_timeout=1800") + 1] == "test_timeout=120" and out.count("test_timeout=90") == 0
    assert [l for l in out if l.startswith("test_timeout")] == ["test_timeout=120"]
    assert tune.Settings.load(main).get("test_timeout") == 120
    tune.write_value(path, "workflow.skip-review-phase", "yes")
    tune.write_value(path, "test_command", "")  # an empty value is a value
    assert tune.Settings.load(main).workflow_default("skip review phase") is True
    assert "test_command=" in lines(main, COMMITTED)


def test_write_value_replaces_a_value_line_elsewhere_and_duplicates(main):
    path = main / "kankan.tune" / COMMITTED
    tune.maintain_file(path, False)
    path.write_text(path.read_text() + "test_timeout=1\ntest_timeout=2\n")
    tune.write_value(path, "test_timeout", "3")
    assert tune.Settings.load(main).get("test_timeout") == 3
    out = lines(main, COMMITTED)
    assert [l for l in out if l.startswith("test_timeout")] == ["test_timeout=3"]
    assert out[out.index("#test_timeout=1800") + 1] == "test_timeout=3"
    assert tune.Settings.load(main).problems() == []


def test_write_value_on_a_file_without_the_key_documentation_adds_it_and_refuses_bad_input(main):
    path = main / "kankan.tune" / COMMITTED
    path.write_text("# mine\ntest_timeout=5\n")
    tune.write_value(path, "doc_globs", "*.md, docs/**")
    out = lines(main, COMMITTED)
    assert out[:2] == ["# mine", "test_timeout=5"]
    assert out[out.index("#doc_globs=" + by_key()["doc_globs"].default) + 1] == "doc_globs=*.md, docs/**"
    with pytest.raises(ValueError):
        tune.write_value(path, "unknown_key", "1")
    with pytest.raises(ValueError):
        tune.write_value(path, "test_command", "one\ntwo")
    created = main / "kankan.tune" / "new.properties"  # a missing file is created
    tune.write_value(created, "tail_lines", "40")
    assert "tail_lines=40" in created.read_text().splitlines()


# ------------------------------------------------------------------------------------------------ the folder

SKILLS = ["kankan-workflow", "kankan-analysis", "kankan-implementation", "kankan-review", "kankan-integration",
          "kankan-teamreview", "kankan-partners"]


def test_ensure_structure_creates_gitignore_properties_and_all_readmes(main):
    folder = main / "kankan.tune"
    folder.rmdir()
    created = tune.ensure_structure(main)
    expected = ["readme.md", ".gitignore", COMMITTED, LOCAL, "skills-override/readme.md", "skills-extend/readme.md",
                *[f"{kind}/{skill}/readme.md" for kind in ("skills-override", "skills-extend") for skill in SKILLS]]
    assert sorted(created) == sorted(f"kankan.tune/{name}" for name in expected)
    for name in expected:
        assert (folder / name).is_file(), name
    assert (folder / ".gitignore").read_text() == "config.local.properties\n"
    assert not (folder / "agents.json").exists() and not (folder / "skills-override" / "SKILL.md").exists()
    assert tune.ensure_structure(main) == []  # nothing missing
    assert tune.Settings.load(main).problems() == []
    assert not [line for line in read(main, LOCAL).splitlines() if line.strip() and not line.startswith("#")]


def test_ensure_structure_never_rewrites_what_exists_except_properties_documentation(main):
    folder = main / "kankan.tune"
    (folder / "skills-override" / "kankan-review").mkdir(parents=True)
    (folder / "readme.md").write_text("mine\n")
    (folder / ".gitignore").write_text("other\n")
    (folder / "skills-override" / "kankan-review" / "readme.md").write_text("custom\n")
    (folder / COMMITTED).write_text("test_timeout=9\n")
    created = tune.ensure_structure(main)
    assert (folder / "readme.md").read_text() == "mine\n" and (folder / ".gitignore").read_text() == "other\n"
    assert (folder / "skills-override" / "kankan-review" / "readme.md").read_text() == "custom\n"
    assert read(main, COMMITTED).startswith("test_timeout=9\n") and "#test_timeout=1800" in read(main, COMMITTED)
    assert "kankan.tune/config.properties" in created and "kankan.tune/readme.md" not in created
    assert "kankan.tune/skills-override/kankan-review/readme.md" not in created
    assert tune.Settings.load(main).get("test_timeout") == 9


def test_ensure_structure_can_only_report(main):
    (main / "kankan.tune").rmdir()
    missing = tune.ensure_structure(main, write=False)
    assert "kankan.tune/readme.md" in missing and "kankan.tune/config.properties" in missing
    assert not (main / "kankan.tune").exists()


def test_readme_texts_name_their_skill_the_file_to_create_and_what_it_covers():
    top = tune.readme_text("tune")
    for fragment in ("skills-override", "skills-extend", "replaces", "appended", "config.properties",
                     "config.local.properties"):
        assert fragment in top, fragment
    for skill in SKILLS:
        for kind, verb in (("skills-override", "replace"), ("skills-extend", "append")):
            text = tune.readme_text(kind, skill)
            assert skill in text and "SKILL.md" in text and verb in text
            assert tune.skill_covers(skill) in text  # from the skill's description (skills technical §3.4)
    assert "replace" in tune.readme_text("skills-override") and "append" in tune.readme_text("skills-extend")
    assert tune.SKILLS == tuple(SKILLS)
    with pytest.raises(ValueError):
        tune.readme_text("other")
    with pytest.raises(ValueError):
        tune.readme_text("skills-override", "kankan-unknown")


@pytest.mark.parametrize("invalid", ["-1", "abc"])
def test_overlap_tune_values(tmp_path, invalid):
    directory = tmp_path / "kankan.tune"
    directory.mkdir()
    (directory / "config.properties").write_text(f"overlap_small_bytes={invalid}\noverlap_ignore=docs/**, *.lock\n")
    settings = tune.Settings.load(tmp_path)
    assert settings.get("overlap_small_bytes") == 100
    assert settings.get("overlap_ignore") == ["docs/**", "*.lock"]
    assert any("overlap_small_bytes" in problem and invalid in problem for problem in settings.problems())


def test_skip_rules_setting_is_a_review_row_parsed_into_rules(main):
    """review-skip T§3: the row, its default and the parsed value."""
    setting = by_key()["skip_objections_when"]
    assert (setting.section, setting.default, setting.local, setting.kind) == ("Review", SKIP_DEFAULT, False,
                                                                             "skip_rules")
    assert setting.values == ("rules separated by `;`, each one or more conditions joined by `and`; "
                              "empty: skip none")
    assert setting.description == ("Rules on the likelihood, effects and fix effort of a review objection: the "
                                   "implementer skips the objections that meet one.")
    assert tune.Settings.load(main).get("skip_objections_when") == skiprules.parse(SKIP_DEFAULT)
    put(main, COMMITTED, "skip_objections_when=effects<=moderate and fix effort=large\n")
    settings = tune.Settings.load(main)
    assert [rule.text for rule in settings.get("skip_objections_when")] == [
        "effects <= moderate and fix effort = large"]
    assert settings.problems() == []
    put(main, COMMITTED, "skip_objections_when=\n")
    settings = tune.Settings.load(main)
    assert settings.get("skip_objections_when") == [] and settings.problems() == []


@pytest.mark.parametrize("invalid", [
    "severity = minor", "effects ~ minor", "effects = small", "effects = minor;; effects = moderate",
    "effects = minor;", "effects <", "likelihood < very unlikely", "effects < moderate and effects > minor"])
@pytest.mark.parametrize("name", [COMMITTED, LOCAL])
def test_invalid_skip_rules_take_the_default_and_are_reported(main, name, invalid):
    """review-skip F§8 test 3: also an invalid local value over a valid committed one."""
    put(main, COMMITTED, "skip_objections_when=effects = minor\n")
    put(main, name, f"skip_objections_when={invalid}\n")
    settings = tune.Settings.load(main)
    assert settings.get("skip_objections_when") == skiprules.parse(SKIP_DEFAULT)
    [problem] = settings.problems()
    assert "skip_objections_when" in problem and invalid in problem and name in problem


def test_empty_overlap_ignore_is_valid(tmp_path):
    main = tmp_path / "kankan.tune"
    tune.write_value(main / COMMITTED, "overlap_ignore", "docs/**")
    tune.write_value(main / LOCAL, "overlap_ignore", "")
    settings = tune.Settings.load(tmp_path)
    assert settings.get("overlap_ignore") == []
    assert settings.problems() == []


@pytest.mark.parametrize("value", ["/data/exchange/kankan-suite", "~/.config/kankan/suitewarden", "/a//b/", "~/"])
def test_user_path_accepts_full_and_home_paths_as_written(main, value):
    put(main, COMMITTED, f"suite_turn_folder={value}\n")
    settings = tune.Settings.load(main)
    assert settings.get("suite_turn_folder") == value and settings.problems() == []


@pytest.mark.parametrize("value", ["", "relative/path", "~", "~user/x", "/a/../b", "~/..", "./x"])
def test_user_path_rejects_other_values_and_takes_the_default(main, value):
    put(main, COMMITTED, f"suite_turn_folder={value}\n")
    settings = tune.Settings.load(main)
    assert settings.get("suite_turn_folder") == "~/.config/kankan/suitewarden"
    assert any("`suite_turn_folder`" in problem for problem in settings.problems())
    assert settings.source("suite_turn_folder") is None


def test_source_names_the_file_in_force(main):
    settings = tune.Settings.load(main)
    assert settings.source("suite_warden") is None
    put(main, COMMITTED, "suite_warden=yes\nsuite_turn_folder=/shared\n")
    settings = tune.Settings.load(main)
    assert settings.source("suite_warden") == "kankan.tune/config.properties"
    assert settings.source("suite_turn_folder") == "kankan.tune/config.properties"
    put(main, LOCAL, "suite_turn_folder=/mine\n")
    settings = tune.Settings.load(main)
    assert settings.get("suite_turn_folder") == "/mine"
    assert settings.source("suite_turn_folder") == "kankan.tune/config.local.properties"
    assert settings.source("suite_warden") == "kankan.tune/config.properties"
    put(main, LOCAL, "suite_turn_folder=nowhere\n")  # the invalid local value wins: the default is in force
    assert tune.Settings.load(main).source("suite_turn_folder") is None


def test_phase_check_command_is_a_shared_shell_command_of_the_tests_section(main):
    """branch-check T§2: after ``release_prepare_command``, empty by default, not local, read from the file in force."""
    setting = by_key()["phase_check_command"]
    assert (setting.section, setting.default, setting.local, setting.values) == ("Tests", "", False,
                                                                                "shell command; empty: none")
    keys = [s.key for s in tune.SETTINGS]
    assert keys.index("phase_check_command") == keys.index("release_prepare_command") + 1
    assert "end of every phase" in setting.description
    put(main, COMMITTED, 'phase_check_command=python3 -I "$KANKAN_MAIN_CHECKOUT/kankan.tune/x.py"\n')
    assert tune.Settings.load(main).get("phase_check_command") == 'python3 -I "$KANKAN_MAIN_CHECKOUT/kankan.tune/x.py"'


@pytest.mark.parametrize("value,expected", [
    ("claude: 90, codex: 70", {"claude": 90, "codex": 70}),
    ("  claude :1 ,codex:100  ", {"claude": 1, "codex": 100}),
    ("", {}),
    ("unknown_harness-2: 5", {"unknown_harness-2": 5}),
])
def test_usage_limits_valid_values(main, value, expected):
    put(main, LOCAL, f"usage_limits={value}\n")
    settings = tune.Settings.load(main)
    assert settings.get("usage_limits") == expected and settings.problems() == []


@pytest.mark.parametrize("value", ["claude: 0", "claude: 101", "claude: 80, claude: 90", "claude", "claude:",
                                   ": 80", "claude: many", "claude: 80,", "claude: -5", "claude: 80.5", "a b: 80"])
def test_invalid_usage_limits_take_the_default_and_are_reported(main, value):
    put(main, LOCAL, f"usage_limits={value}\n")
    settings = tune.Settings.load(main)
    assert settings.get("usage_limits") == {"claude": 80, "codex": 80, "devin": 80}
    assert "`usage_limits`" in "\n".join(settings.problems())


def test_usage_reserve_minutes_accept_zero_and_take_the_default_below_it(main):
    put(main, LOCAL, "usage_reserve_short_minutes=0\nusage_reserve_week_minutes=-1\n")
    settings = tune.Settings.load(main)
    assert settings.get("usage_reserve_short_minutes") == 0 and settings.get("usage_reserve_week_minutes") == 60


def test_maintain_adds_the_usage_section_to_an_existing_file(main):
    path = main / "kankan.tune" / COMMITTED
    tune.maintain_file(path, local=False)
    text = path.read_text()
    start, end = text.index("# === Usage ==="), text.index("# === Login ===")
    path.write_text(text[:start] + text[end:])
    tune.maintain_file(path, local=False)
    after = path.read_text()
    assert sections_of(after) == sections_of(text)
    for line in ("#usage_limits=claude: 80, codex: 80, devin: 80", "#usage_reserve_short_minutes=30",
                 "#usage_reserve_week_minutes=60"):
        assert after.splitlines().count(line) == 1


def test_turbo_settings_defaults_order_and_overrides(main):
    """turbo-mode F§2, T§1: local non-strict settings right after fast_window_seconds."""
    keys = [s.key for s in tune.SETTINGS]
    fast_idx = keys.index("fast_window_seconds")
    assert keys[fast_idx + 1:fast_idx + 4] == ["turbo_mode", "turbo_idle_minutes", "trello_timeout"]
    mode, idle = by_key()["turbo_mode"], by_key()["turbo_idle_minutes"]
    assert (mode.section, mode.values, mode.default, mode.local, mode.kind) == (
        "Board polling", "yes, no", "yes", True, "bool")
    assert (idle.section, idle.values, idle.default, idle.local, idle.kind, idle.minimum) == (
        "Board polling", "minutes, >= 0; 0 turns inactivity pausing off", "30", True, "int", 0)
    assert "turbo_mode" not in tune.STRICT_KEYS and "turbo_idle_minutes" not in tune.STRICT_KEYS

    settings = tune.Settings.load(main)
    assert settings.get("turbo_mode") is True and settings.get("turbo_idle_minutes") == 30
    assert settings.source("turbo_mode") is None and settings.source("turbo_idle_minutes") is None
    assert settings.problems() == []

    put(main, COMMITTED, "turbo_mode=no\nturbo_idle_minutes=0\n")
    settings = tune.Settings.load(main)
    assert settings.get("turbo_mode") is False and settings.get("turbo_idle_minutes") == 0
    assert settings.source("turbo_mode") == "kankan.tune/config.properties"
    assert settings.source("turbo_idle_minutes") == "kankan.tune/config.properties"
    assert settings.problems() == []

    put(main, LOCAL, "turbo_mode=yes\nturbo_idle_minutes=15\n")
    settings = tune.Settings.load(main)
    assert settings.get("turbo_mode") is True and settings.get("turbo_idle_minutes") == 15
    assert settings.source("turbo_mode") == "kankan.tune/config.local.properties"
    assert settings.source("turbo_idle_minutes") == "kankan.tune/config.local.properties"
    assert settings.problems() == []


@pytest.mark.parametrize("key, value, default", [
    ("turbo_mode", "true", True),
    ("turbo_mode", "maybe", True),
    ("turbo_mode", "1", True),
    ("turbo_mode", "", True),
    ("turbo_idle_minutes", "-1", 30),
    ("turbo_idle_minutes", "1.5", 30),
    ("turbo_idle_minutes", "abc", 30),
    ("turbo_idle_minutes", "", 30),
])
def test_invalid_turbo_settings_fall_back_and_are_reported(main, key, value, default):
    """turbo-mode F§2, T§1: invalid values fall back to defaults and appear in problems()."""
    put(main, LOCAL, f"{key}={value}\n")
    settings = tune.Settings.load(main)
    assert settings.get(key) is default if isinstance(default, bool) else settings.get(key) == default
    assert settings.source(key) is None
    problems = settings.problems()
    assert len(problems) == 1 and f"`{key}`" in problems[0] and f"`{value}`" in problems[0]


def test_turbo_settings_rendered_in_config_files(main):
    """turbo-mode T§1: maintain_file inserts both keys with descriptions and defaults, matching repo config."""
    path = main / "kankan.tune" / COMMITTED
    tune.maintain_file(path, local=False)
    rendered = path.read_text().splitlines()
    for key, default in (("turbo_mode", "yes"), ("turbo_idle_minutes", "30")):
        default_line = f"#{key}={default}"
        idx = rendered.index(default_line)
        assert rendered[idx - 1] == f"# {messages.TUNE_DESCRIPTIONS[key]} {messages.TUNE_LOCAL_MARK}"
    assert rendered.index("#turbo_mode=yes") > rendered.index("#fast_window_seconds=60")
    assert rendered.index("#turbo_idle_minutes=30") > rendered.index("#turbo_mode=yes")
    assert rendered.index("#trello_timeout=5.0") > rendered.index("#turbo_idle_minutes=30")

    repo_config = Path(__file__).resolve().parent.parent / "kankan.tune" / COMMITTED
    repo_lines = repo_config.read_text().splitlines()
    for key, default in (("turbo_mode", "yes"), ("turbo_idle_minutes", "30")):
        default_line = f"#{key}={default}"
        idx = repo_lines.index(default_line)
        assert repo_lines[idx - 1] == f"# {messages.TUNE_DESCRIPTIONS[key]} {messages.TUNE_LOCAL_MARK}"
    assert repo_lines.index("#fast_window_seconds=60") < repo_lines.index("#turbo_mode=yes")
    assert repo_lines.index("#turbo_mode=yes") < repo_lines.index("#turbo_idle_minutes=30")
    assert repo_lines.index("#turbo_idle_minutes=30") < repo_lines.index("#trello_timeout=5.0")
