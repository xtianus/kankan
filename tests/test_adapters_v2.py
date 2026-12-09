"""The v0.2 adapters (agents technical §2, §3.6, §5.4, §5.9; skills technical §9.1): the layers of overrides, the new keys,
the shipped defaults and the catalog cache of the versioned v2 cache directory."""
import json
import sys
from datetime import datetime, timezone
from importlib import resources
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from kankan.errors import KankanError, Status
from kankan import adapters, model_catalog
from kankan.adapters import adapter_types, classify, expand, load_adapter, parse_resume, tail

SCREENS = Path(__file__).parent / "fixtures" / "screens"
NOW = datetime(2026, 11, 8, 14, 0, tzinfo=timezone.utc)

RETIREMENT = """\
 GPT-5.6 Sol retires on December 23, 2026. Switch to GPT-6.2 Sol to continue working in Codex.

 › 1. Try new model
   2. Use existing model

 Press enter to confirm
"""


def project(tmp_path: Path, agents: object) -> Path:
    """A main checkout whose `kankan.tune/agents.json` holds ``agents``."""
    checkout = tmp_path / "proj"
    (checkout / "kankan.tune").mkdir(parents=True, exist_ok=True)
    (checkout / "kankan.tune" / "agents.json").write_text(json.dumps(agents))
    return checkout


def user_file(home: Path, agents: object) -> None:
    path = home / ".config" / "kankan" / "agents.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(agents))


@pytest.fixture
def shipped(isolated_home):
    """The shipped adapters alone: the isolated home's overrides (a no-op model check, a fake CLI version) are removed."""
    (isolated_home / ".config" / "kankan" / "agents.json").unlink()


def refused(checkout: Path | None = None, harness: str = "claude") -> str:
    """The message of the `config_error` that loading ``harness`` raises."""
    with pytest.raises(KankanError) as error:
        load_adapter(checkout, harness)
    assert error.value.status is Status.CONFIG_ERROR
    return error.value.message


# ---------------------------------------------------------------------- layers (§2.1)

def test_project_override_reads_kankan_tune_and_null_deletes_key(tmp_path):
    checkout = project(tmp_path, {"codex": {"ready": ["press any key"], "known": None, "status": None,
                                            "prompt_cache": {"lifetime_minutes": 45}}})
    adapter = load_adapter(checkout, "codex")
    assert adapter.ready == ["press any key"]  # replaced
    assert adapter.known == [] and adapter.status is None  # null deletes the key: the field takes its default
    assert adapter.prompt_cache["lifetime_minutes"] == 45 and adapter.prompt_cache["expiry"] == "estimated"  # merged
    assert adapter.new_conversation == "/new"  # untouched keys stay
    assert load_adapter(None, "codex").known and load_adapter(None, "codex").status is not None  # no project: the shipped value


def test_null_deletes_nested_keys_and_whole_harnesses(tmp_path):
    assert adapters._deep_merge({"a": {"b": 1, "c": 2}, "d": 3}, {"a": {"b": None}, "d": None, "e": None}) == {"a": {"c": 2}}
    assert adapters._deep_merge({"a": {"b": 1}}, {"a": {"x": {"y": None}}}) == {"a": {"b": 1, "x": {}}}
    checkout = project(tmp_path, {"codex": None})
    assert adapter_types(checkout) == ["claude"]
    assert "no adapter defined" in refused(checkout=checkout, harness="codex")


def test_the_user_file_applies_before_the_project_file(tmp_path, isolated_home):
    user_file(isolated_home, {"claude": {"ready": ["from user"], "working": ["user working"]}})
    checkout = project(tmp_path, {"claude": {"ready": ["from project"]}})
    adapter = load_adapter(checkout, "claude")
    assert adapter.ready == ["from project"] and adapter.working == ["user working"]
    assert load_adapter(None, "claude").ready == ["from user"]  # without a project, the user file alone
    assert adapters.sources(checkout) == [isolated_home / ".config" / "kankan" / "agents.json",
                                          checkout / "kankan.tune" / "agents.json"]


def test_v1_seeds_in_the_shared_user_file_are_ignored(isolated_home):
    """`~/.config/kankan/agents.json` is shared with v1, whose seed question writes seeds there."""
    user_file(isolated_home, {"claude": {"seed": {"implementation": {"model": "opus", "effort": "high"}}},
                              "codex": {"seed": {"review": {"model": "gpt-6.1-sol", "effort": "high"}}, "ready": ["x"]}})
    assert load_adapter(None, "claude").type == "claude"
    assert load_adapter(None, "codex").ready == ["x"]
    assert adapter_types(None) == ["claude", "codex"]


def test_models_override_replaces_the_list_and_stands_in_for_the_catalog(tmp_path):
    spec = {"gpt-9-sol": {"family": "gpt", "version": "9", "variant": "sol", "efforts": ["high", "low"]}}
    checkout = project(tmp_path, {"codex": {"models": spec}})
    adapter = load_adapter(checkout, "codex")
    assert list(adapter.models) == ["gpt-9-sol"]
    assert adapter.models["gpt-9-sol"] == {"family": "gpt", "version": "9", "variant": "sol", "display": "gpt 9 sol",
                                           "efforts": ["high", "low"]}
    assert model_catalog.refresh(checkout, "codex")["source"] == "override"  # no discovery runs


def test_reserved_and_underscore_keys(tmp_path):
    assert "_comment" not in adapter_types(None)
    with pytest.raises(KankanError) as error:
        adapter_types(project(tmp_path, {"All": {}}))
    assert error.value.status is Status.CONFIG_ERROR
    with pytest.raises(KankanError):
        load_adapter(None, "ALL")


def test_unreadable_override_files_are_config_errors(tmp_path):
    checkout = project(tmp_path, ["not", "an", "object"])
    assert "invalid adapter overrides" in refused(checkout=checkout)
    (checkout / "kankan.tune" / "agents.json").write_text("{broken")
    assert "invalid adapter overrides" in refused(checkout=checkout)
    (checkout / "kankan.tune" / "agents.json").write_text(json.dumps({"claude": "x"}))
    assert "must be an object" in refused(checkout=checkout)


# ---------------------------------------------------------------------- validation (§2.1)

def test_command_without_every_full_access_argument_is_a_config_error(tmp_path):
    assert "--dangerously-skip-permissions" in refused(checkout=project(tmp_path, {"claude": {"command": ["claude"]}}))
    ok = project(tmp_path, {"claude": {"command": ["claude", "--dangerously-skip-permissions", "--verbose"]}})
    assert load_adapter(ok, "claude").command[-1] == "--verbose"


def test_invalid_regular_expressions_fail_at_load_including_known_dialogs(tmp_path):
    for change in ({"ready": ["("]}, {"known": [{"name": "x", "patterns": ["("], "answer": ["1"]}]},
                   {"harness_prompt": ["[a"]}):
        assert "pattern" in refused(checkout=project(tmp_path, {"claude": change}))
    for known in ({"patterns": "x"}, {"patterns": [1]}, {"patterns": ["x"], "answer": "1"}, "x"):
        assert "known" in refused(checkout=project(tmp_path, {"claude": {"known": [known]}}))


def test_a_missing_required_key_is_a_config_error(tmp_path):
    assert "invalid adapter for claude" in refused(checkout=project(tmp_path, {"claude": {"ready": None}}))


@pytest.mark.parametrize("models, reason", [
    ({}, "nonempty object"),
    ({"claude-x-1": {"family": "x", "efforts": ["low"]}}, "version"),
    ({"claude-x-1": {"version": "1", "efforts": ["low"]}}, "family"),
    ({"opus": {"efforts": ["low"]}}, "family"),  # a v1 alias list: models need a family and a version
    ({"claude-x-1": {"family": "X", "version": "1", "efforts": ["low"]}}, "family"),
    ({"claude-x-1": {"family": "x1", "version": "1", "efforts": ["low"]}}, "family"),
    ({"claude-x-1": {"family": "x", "version": "5.x", "efforts": ["low"]}}, "version"),
    ({"claude-x-1": {"family": "x", "version": "5.", "efforts": ["low"]}}, "version"),
    ({"claude-x-1": {"family": "x", "version": "", "efforts": ["low"]}}, "version"),
    ({"claude-x-1": {"family": "x", "version": "1", "variant": "Sol", "efforts": ["low"]}}, "variant"),
    ({"claude-x-1": {"family": "x", "version": "1", "efforts": []}}, "efforts"),
    ({"claude-x-1": {"family": "x", "version": "1", "efforts": ["low", "low"]}}, "efforts"),
    ({"claude-x-1": {"family": "x", "version": "1", "efforts": ["Low"]}}, "efforts"),
    ({"claude-x-1": {"family": "x", "version": "1", "efforts": ["x-high"]}}, "efforts"),
    ({"claude-x-1": {"family": "x", "version": "1", "efforts": "low"}}, "efforts"),
    ({"claude-x-1": {"family": "x", "version": "1", "display": "two\nlines", "efforts": ["low"]}}, "display"),
    ({"claude-x-1": "low"}, "model"),
    ({"claude-x-1-1": {"family": "x", "version": "1.1", "efforts": ["low"]},
      "claude-x-11": {"family": "x", "version": "11", "efforts": ["low"]}}, "x11"),  # the same compact name twice
])
def test_invalid_models_are_refused_with_the_reason(tmp_path, models, reason):
    assert reason in refused(checkout=project(tmp_path, {"claude": {"models": models}}))


def test_harness_names_must_be_valid_type_prefixes(tmp_path):
    entry = json.loads(resources.files("kankan").joinpath("adapters_default.json").read_text())["claude"]
    assert "harness" in refused(checkout=project(tmp_path, {"my-agent": entry}), harness="my-agent")
    assert load_adapter(project(tmp_path, {"myagent": entry}), "myagent").type == "myagent"


def test_new_keys_are_validated(tmp_path):
    for change in ({"label_color": 5}, {"label_color": "Orange!"}, {"skills_dir": 5}, {"skills_dir": ["x"]},
                   {"teamreview": ["claude", "-p"]}, {"teamreview": ["claude", "{model}", "{effort}", "{bogus}"]},
                   {"teamreview": ["claude", "{model}", "{model}", "{effort}"]}, {"teamreview": "claude"},
                   {"teamreview": ["claude", "{model!r}", "{effort}"]}):
        assert refused(checkout=project(tmp_path, {"claude": change}))
    ok = load_adapter(project(tmp_path, {"claude": {"label_color": "blue_dark", "skills_dir": "~/x", "teamreview": []}}), "claude")
    assert (ok.label_color, ok.skills_dir, ok.teamreview) == ("blue_dark", "~/x", [])  # no template: not a teammate


# ---------------------------------------------------------------------- the shipped defaults

def test_shipped_defaults_are_versioned_and_carry_the_new_keys(shipped):
    data = json.loads(resources.files("kankan").joinpath("adapters_default.json").read_text())
    assert [key for key in data if not key.startswith("_")] == ["claude", "codex"]
    claude, codex = load_adapter(None, "claude"), load_adapter(None, "codex")
    assert (claude.label_color, codex.label_color) == ("orange", "green")
    assert (claude.skills_dir, codex.skills_dir) == ("~/.claude/skills", "~/.codex/skills")
    for adapter in (claude, codex):
        for slug, model in adapter.models.items():
            assert set(model) == {"family", "version", "variant", "display", "efforts"}, slug
            assert model["version"] and model["family"] and model["display"], slug
    assert "claude-opus-5-5" in claude.models and "claude-sonnet-4-6" in claude.models
    assert not {"fable", "opus", "sonnet", "haiku"} & set(claude.models)  # no unversioned alias is a model
    assert [claude.models[slug]["version"] for slug in claude.models if claude.models[slug]["family"] == "opus"] == ["5.5", "5", "4.8"]


def test_the_shipped_claude_models_use_the_exact_cli_slugs(shipped):
    claude = load_adapter(None, "claude")
    for slug, model in claude.models.items():
        assert slug == f"claude-{model['family']}-{model['version'].replace('.', '-')}"
    assert expand(claude.model_args, model="claude-opus-5-5") == ["--model", "claude-opus-5-5"]


def test_team_review_templates_are_pure_argument_lists(shipped):
    claude, codex = load_adapter(None, "claude"), load_adapter(None, "codex")
    assert expand(claude.teamreview, model="claude-opus-5-5", effort="max") == [
        "claude", "-p", "--no-session-persistence", "--model", "claude-opus-5-5", "--effort", "max", "--permission-mode", "plan",
        "--disallowedTools", "Edit,Write,NotebookEdit"]
    assert expand(codex.teamreview, model="gpt-6.1-sol", effort="high") == [
        "codex", "exec", "--ephemeral", "--sandbox", "read-only", "--skip-git-repo-check", "--color", "never", "--model",
        "gpt-6.1-sol", "-c", 'model_reasoning_effort="high"', "-"]
    for argv in (claude.teamreview, codex.teamreview):
        assert not {"<", ">", "|", "&&", ";", "<<", "2>&1"} & set(argv)  # the wrapper redirects the prompt, not a shell


def test_codex_retirement_notice_classified_as_known_and_model_check_disables_bundled_skills(shipped):
    codex = load_adapter(None, "codex")
    result = classify(codex, RETIREMENT)
    assert (result.state, result.pattern, result.answer) == ("known", "model_retirement", ["2"])
    assert classify(codex, RETIREMENT.replace("Use existing model", "Keep going")).state != "known"  # both texts are needed
    assert classify(codex, RETIREMENT.replace("retires on", "ends on")).state != "known"
    names = [dialog["name"] for dialog in codex.known]
    assert names == ["model_switch", "new_conversation_location", "model_retirement"]  # the v1 dialogs stay
    assert expand(codex.model_check, model="gpt-6.1-sol", effort="high") == [
        "codex", "exec", "--ephemeral", "--skip-git-repo-check", "-c", "skills.bundled.enabled=false", "--model", "gpt-6.1-sol",
        "-c", 'model_reasoning_effort="high"', "Reply OK"]
    claude = load_adapter(None, "claude")
    assert expand(claude.model_check, model="claude-opus-5-5", effort="high")[3:7] == ["--model", "claude-opus-5-5", "--effort", "high"]
    assert "--disable-slash-commands" in claude.model_check


@pytest.mark.parametrize("path", sorted(SCREENS.glob("*.txt")), ids=lambda p: p.stem)
def test_every_v1_screen_classifies_the_same_with_the_v2_adapters(path):
    state = path.stem.split("__")[0]
    harnesses = [name for name in ("claude", "codex") if name in path.stem] or ["claude", "codex"]
    for harness in harnesses:
        result = classify(load_adapter(None, harness), path.read_text(), 30, NOW, timezone.utc)
        assert result.state == state, (harness, result)


def test_catalog_refresh_writes_the_v2_cache_and_feeds_the_adapter(tmp_path, isolated_home):
    script = tmp_path / "catalog.py"
    script.write_text("import json\nprint(json.dumps({'models': [{'slug': 'gpt-9-sol', 'visibility': 'list', 'priority': 1, "
                      "'supported_reasoning_levels': ['low', 'high']}, {'slug': 'gpt-8-luna', 'visibility': 'list', 'priority': 2, "
                      "'supported_reasoning_levels': ['low']}]}))\n")
    checkout = project(tmp_path, {"codex": {"models_from": {"command": [sys.executable, str(script)],
                                                             "file": str(tmp_path / "absent")},
                                            "version_command": [sys.executable, "-c", "print('v1')"]}})
    assert "gpt-9-sol" not in load_adapter(checkout, "codex").models  # loading never runs discovery
    catalog = model_catalog.refresh(checkout, "codex")
    assert catalog["source"] == "command" and catalog["version"] == "v1"
    cache = isolated_home / ".cache" / "kankan" / "v2" / "codex-models.json"
    assert cache.is_file() and not (isolated_home / ".cache" / "kankan" / "codex-models.json").exists()
    assert json.loads(cache.read_text())["models"]["gpt-9-sol"]["family"] == "gpt"
    adapter = load_adapter(checkout, "codex")
    assert list(adapter.models) == ["gpt-9-sol", "gpt-8-luna"]
    assert adapter.models["gpt-8-luna"] == {"family": "gpt", "version": "8", "variant": "luna", "display": "gpt 8 luna",
                                            "efforts": ["low"]}
    assert [t.name for t in model_catalog.offered_types(adapter)] == ["codex-gpt9sol-high", "codex-gpt9sol-low", "codex-gpt8luna-low"]
    cache.write_text(cache.read_text().replace('"gpt"', '"GPT"'))  # a damaged cache falls back to the shipped list
    assert "gpt-6.1-sol" in load_adapter(checkout, "codex").models


def test_catalog_refresh_falls_back_to_the_file_then_the_shipped_list(tmp_path, isolated_home):
    absent = {"command": [sys.executable, "-c", "raise SystemExit(1)"], "file": str(tmp_path / "absent.json")}
    checkout = project(tmp_path, {"codex": {"models_from": absent, "version_command": [sys.executable, "-c", "print('v2')"]}})
    assert model_catalog.refresh(checkout, "codex", force=True)["source"] == "shipped"
    assert "gpt-6.1-sol" in model_catalog.cached("codex")["models"]  # type: ignore[index]
    fixture = Path(__file__).parent / "fixtures" / "models" / "codex-0.167.0.json"
    checkout = project(tmp_path, {"codex": {"models_from": {**absent, "file": str(fixture)},
                                            "version_command": [sys.executable, "-c", "print('v2')"]}})
    assert model_catalog.refresh(checkout, "codex", force=True)["source"] == "file"
    assert list(model_catalog.refresh(checkout, "codex")["models"])[:2] == ["gpt-6.1-sol", "gpt-6-astra"]


def test_claude_has_no_catalog_and_refresh_reports_the_shipped_list(tmp_path):
    catalog = model_catalog.refresh(project(tmp_path, {}), "claude")
    assert catalog["source"] == "override" and "claude-opus-5-5" in catalog["models"]


def test_known_dialog_answers():
    codex = load_adapter(None, "codex")
    result = classify(codex, (SCREENS / "known__codex_model_switch.txt").read_text())
    assert result.answer == ["3"]
    result = classify(codex, (SCREENS / "trust__codex_trust.txt").read_text())
    assert result.answer == ["Enter"]
    assert classify(load_adapter(None, "claude"), (SCREENS / "trust__claude_trust.txt").read_text()).answer == ["Down", "Enter"]


def test_limit_resume_time():
    claude = load_adapter(None, "claude")
    result = classify(claude, (SCREENS / "limit__claude_session_limit.txt").read_text(), 30, NOW, timezone.utc)
    assert result.resume_at == datetime(2026, 11, 8, 16, 0, tzinfo=ZoneInfo("Europe/Rome"))
    codex = load_adapter(None, "codex")
    result = classify(codex, (SCREENS / "limit__codex_usage_limit.txt").read_text(), 30, NOW, timezone.utc)
    assert result.resume_at == datetime(2026, 11, 8, 19, 5, tzinfo=timezone.utc)


@pytest.mark.parametrize("latest", ["You've hit your usage limit", "Usage limit reached"])
def test_resume_time_comes_from_last_limit_message(latest):
    screen = f"You've hit your usage limit · resets 1:59 PM\n{latest}\nTry again at 2:30 PM\n"
    result = classify(load_adapter(None, "codex"), screen, 30, NOW, timezone.utc)
    assert result.state == "limit"
    assert result.resume_at == datetime(2026, 11, 8, 14, 30, tzinfo=timezone.utc)


def test_old_limit_outside_tail_ignored():
    claude = load_adapter(None, "claude")
    screen = (SCREENS / "ready__claude_old_limit_scrolled.txt").read_text()
    assert classify(claude, screen, 30).state == "ready"
    assert classify(claude, screen, 100).state == "limit"


def test_resume_past_time_rolls_to_tomorrow():
    result = parse_resume("resets 1pm", NOW, timezone.utc)
    assert result == datetime(2026, 11, 9, 13, 0, tzinfo=timezone.utc)
    assert parse_resume("resets 13:30", NOW, timezone.utc) == datetime(2026, 11, 9, 13, 30, tzinfo=timezone.utc)


def test_resume_uses_message_timezone():
    result = parse_resume("resets 4pm (America/New_York)", NOW, timezone.utc)
    assert result == datetime(2026, 11, 8, 16, 0, tzinfo=ZoneInfo("America/New_York"))
    assert parse_resume("try again in 2 hours 5 minutes", NOW).isoformat() == "2026-11-08T16:05:00+00:00"
    assert parse_resume("resets Nov 10, 9am", NOW, timezone.utc) == datetime(2026, 11, 10, 9, tzinfo=timezone.utc)
    assert parse_resume("nothing here", NOW) is None


def test_ansi_and_urls_stripped():
    screen = "\x1b[31mYou've hit your usage limit\x1b[0m https://example.com/10:30pm\n"
    assert "\x1b" not in tail(screen, 30)
    result = classify(load_adapter(None, "codex"), screen, 30, NOW, timezone.utc)
    assert result.state == "limit" and result.resume_at is None
