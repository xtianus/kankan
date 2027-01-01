"""The v0.2 adapters (agents technical §2, §3.6, §5.4, §5.9; skills technical §9.1): the layers of overrides, the new keys,
the shipped defaults and the catalog cache of the versioned v2 cache directory."""
import json
import re
import sys
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from importlib import resources
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from kankan.errors import KankanError, Status
from kankan import adapters, agy_quota_resume, model_catalog
from kankan.adapters import adapter_types, classify, expand, load_adapter, parse_resume, saved_teamreview, tail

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


def test_merging_leaves_both_inputs_unchanged():
    base = {"a": {"b": {"c": 1}, "models": {"x": 1}}, "l": [1]}
    override = {"a": {"b": {"d": 2, "c": None}, "models": {"y": 2}}, "l": [2]}
    before = json.dumps([base, override])
    assert adapters._deep_merge(base, override) == {"a": {"b": {"d": 2}, "models": {"y": 2}}, "l": [2]}
    assert json.dumps([base, override]) == before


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
    (checkout / "kankan.tune" / "agents.json").unlink()
    (checkout / "kankan.tune" / "agents.json").mkdir()  # reading a directory fails, also as root
    assert "invalid adapter overrides" in refused(checkout=checkout)


# ---------------------------------------------------------------------- validation (§2.1)

def test_command_without_every_full_access_argument_is_a_config_error(tmp_path):
    assert "--dangerously-skip-permissions" in refused(checkout=project(tmp_path, {"claude": {"command": ["claude"]}}))
    ok = project(tmp_path, {"claude": {"command": ["claude", "--dangerously-skip-permissions", "--verbose"]}})
    assert load_adapter(ok, "claude").command[-1] == "--verbose"


@pytest.mark.parametrize("access", [[], ["--custom-full"]])
def test_shipped_full_access_is_recognized_whatever_a_layer_says(tmp_path, access):
    shipped = load_adapter(None, "devin")
    override = {"full_access": access, **{key: [*getattr(shipped, key), *access]
                                         for key in ("command", "partner", "partner_continue")}}
    adapter = load_adapter(project(tmp_path, {"devin": override}), "devin")
    assert adapter.full_access == access
    assert adapters.has_shipped_full_access("devin", adapter.teamreview)


@pytest.mark.parametrize("harness, argv", [
    ("devin", ["devin", "--permission-mode", "normal", "--model", "{model}", "-p"]),
    ("devin", ["devin", "--permission-mode=dangerous", "--model", "{model}", "-p"]),
    ("custom", ["--permission-mode", "dangerous"]),
])
def test_other_arguments_are_not_shipped_full_access(harness, argv):
    assert not adapters.has_shipped_full_access(harness, argv)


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
    assert [key for key in data if not key.startswith("_")] == ["claude", "codex", "devin", "agy", "agy3p"]
    assert (data["agy"]["optional"], data["agy"]["label_color"]) == (True, "yellow")
    assert (data["agy"]["quota_group"], data["agy"]["model_families"]) == ("gemini", ["gemini", "gemma", "orchestrator"])
    assert data["agy3p"] == {"based_on": "agy", "quota_group": "3p", "label_color": "yellow_dark"}
    assert (data["devin"]["optional"], data["devin"]["label_color"]) == (True, "purple")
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
    assert names == ["update_available", "model_switch", "new_conversation_location", "model_retirement"]  # update_available is new
    assert expand(codex.model_check, model="gpt-6.1-sol", effort="high") == [
        "codex", "exec", "--ephemeral", "--skip-git-repo-check", "-c", "skills.bundled.enabled=false", "--model", "gpt-6.1-sol",
        "-c", 'model_reasoning_effort="high"', "Reply OK"]
    claude = load_adapter(None, "claude")
    assert expand(claude.model_check, model="claude-opus-5-5", effort="high")[3:7] == ["--model", "claude-opus-5-5", "--effort", "high"]
    assert "--disable-slash-commands" in claude.model_check


@pytest.mark.parametrize("path", sorted(SCREENS.glob("*.txt")), ids=lambda p: p.stem)
def test_every_v1_screen_classifies_the_same_with_the_v2_adapters(path):
    state = path.stem.split("__")[0]
    harnesses = [name for name in ("claude", "codex", "devin", "agy") if name in path.stem] or ["claude", "codex"]
    for harness in harnesses:
        result = classify(load_adapter(None, harness), path.read_text(), 30, NOW, timezone.utc)
        assert result.state == state, (harness, result)


@pytest.mark.parametrize("name,harness", [
    ("working__claude_limit_resumed_working", "claude"), ("working__codex_limit_resumed_working", "codex"),
    ("working__devin_thinking", "devin"),
    ("working__claude_resume_while_waiting", "claude"), ("working__codex_resume_while_waiting", "codex")])
def test_last_submitted_prompt_reads_the_resume_prompt(name, harness):
    adapter = load_adapter(None, harness)
    assert adapters.last_submitted_prompt(adapter, (SCREENS / f"{name}.txt").read_text()) == "resume"


def test_last_submitted_prompt_reads_the_first_line_of_a_paste_and_none_without_two_prompt_lines():
    claude = load_adapter(None, "claude")
    pasted = "❯ kankan: a comment from the user\n  second line of the paste\n\n✶ Working… (2s)\n\n❯ \n"
    assert adapters.last_submitted_prompt(claude, "❯ older\n\n" + pasted) == "kankan: a comment from the user"
    assert adapters.last_submitted_prompt(claude, "some output\n❯ \n") is None
    assert adapters.last_submitted_prompt(claude, "no prompt here\n") is None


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


def test_an_adapter_without_a_catalog_reports_its_own_list(tmp_path):  # the test configuration clears Claude's
    catalog = model_catalog.refresh(project(tmp_path, {}), "claude")
    assert catalog["source"] == "override" and "claude-opus-5-5" in catalog["models"]


def test_known_dialog_answers():
    codex = load_adapter(None, "codex")
    result = classify(codex, (SCREENS / "known__codex_model_switch.txt").read_text())
    assert result.answer == ["3"]
    result = classify(codex, (SCREENS / "trust__codex_trust.txt").read_text())
    assert result.answer == ["Enter"]
    assert classify(load_adapter(None, "claude"), (SCREENS / "trust__claude_trust.txt").read_text()).answer == ["Down", "Enter"]


def test_codex_update_available_classified_as_known():
    """The update available prompt should be automatically skipped by answering '3' (skip until next version)."""
    codex = load_adapter(None, "codex")

    # Test the actual Codex update prompt format
    update_prompt = """  Update available · 0.175.0 → 0.177.3
  Release notes:
› 1. Update now (runs 'sh -c 's=$(curl -fsSL  && CODEX_NON_INTERACTIVE=1 eval "$s"'')
  2. Skip
  3. Skip until next version
  enter continue · esc skip"""

    result = classify(codex, update_prompt)
    assert (result.state, result.pattern, result.answer) == ("known", "update_available", ["3"])

    # Verify both patterns must match (all: true)
    assert classify(codex, update_prompt.replace("Update available", "Update ready")).state != "known"
    assert classify(codex, update_prompt.replace("Skip until next version", "Skip for now")).state != "known"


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


@pytest.mark.parametrize("name, harness, resume_at", [
    ("limit__claude_limit_after_resume", "claude", datetime(2026, 11, 8, 16, 0, tzinfo=ZoneInfo("Europe/Rome"))),
    ("limit__claude_session_limit", "claude", datetime(2026, 11, 8, 16, 0, tzinfo=ZoneInfo("Europe/Rome"))),
    ("limit__codex_limit_after_resume", "codex", datetime(2026, 11, 8, 19, 5, tzinfo=timezone.utc)),
    ("limit__codex_limit_padded_composer", "codex", datetime(2026, 11, 8, 19, 4, tzinfo=timezone.utc)),  # real capture
    ("limit__codex_usage_limit", "codex", datetime(2026, 11, 8, 19, 5, tzinfo=timezone.utc)),
])
def test_anchored_limits_keep_every_limit_screen_and_its_reset_time(name, harness, resume_at):
    """limit-detection F§3.2: the times recorded before the line rule (fixed clock and timezone)."""
    result = classify(load_adapter(None, harness), (SCREENS / f"{name}.txt").read_text(), 30, NOW, timezone.utc)
    assert (result.state, result.resume_at) == ("limit", resume_at)


def test_a_limit_sentence_in_the_agent_prose_is_not_a_limit():
    """limit-detection F§3.1: the 2026-12-15 capture mentions "usage limit was reached" mid-line."""
    result = classify(load_adapter(None, "claude"), (SCREENS / "ready__claude_prose_mentions_limit.txt").read_text(),
                      30, NOW, timezone.utc)
    assert (result.state, result.resume_at) == ("ready", None)


@pytest.mark.parametrize("harness, line, limited", [
    ("claude", "\u23bf  You've hit your session limit \u00b7 resets 4pm", True),
    ("codex", "\u25a0 You\u2019ve hit your usage limit. Try again at 7:05 PM.", True),
    ("claude", "Usage limit reached", True),
    ("claude", "  Claude usage limit reached", True),  # one word before the wording
    ("codex", "Your workspace is out of credits", True),
    ("claude", "Oh no; usage limit reached", False),  # sentence punctuation
    ("claude", "Well then the usage limit reached", True),  # three words
    ("claude", "So well then the usage limit reached", False),  # four words
    ("claude", "  Team review: it got no answer. Codex stopped because its own usage limit was reached", False),
    ("claude", "\u25cf Codex said its usage limit was reached", False),  # limit-detection T\u00a74
    ("codex", "Done. Usage limit reached", False),
    ("claude", "We reached the end: Claude's usage limit was mentioned in the review.", False),  # the gap stops at ':'
    ("codex", "We reached the end: Claude's usage limit was mentioned in the review.", False),
])
def test_a_limit_counts_only_at_the_start_of_its_line(harness, line, limited):
    screen = f"{line}\n\n\u276f \n"
    assert (classify(load_adapter(None, harness), screen, 30, NOW, timezone.utc).state == "limit") is limited


def test_limit_overrides_are_anchored_with_the_prefix(tmp_path):
    adapter = load_adapter(project(tmp_path, {"claude": {"limit": ["quota (gone|over)"]}}), "claude")
    assert classify(adapter, "\u23bf  Quota over\n").pattern == "quota (gone|over)"  # the configured pattern
    assert classify(adapter, "Sadly the quota gone\n").state == "limit"
    assert classify(adapter, "We used it all. The quota gone\n").state != "limit"
    assert classify(adapter, "\u23bf  Quota is over\n").state != "limit"  # the alternation stays inside its group
    adapter = load_adapter(project(tmp_path, {"claude": {"limit": ["(?i)QUOTA over|stop now"],
                                                         "limit_line_prefix": "^>> |^"}}), "claude")
    assert classify(adapter, ">> quota over\n").state == "limit"
    assert classify(adapter, "stop now\n").state == "limit"
    assert classify(adapter, "please stop now\n").state != "limit"
    adapter = load_adapter(project(tmp_path, {"claude": {"limit_line_prefix": ""}}), "claude")
    assert classify(adapter, "   Usage limit reached\n").state == "limit"
    assert classify(adapter, "Claude usage limit reached\n").state != "limit"
    adapter = load_adapter(project(tmp_path, {"claude": {"limit_line_prefix": None}}), "claude")  # null deletes the key
    assert classify(adapter, "Claude usage limit reached\n").state != "limit"


def test_a_copied_adapter_keeps_its_anchored_limits():
    """The launcher classifies with ``dataclasses.replace(adapter, logged_out=[])`` after a login check."""
    import dataclasses
    copied = dataclasses.replace(load_adapter(None, "claude"), logged_out=[])
    assert classify(copied, (SCREENS / "limit__claude_session_limit.txt").read_text(), 30, NOW, timezone.utc).state == "limit"


def test_limit_overrides_keep_their_own_flags_and_the_line_start(tmp_path):
    adapter = load_adapter(project(tmp_path, {"claude": {"limit": ["quota exhausted"], "limit_line_prefix": "\\s*"}}),
                           "claude")
    assert classify(adapter, "  quota exhausted\n").state == "limit"
    assert classify(adapter, "The review mentioned quota exhausted\n").state != "limit"  # ^ is always enforced
    adapter = load_adapter(project(tmp_path, {"claude": {"limit": ["(?x) quota\\ exhausted # harness wording"]}}),
                           "claude")
    assert classify(adapter, "\u23bf  quota exhausted\n").pattern == "(?x) quota\\ exhausted # harness wording"
    adapter = load_adapter(project(tmp_path, {"claude": {"limit": ["(?a)quota exhausted"]}}), "claude")
    assert classify(adapter, "\u23bf\u00a0quota exhausted\n").state == "limit"  # (?a) leaves the prefix's \\s alone


@pytest.mark.parametrize("change", [{"limit_line_prefix": "("}, {"limit_line_prefix": 3}, {"limit": ["(?i"]},
                                    {"limit": "usage limit"}, {"limit": [1]}])
def test_an_invalid_limit_line_prefix_or_limit_is_a_config_error(tmp_path, change):
    assert "invalid" in refused(checkout=project(tmp_path, {"claude": change}))


def test_tail_counts_non_blank_lines_only():
    screen = "a\n\n\nb\n" + "\n" * 40 + "c\n   \nd\n\n\n"
    assert tail(screen, 3) == "b\nc\nd"
    assert tail(screen, 30) == "a\nb\nc\nd"
    assert tail("\n\n", 30) == ""


def test_codex_limit_above_padded_composer():
    """Codex pins its composer to the bottom of the pane: a fresh conversation's limit message stays at the top, with
    blank rows down to the composer (captured from a 48-row pane, 2026-12-13); blank rows are never counted."""
    codex = load_adapter(None, "codex")
    screen = (SCREENS / "limit__codex_limit_padded_composer.txt").read_text()
    rome = ZoneInfo("Europe/Rome")
    now = datetime(2026, 12, 13, 17, 32, tzinfo=rome)
    result = classify(codex, screen, 30, now, rome)
    assert result.state == "limit"
    assert result.resume_at == datetime(2026, 12, 13, 19, 4, tzinfo=rome)
    # resumed: a submitted prompt and the composer below the message make it stale, padding or not
    resumed = screen.replace("again at 7:04 PM.\n", "again at 7:04 PM.\n\n› resume\n\n", 1)
    assert classify(codex, resumed, 30, now, rome).state == "ready"


def test_monthly_spend_limit_does_not_use_the_weekly_reset():
    screen = "  ⎿  You've hit your monthly spend limit · your weekly limit resets 11am (Europe/Rome)"
    now = datetime(2026, 12, 17, 9, 54, tzinfo=timezone.utc)
    result = classify(load_adapter(None, "claude"), screen, 30, now, timezone.utc)
    assert (result.state, result.resume_at, result.resume_window) == ("limit", None, None)


def test_resume_time_requires_a_whole_weekday_name_or_abbreviation():
    assert parse_resume("monthly spend limit · resets 4pm", NOW, timezone.utc) == datetime(
        2026, 11, 8, 16, tzinfo=timezone.utc)
    assert parse_resume("resets Monday 4pm", NOW, timezone.utc) == datetime(
        2026, 11, 9, 16, tzinfo=timezone.utc)
    assert parse_resume("resets Tues 4pm", NOW, timezone.utc) == datetime(
        2026, 11, 10, 16, tzinfo=timezone.utc)
    assert parse_resume("resets Thurs 4pm", NOW, timezone.utc) == datetime(
        2026, 11, 12, 16, tzinfo=timezone.utc)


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


# ---------------------------------------------------------------------- doctor refresh (doctor-model-refresh T§2, T§3)

CLAUDE_INIT = Path(__file__).parent / "fixtures" / "models" / "claude-2.1.341-init.jsonl"


def codex_catalog(*slugs: str) -> str:
    return json.dumps({"models": [{"slug": slug, "visibility": "list", "priority": n, "supported_reasoning_levels": ["low", "high"]}
                                  for n, slug in enumerate(slugs)]})


class FakeRun:
    """``subprocess.run`` for the catalog probes, on a fake monotonic clock: ``answers`` maps a command's first argument
    to ``(seconds, returncode, stdout)``; a command taking longer than its timeout raises ``TimeoutExpired``."""

    def __init__(self, monkeypatch, answers):
        import subprocess
        self.now, self.answers, self.calls = 100.0, answers, []
        monkeypatch.setattr(model_catalog, "_now", lambda: self.now)
        monkeypatch.setattr(model_catalog.subprocess, "run", self)
        self.expired = subprocess.TimeoutExpired

    def __call__(self, argv, **kwargs):
        import subprocess
        cwd = kwargs.get("cwd")
        self.calls.append({"argv": list(argv), "cwd_existed": cwd is not None and Path(cwd).is_dir(), **kwargs})
        seconds, returncode, stdout = self.answers[argv[0]]
        timeout = kwargs.get("timeout")
        if timeout is not None and seconds > timeout:
            self.now += timeout
            raise self.expired(argv, timeout)
        self.now += seconds
        return subprocess.CompletedProcess(argv, returncode, stdout, "")

    def timeouts(self):
        return {call["argv"][0]: call.get("timeout") for call in self.calls}


def fake_codex(tmp_path, **extra):
    return project(tmp_path, {"codex": {"models_from": {"command": ["fake-catalog"], "file": str(tmp_path / "absent.json"), **extra},
                                        "version_command": ["fake-version"]}})


def test_doctor_refresh_reads_a_new_catalog_even_for_an_unchanged_version(tmp_path, monkeypatch):
    checkout = fake_codex(tmp_path)
    run = FakeRun(monkeypatch, {"fake-catalog": (0.1, 0, codex_catalog("gpt-9-sol")), "fake-version": (0.1, 0, "v1\n")})
    assert model_catalog.refresh_for_doctor(checkout, "codex") == model_catalog.DoctorRefresh("command")
    run.answers["fake-catalog"] = (0.1, 0, codex_catalog("gpt-9-sol", "gpt-10-luna"))
    assert model_catalog.refresh_for_doctor(checkout, "codex") == model_catalog.DoctorRefresh("command")
    assert list(load_adapter(checkout, "codex").models) == ["gpt-9-sol", "gpt-10-luna"]
    assert model_catalog.cached("codex")["version"] == "v1"  # type: ignore[index]


def test_doctor_refresh_skips_hand_set_lists_and_adapters_without_a_catalog(tmp_path, monkeypatch):
    run = FakeRun(monkeypatch, {})
    spec = {"gpt-9-sol": {"family": "gpt", "version": "9", "variant": "sol", "efforts": ["high"]}}
    checkout = project(tmp_path, {"codex": {"models": spec}})
    assert model_catalog.refresh_for_doctor(checkout, "codex") is None
    assert model_catalog.refresh_for_doctor(checkout, "claude") is None  # the test configuration gives Claude no catalog
    assert run.calls == [] and not model_catalog.cache_path("codex").exists()


def test_a_project_list_wins_over_the_user_list_and_the_discovered_cache(tmp_path, isolated_home, monkeypatch):
    def models(slug):
        family, version, variant = slug.split("-")
        return {slug: {"family": family, "version": version, "variant": variant, "efforts": ["high"]}}
    FakeRun(monkeypatch, {"fake-catalog": (0.1, 0, codex_catalog("gpt-7-cache")), "fake-version": (0.1, 0, "v1")})
    assert model_catalog.refresh_for_doctor(fake_codex(tmp_path), "codex") == model_catalog.DoctorRefresh("command")
    cache = model_catalog.cache_path("codex").read_bytes()
    user = json.loads((isolated_home / ".config/kankan/agents.json").read_text())
    user["codex"]["models"] = models("gpt-8-user")
    user_file(isolated_home, user)
    source = {"command": ["fake-catalog"], "file": str(tmp_path / "absent.json")}
    checkout = project(tmp_path, {"codex": {"models_from": source, "models": models("gpt-9-proj")}})
    assert model_catalog.refresh_for_doctor(checkout, "codex") is None
    assert list(load_adapter(checkout, "codex").models) == ["gpt-9-proj"]
    assert adapters.models_override_source(checkout, "codex") == checkout / "kankan.tune" / "agents.json"
    checkout = project(tmp_path, {"codex": {"models_from": source}})  # no project `models`: the user's list applies
    assert model_catalog.refresh_for_doctor(checkout, "codex") is None
    assert list(load_adapter(checkout, "codex").models) == ["gpt-8-user"]
    assert adapters.models_override_source(checkout, "codex") == isolated_home / ".config/kankan/agents.json"
    checkout = project(tmp_path, {"codex": {"models_from": source, "models": None}})  # cleared: the catalog applies
    assert adapters.models_override_source(checkout, "codex") is None
    assert list(load_adapter(checkout, "codex").models) == ["gpt-7-cache"]
    assert model_catalog.cache_path("codex").read_bytes() == cache


def test_doctor_refresh_runs_the_catalog_first_and_gives_the_version_what_is_left(tmp_path, monkeypatch):
    checkout = fake_codex(tmp_path)
    run = FakeRun(monkeypatch, {"fake-catalog": (2.5, 0, codex_catalog("gpt-9-sol")), "fake-version": (0.1, 0, "v1")})
    assert model_catalog.refresh_for_doctor(checkout, "codex") == model_catalog.DoctorRefresh("command")
    assert [call["argv"][0] for call in run.calls] == ["fake-catalog", "fake-version"]
    assert run.timeouts()["fake-catalog"] == pytest.approx(3.0) and run.timeouts()["fake-version"] == pytest.approx(0.5)
    run.calls.clear()
    run.answers["fake-catalog"] = (3.0, 0, codex_catalog("gpt-9-sol"))
    assert model_catalog.refresh_for_doctor(checkout, "codex") == model_catalog.DoctorRefresh("command")
    assert [call["argv"][0] for call in run.calls] == ["fake-catalog"]  # no time left for the version
    assert model_catalog.cached("codex")["version"] == ""  # type: ignore[index]


@pytest.mark.parametrize("answer", [(5.0, 0, "late"), (0.1, 0, "not json"), (0.1, 1, ""), (0.1, 0, '{"models": []}')])
def test_a_failed_doctor_refresh_keeps_the_catalog_saved_earlier(tmp_path, monkeypatch, answer):
    checkout = fake_codex(tmp_path)
    run = FakeRun(monkeypatch, {"fake-catalog": (0.1, 0, codex_catalog("gpt-9-sol")), "fake-version": (0.1, 0, "v1")})
    model_catalog.refresh_for_doctor(checkout, "codex")
    saved = model_catalog.cache_path("codex").read_bytes()
    run.answers["fake-catalog"] = answer
    assert model_catalog.refresh_for_doctor(checkout, "codex") == model_catalog.DoctorRefresh("kankan-cache")
    assert model_catalog.cache_path("codex").read_bytes() == saved


def test_a_failed_doctor_refresh_falls_back_to_the_file_then_the_defaults(tmp_path, monkeypatch):
    FakeRun(monkeypatch, {"fake-catalog": (0.1, 1, ""), "fake-version": (0.1, 0, "v1")})
    checkout = fake_codex(tmp_path)
    assert model_catalog.refresh_for_doctor(checkout, "codex") == model_catalog.DoctorRefresh("defaults")
    assert model_catalog.cached("codex")["source"] == "shipped"  # type: ignore[index]
    assert "gpt-6.1-sol" in load_adapter(checkout, "codex").models
    fixture = Path(__file__).parent / "fixtures" / "models" / "codex-0.167.0.json"
    checkout = fake_codex(tmp_path, file=str(fixture))  # a shipped entry is not a catalog saved earlier
    assert model_catalog.refresh_for_doctor(checkout, "codex") == model_catalog.DoctorRefresh("file")
    assert model_catalog.cached("codex")["source"] == "file"  # type: ignore[index]
    assert model_catalog.refresh_for_doctor(checkout, "codex") == model_catalog.DoctorRefresh("kankan-cache")


def claude_stream(*models, request_id="1", subtype="success"):
    return json.dumps({"type": "control_response", "response": {"subtype": subtype, "request_id": request_id,
                                                                  "response": {"models": list(models)}}}) + "\n"


def entry(value, resolved=None, levels=("low", "medium", "high", "xhigh", "max"), supports=True):
    item = {"value": value, "supportsEffort": supports, "supportedEffortLevels": list(levels) if levels is not None else None}
    if resolved:
        item["resolvedModel"] = resolved
    return item


def test_the_claude_catalog_gives_one_choice_per_version_highest_effort_first(shipped):
    models = model_catalog.parse_claude_catalog(CLAUDE_INIT.read_text())
    assert list(models)[:4] == ["claude-opus-5-5", "claude-sonnet-5-5", "claude-fable-5-2", "claude-haiku-5-5"]
    assert models["claude-opus-5-5"] == {"family": "opus", "version": "5.5", "variant": "", "display": "opus 5.5",
                                         "efforts": ["max", "xhigh", "high", "medium", "low"]}
    assert models["claude-opus-4-6"]["efforts"] == ["max", "high", "medium", "low"]
    # Haiku 4.5 came without effort levels and is not in the shipped list: the five default efforts
    assert models["claude-haiku-4-5-20251001"]["efforts"] == ["max", "xhigh", "high", "medium", "low"]
    adapter = load_adapter(None, "claude")
    adapter.models = models
    assert model_catalog.offered_types(adapter)[0].name == "claude-opus55-max"


def test_a_claude_model_without_efforts_keeps_the_shipped_efforts(shipped):
    models = model_catalog.parse_claude_catalog(claude_stream(entry("claude-sonnet-4-6", levels=None, supports=None),
                                                              entry("claude-opus-4-8", supports=False)))
    assert models["claude-sonnet-4-6"]["efforts"] == ["max", "high", "medium", "low"]  # as the shipped list gives it
    assert models["claude-opus-4-8"]["efforts"] == ["max", "xhigh", "high", "medium", "low"]


def test_claude_aliases_dates_and_explicit_entries():
    models = model_catalog.parse_claude_catalog(claude_stream(
        entry("default", "claude-opus-5-5", levels=["low"]),
        entry("opus", "claude-opus-5-5", levels=["low", "high"]),
        entry("claude-opus-5-5", levels=["low", "high", "max"]),
        entry("sonnet", "claude-sonnet-5-5-20260101"),
        entry("claude-sonnet-5-5-20260301", levels=["low"]),
        entry("claude-haiku-5-20251001", levels=["low"]),
        entry("claude-mini-5-123"),  # three digits: neither a minor version nor a date
        entry("best"),  # a bare alias
        entry("default", "claude-zeta-2", levels=["HIGH", "low", "low"])))
    assert list(models) == ["claude-opus-5-5", "claude-sonnet-5-5-20260301", "claude-haiku-5-20251001", "claude-zeta-2"]
    assert models["claude-opus-5-5"]["efforts"] == ["max", "high", "low"]  # the explicit entry
    assert models["claude-haiku-5-20251001"]["version"] == "5"
    assert models["claude-zeta-2"] == {"family": "zeta", "version": "2", "variant": "", "display": "zeta 2",
                                       "efforts": ["low", "high"]}
    undated = model_catalog.parse_claude_catalog(claude_stream(entry("claude-sonnet-5-5-20260301", levels=["low"]),
                                                               entry("claude-sonnet-5-5", levels=["high"])))
    assert list(undated) == ["claude-sonnet-5-5"]


@pytest.mark.parametrize("stdout", [
    "",
    "not json\n" + claude_stream(entry("claude-opus-5-5")),
    claude_stream(entry("claude-opus-5-5"), request_id="2"),
    claude_stream(entry("claude-opus-5-5"), subtype="error"),
    json.dumps({"type": "control_response", "response": {"subtype": "success", "request_id": "1", "response": {}}}),
    claude_stream(entry("best"), entry("claude-opus-5-5", levels=[""])),
])
def test_unusable_claude_answers_are_discovery_failures(stdout):
    with pytest.raises(ValueError):
        model_catalog.parse_claude_catalog(stdout)


def test_the_claude_catalog_command_and_its_single_request(tmp_path, isolated_home, monkeypatch):
    user = json.loads((isolated_home / ".config/kankan/agents.json").read_text())
    user["claude"].pop("models_from")
    user_file(isolated_home, user)
    shipped = load_adapter(None, "claude")
    assert shipped.models_from["protocol"] == "claude-stream-json" and "file" not in shipped.models_from
    command = shipped.models_from["command"]
    user["claude"]["models_from"] = {"command": ["fake-claude", *command[1:]]}
    user["claude"]["version_command"] = ["fake-version"]
    user_file(isolated_home, user)
    run = FakeRun(monkeypatch, {"fake-claude": (0.7, 0, CLAUDE_INIT.read_text()), "fake-version": (0.1, 0, "2.1.341")})
    assert model_catalog.refresh_for_doctor(tmp_path, "claude") == model_catalog.DoctorRefresh("command")
    call = run.calls[0]
    assert call["argv"][1:] == ["-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
                                "--no-session-persistence", "--strict-mcp-config", "--setting-sources", "",
                                "--settings", '{"disableAllHooks":true}', "--tools", "", "--disable-slash-commands"]
    assert call["input"] == '{"type":"control_request","request_id":"1","request":{"subtype":"initialize"}}\n'
    assert call["timeout"] == pytest.approx(3.0) and call["cwd_existed"] and not Path(call["cwd"]).exists()
    assert "claude-opus-5-5" in load_adapter(tmp_path, "claude").models
    assert model_catalog.cached("claude")["source"] == "command"  # type: ignore[index]


def test_migration_never_starts_the_claude_catalog(tmp_path, isolated_home, monkeypatch):
    user = json.loads((isolated_home / ".config/kankan/agents.json").read_text())
    user["claude"].pop("models_from")
    user_file(isolated_home, user)
    run = FakeRun(monkeypatch, {"claude": (0.1, 0, "2.1.341")})
    catalog = model_catalog.refresh(tmp_path, "claude", force=True)
    assert catalog["source"] == "shipped" and "claude-opus-5-5" in catalog["models"]
    assert all(call["argv"][1:2] != ["-p"] for call in run.calls) and not model_catalog.cache_path("claude").exists()
    saved = {"version": "2.1.341", "source": "command", "observed_at": 1,
             "models": {"claude-opus-9": {"family": "opus", "version": "9", "variant": "", "efforts": ["high"]}}}
    model_catalog.cache_path("claude").parent.mkdir(parents=True, exist_ok=True)
    model_catalog.cache_path("claude").write_text(json.dumps(saved))
    assert list(model_catalog.refresh(tmp_path, "claude", force=True)["models"]) == ["claude-opus-9"]


def test_an_unknown_catalog_protocol_is_refused(tmp_path):
    checkout = project(tmp_path, {"codex": {"models_from": {"command": ["x"], "protocol": "xml"}}})
    assert "protocol" in refused(checkout, "codex")


@pytest.mark.parametrize("version_command, answer", [([], None), (["fake-version"], (0.1, 0, b"\xff".decode("latin-1")))])
def test_a_missing_or_garbled_version_keeps_the_new_catalog(tmp_path, monkeypatch, version_command, answer):
    checkout = project(tmp_path, {"codex": {"models_from": {"command": ["fake-catalog"]}, "version_command": version_command}})
    run = FakeRun(monkeypatch, {"fake-catalog": (0.1, 0, codex_catalog("gpt-9-sol"))})
    if answer:
        def garbled(argv, **kwargs):
            if argv[0] == "fake-version":
                raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")
            return FakeRun.__call__(run, argv, **kwargs)
        monkeypatch.setattr(model_catalog.subprocess, "run", garbled)
    assert model_catalog.refresh_for_doctor(checkout, "codex") == model_catalog.DoctorRefresh("command")
    assert model_catalog.cached("codex")["version"] == ""  # type: ignore[index]


@pytest.mark.parametrize("stdout", ['{"models": [{"slug": "gpt-9-sol", "visibility": "list", "priority": 1' + "0" * 400
                                    + ', "supported_reasoning_levels": ["low"]}]}', "[" * 100000 + "]" * 100000])
def test_overflowing_or_deeply_nested_catalogs_fall_back(tmp_path, monkeypatch, stdout):
    checkout = fake_codex(tmp_path)
    FakeRun(monkeypatch, {"fake-catalog": (0.1, 0, stdout), "fake-version": (0.1, 0, "v1")})
    assert model_catalog.refresh_for_doctor(checkout, "codex") == model_catalog.DoctorRefresh("defaults")


def test_an_invalid_claude_effort_skips_only_that_entry():
    models = model_catalog.parse_claude_catalog(claude_stream(entry("opus", "claude-opus-5-5", levels=["low", "high"]),
                                                              entry("claude-opus-5-5", levels=["low", "very-high"]),
                                                              entry("claude-sonnet-5", levels=["low"])))
    assert models["claude-opus-5-5"]["efforts"] == ["high", "low"] and "claude-sonnet-5" in models



# ---------------------------------------------------------------------- background work (background-work T§2)

RULE = "─" * 40


def claude_ready(conversation: str, footer: str) -> str:
    return f"{conversation}\n\n{RULE}\n❯ \n{RULE}\n{footer}\n"


def test_background_is_validated(tmp_path):
    for change in ({"background": "1 shell"}, {"background": [""]}, {"background": [5]}):  # a bare string is refused
        assert "background must be a list" in refused(checkout=project(tmp_path, {"claude": change}))
    assert "invalid adapter pattern '('" in refused(checkout=project(tmp_path, {"claude": {"background": ["("]}}))
    assert load_adapter(project(tmp_path, {"claude": {"background": ["x"]}}), "claude").background == ["x"]


def test_shipped_background_patterns(shipped):
    assert load_adapter(None, "codex").background == []
    assert load_adapter(None, "claude").background


@pytest.mark.parametrize("name, shown", [
    ("ready__claude_background_shell", True),  # the observed ready screen with `· 1 shell`
    ("ready__claude_background_two_shells", True),  # live, Claude Code 2.1.347: `· 2 shells ·`, bypass mode
    ("ready__claude_background_manual_mode", True),  # live: `⏸ manual mode on · 2 shells · ↓ to manage`
    ("ready__claude_background_ended", False),  # the shell ended: the footer drops it
    ("ready__claude_background_stale_line", False),  # F§5 test 4: the closing line still says so, the footer not
    ("ready__claude_ready", False),
    ("ready__codex_ready", False),
    ("working__claude_background_working", False),  # only a ready screen carries background work
    ("unknown__claude_running_command_panel", False),  # the panel is no ready screen (F§5 test 11)
])
def test_background_on_saved_screens(shipped, name, shown):
    harness = "codex" if "codex" in name else "claude"
    result = classify(load_adapter(None, harness), (SCREENS / f"{name}.txt").read_text(), 30, NOW, timezone.utc)
    assert result.state == name.split("__")[0]
    assert (result.background is not None) is shown, result


@pytest.mark.parametrize("conversation, footer, shown", [
    ("● Done.", "  ⏵⏵ bypass permissions on · 2 shells · ← for agents · ↓ to manage", True),  # plural
    ("● Done.", "  ⏵⏵ bypass permissions on · 0 shells · ← for agents", False),
    ("● Done.", "  1 shell · ? for shortcuts · ↓ to manage", True),  # a footer starting with the count
    ("● Done.", "  ? for shortcuts · 12 shells", True),  # at the end of the footer
    ("● Done. · 1 shell ·", "  ⏵⏵ bypass permissions on · ← for agents", False),  # above the composer only
    ("❯ say · 1 shell ·\n● Done.", "  ? for shortcuts", False),  # an earlier submitted prompt
])
def test_background_only_below_the_composer(shipped, conversation, footer, shown):
    result = classify(load_adapter(None, "claude"), claude_ready(conversation, footer), 30, NOW, timezone.utc)
    assert result.state == "ready"
    assert (result.background is not None) is shown, result


def test_background_without_a_prompt_line_is_none(shipped):
    adapter = load_adapter(None, "claude")
    assert adapters.background(adapter, "· 1 shell ·") is None
    assert adapters.background(adapter, f"❯ \n{RULE}\n  · 1 shell ·") is not None


@pytest.mark.parametrize("screen, resumes", [
    ((SCREENS / "limit__claude_limit_after_resume.txt").read_text(), 0),  # a submission hit the same limit again
    ((SCREENS / "limit__claude_session_limit.txt").read_text(), 0),
    ("  ⎿  You've hit your session limit · resets 4pm\n❯ go on\n✶ Working… (3s · esc to "
     "interrupt)\nmore output\n  ⎿  You've hit your session limit · resets 9pm\n\n❯ \n", 1),
    ("  ⎿  You've hit your session limit · resets 4pm\n❯ go on\n✶ Working… (3s · esc to interrupt)\n"
     "  ⎿  You've hit your session limit · resets 6pm\n❯ again\n✶ Working… (2s · esc to interrupt)\n"
     "  ⎿  You've hit your session limit · resets 9pm\n\n❯ \n", 2),
])
def test_a_limit_below_a_resume_is_a_new_stall(screen, resumes):
    """limit-reassign T§1: the limit lines above the latest one that the agent resumed from (working, or two prompt
    lines, before the next limit) are counted, so a later stall ends the offer of an earlier one even if no poll saw
    the resume."""
    result = classify(load_adapter(None, "claude"), screen, 30, NOW, timezone.utc)
    assert (result.state, result.limit_resumes) == ("limit", resumes)


# ---------------------------------------------------------------------- partners (strong-weak T§10)

CLAUDE_PARTNER = ["claude", "-p", "--dangerously-skip-permissions", "--model", "{model}", "--effort", "{effort}"]


def test_partner_keys_are_validated(tmp_path):
    for change in ({"partner": ["claude", "-p", "--model", "{model}", "--effort", "{effort}"]},  # no full access
                   {"partner": CLAUDE_PARTNER + ["{bogus}"]},
                   {"partner": CLAUDE_PARTNER + ["{report}", "{report}"]},
                   {"partner": ["claude", "-p", "--dangerously-skip-permissions", "--model", "{model}"]},
                   {"partner_fork": CLAUDE_PARTNER},  # no {session}
                   {"partner_fork": [a for a in CLAUDE_PARTNER if a != "--dangerously-skip-permissions"]
                    + ["--resume", "{session}"]},
                   {"partner": [], "partner_fork": CLAUDE_PARTNER + ["--resume", "{session}"]},  # nothing to fall back to
                   {"partner": "claude"}, {"session_env": "1BAD"}, {"session_env": "A B"}, {"session_env": 5}):
        assert refused(checkout=project(tmp_path, {"claude": change})), change
    ok = load_adapter(project(tmp_path, {"claude": {"partner": [], "partner_fork": [], "session_env": ""}}), "claude")
    assert (ok.partner, ok.partner_fork, ok.session_env) == ([], [], "")  # no template: no partner of this harness
    custom = load_adapter(project(tmp_path, {"claude": {"partner": CLAUDE_PARTNER + ["{report}"]}}), "claude")
    assert custom.partner[-1] == "{report}" and custom.partner_fork  # a layer overrides one key, the others stay


def test_shipped_partner_templates_are_full_access_argument_lists(shipped):
    claude, codex = load_adapter(None, "claude"), load_adapter(None, "codex")
    assert "--no-session-persistence" not in claude.partner
    assert expand(claude.partner, model="m", effort="low", partner_session="p")[-2:] == ["--session-id", "p"]
    assert expand(claude.partner_fork, model="m", effort="low", session="s", partner_session="p")[-2:] == ["--session-id", "p"]
    assert expand(claude.partner_continue, model="m", effort="low", session="s")[-2:] == ["--resume", "s"]
    assert "--ephemeral" not in codex.partner
    assert "--json" in codex.partner and "--json" in codex.partner_fork
    assert expand(codex.partner_continue, model="m", effort="low", session="s", report="/r")[:4] == ["codex", "exec", "resume", "s"]
    devin = load_adapter(None, "devin")
    assert "--export" in devin.partner and "--export" in devin.partner_continue
    assert (claude.session_env, codex.session_env) == ("CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID")
    for adapter in (claude, codex):
        for argv in (adapter.partner, adapter.partner_fork, adapter.partner_continue):
            assert set(adapter.full_access) <= set(argv)
            assert not {"<", ">", "|", "&&", ";", "<<", "2>&1"} & set(argv)


def test_the_shipped_devin_team_review_has_full_access_and_the_model_check_does_not(shipped):
    devin = load_adapter(None, "devin")
    assert devin.teamreview[devin.teamreview.index("--permission-mode") + 1] == "dangerous"
    assert "normal" not in devin.teamreview
    assert adapters.has_full_access(devin, devin.teamreview)
    assert devin.model_check[devin.model_check.index("--permission-mode") + 1] == "normal"


def test_a_layer_overriding_the_devin_team_review_keeps_its_value(tmp_path):
    template = ["devin", "--permission-mode", "normal", "--model", "{model}", "-p"]
    devin = load_adapter(project(tmp_path, {"devin": {"teamreview": template}}), "devin")
    assert devin.teamreview == template
    assert not adapters.has_full_access(devin, devin.teamreview)


@pytest.mark.parametrize("access, argv, expected", [
    (["--mode", "full"], ["h", "--mode", "full", "-p"], True),
    (["--mode", "full"], ["h", "--mode", "full"], True),
    (["--mode", "full"], ["h", "--mode", "-p", "full"], False),
    (["--mode", "full"], ["h", "full", "--mode"], False),
    (["--mode", "full"], ["--mode"], False),
    (["--mode", "full"], [], False),
    ([], ["h", "--mode", "full"], False),
    ([], [], False),
])
def test_has_full_access_needs_a_contiguous_non_empty_sequence(shipped, access, argv, expected):
    adapter = replace(load_adapter(None, "devin"), full_access=access)
    assert adapters.has_full_access(adapter, argv) is expected


def test_partner_keys_survive_an_adapter_copy(shipped):
    """A copied adapter (as the derived limit fields needed) keeps the partner keys."""
    import dataclasses
    claude = load_adapter(None, "claude")
    copy = dataclasses.replace(claude)
    assert (copy.partner, copy.partner_fork, copy.session_env) == (claude.partner, claude.partner_fork,
                                                                    claude.session_env)
    assert copy.limit_lines == claude.limit_lines


@pytest.mark.parametrize("harness, output, failure", [
    ("claude", "Error: You've hit your session limit · resets 3pm (Europe/Rome)\n", "usage_limit"),
    ("claude", "API Error: Invalid API key · Please run /login\n", "logged_out"),
    ("claude", "The summary I wrote says the session limit was reached earlier\nTests failed: 3\n", None),
    ("codex", "ERROR: You've hit your usage limit. Try again later.\n", "usage_limit"),
    ("codex", "error: your access token has expired; please sign in again\n", "logged_out"),
    ("codex", "Traceback (most recent call last):\nValueError: boom\n", None),
    ("agy", "quota exhausted", "usage_limit"),
])
def test_partner_failure_classifies_non_interactive_output(shipped, harness, output, failure):
    assert adapters.partner_failure(load_adapter(None, harness), output) == failure


def test_variant_base_is_reserved_for_setting_cards() -> None:
    """setting-tree T§1: ``base`` is the item of a model without a variant."""
    from kankan.adapters import normalize_models
    with pytest.raises(ValueError, match="base is reserved"):
        normalize_models({"gpt-6-base": {"family": "gpt", "version": "6", "variant": "base", "efforts": ["low"]}})


@pytest.mark.parametrize("harness", ["claude", "codex", "devin"])
def test_devin_banner_is_not_a_limit(harness):
    banner = "Pro · 100% remaining (resets in 9h 24m)"
    assert classify(load_adapter(None, harness), banner, 30, NOW, timezone.utc).state != "limit"


def test_devin_adapter_templates(agent_path):
    from tests.helpers import enable_devin
    enable_devin(agent_path)
    devin = load_adapter(None, "devin")
    assert expand(devin.model_check, model="swe-2-1-low")[-4:] == ["--model", "swe-2-1-low", "-p", "Reply OK"]
    for template in (devin.model_args, devin.teamreview, devin.partner):
        assert all("{effort}" not in part for part in template)


def _merge_user_override(home, harness, keys):
    path = home / '.config' / 'kankan' / 'agents.json'
    data = json.loads(path.read_text()) if path.exists() else {}
    data.setdefault(harness, {}).update(keys)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))


@pytest.mark.parametrize('harness,keys', [
    ('devin', {'models': {}}),
    ('devin', {'names': {'swe-2-1-medium': {'name': 'Bad-Name'}}}),
    ('devin', {'names': {'swe-2-1-medium': {'name': 'x', 'effort': 'medium'},
                         'swe-2-1-high': {'name': 'x', 'effort': 'medium'}}}),
    ('claude', {'names': {'something': {'name': 'x'}}}),
])
def test_devin_override_refusals(agent_path, isolated_home, harness, keys):
    from tests.helpers import enable_devin
    enable_devin(agent_path)
    _merge_user_override(isolated_home, harness, keys)
    with pytest.raises(KankanError) as error:
        load_adapter(None, harness)
    assert error.value.status == Status.CONFIG_ERROR
    if 'models' in keys:
        assert adapters.NAMED_MODELS_REFUSED.format(harness=harness) in str(error.value)


def test_devin_names_override(agent_path, isolated_home):
    from tests.helpers import enable_devin
    enable_devin(agent_path)
    uid = 'fusion-claude-opus-5-5-medium-sidekick-swe-2-1-medium'
    _merge_user_override(isolated_home, 'devin', {'names': {uid: {'name': 'fopus55swe21'},
                                                               'unknown-uid': {'name': 'unknown'}}})
    adapter = load_adapter(None, 'devin')
    names = [item.name for item in model_catalog.offered_types(adapter)]
    assert 'devin-fopus55swe21-medium' in names
    assert 'devin-fopus55swe21medium-medium' not in names
    assert 'unknown-uid' in adapter.unlisted_names


def test_partner_continue_validation_and_legacy_disable(tmp_path):
    disabled = load_adapter(project(tmp_path, {"claude": {"partner": []}}), "claude")
    assert disabled.partner_fork == [] and disabled.partner_continue == []
    for template in (CLAUDE_PARTNER, CLAUDE_PARTNER + ["--resume", "{session}", "{export}", "{export}"],
                     [x for x in CLAUDE_PARTNER if x != "--dangerously-skip-permissions"] + ["{session}"]):
        assert refused(checkout=project(tmp_path, {"claude": {"partner_continue": template}}))
    for template_name in ("partner", "partner_fork"):
        template = CLAUDE_PARTNER + ["{partner_session}", "{partner_session}"]
        if template_name == "partner_fork":
            template += ["{session}"]
        assert refused(checkout=project(tmp_path, {"claude": {template_name: template}}))
    devin = ["devin", "--permission-mode", "--model", "{model}", "dangerous", "-r", "{session}"]
    assert refused(harness="devin", checkout=project(tmp_path, {"devin": {"partner_continue": devin}}))


@pytest.mark.parametrize("harness, marker", [("claude", "⎿\u00a0"), ("codex", "■ "), ("devin", "")])
def test_wrapped_monthly_reference_and_diagnostic(harness, marker):
    adapter = load_adapter(None, harness)
    prose = "Review: partner had no answer due to\n     monthly spend limit; applied findings.\n"
    diagnostic = f"{marker}You've hit your monthly spend limit · resets 3pm\n"
    assert classify(adapter, prose).state != "limit"
    assert adapters.partner_failure(adapter, prose) != "usage_limit"
    assert classify(adapter, diagnostic).state == "limit"
    assert adapters.partner_failure(adapter, diagnostic) == "usage_limit"


def test_devin_quota_diagnostic_with_ready_composer():
    ready = (SCREENS / "ready__devin_prose_mentions_limit.txt").read_text()
    diagnostic = "You've hit your monthly spend limit · resets 3pm\n"
    screen = ready.replace("❭ Ask Devin", f"{diagnostic}❭ Ask Devin", 1)

    result = classify(load_adapter(None, "devin"), screen, 30, NOW, timezone.utc)

    assert result.state == "limit"
    assert result.resume_at == NOW.replace(hour=15, minute=0)


def test_devin_daily_quota_exhausted_banner():
    ready = (SCREENS / "ready__devin_prose_mentions_limit.txt").read_text()
    diagnostic = (
        " ▲ Quota exhausted\n"
        "   Your daily usage quota has been exhausted. Visit https://app.devin.ai/settings/usage "
        "to purchase on-demand usage or turn on auto-reload.\n"
    )
    adapter = load_adapter(None, "devin")
    screen = ready.replace("❭ Ask Devin", f"{diagnostic}❭ Ask Devin", 1)

    result = classify(adapter, screen, 30, NOW, timezone.utc)

    assert result.state == "limit"
    assert result.resume_at is None
    prose = screen.replace("▲ Quota exhausted", "The earlier warning was ▲ Quota exhausted")
    assert classify(adapter, prose).state == "ready"

    usage = (
        "┃ /usage                       14:53\n"
        "\n"
        " Usage\n"
        " Daily           ■■■■■  100% used · resets in 18h 6m\n"
        " Weekly          ■■■■■  51% used · resets in 4d 18h\n"
        "\n"
    )
    screen = screen.replace("❭ Ask Devin", f"{usage}❭ Ask Devin", 1)
    result = classify(adapter, screen, 30, NOW, timezone.utc)

    assert result.state == "limit"
    assert result.resume_at == NOW + timedelta(hours=18, minutes=6)
    assert result.resume_window == "resets in 18h 6m"

    older_screen = screen.replace("┃ /usage                       14:53", "│ /usage", 1)  # Devin 3000.17 shows no time
    older = classify(adapter, older_screen, 30, NOW, timezone.utc)
    assert (older.state, older.resume_window) == ("limit", "resets in 18h 6m")

    resumed = screen.replace("❭ Ask Devin", "┃ resume      15:10\n\n❭ Ask Devin", 1)
    assert classify(adapter, resumed, 30, NOW, timezone.utc).state != "limit"

    multiline = screen.replace("┃ /usage", "┃ another line\n┃ /usage", 1)
    assert classify(adapter, multiline, 30, NOW, timezone.utc).state != "limit"

    two_limits = screen.replace("❭ Ask Devin", f"{usage}{diagnostic}❭ Ask Devin", 1)  # two queries
    result = classify(adapter, two_limits, 30, NOW, timezone.utc)
    assert (result.state, result.limit_resumes) == ("limit", 0)


@pytest.mark.parametrize("harness, previous", [(h, p) for h in ("claude", "codex", "devin")
                                                for p in ("⎿", "■", "lead in words")])
def test_shipped_limit_prefix_stays_on_diagnostic_row(harness, previous):
    import re

    adapter = load_adapter(None, harness)
    text = previous + "\n  You've hit your monthly spend limit · resets 3pm"
    matches = [re.search(pattern, text, re.IGNORECASE | re.MULTILINE)
               for pattern in adapters._anchored_limits(adapter)]
    assert any(match and match.start() == len(previous) + 1 for match in matches)
    assert all(not match or match.start() >= len(previous) + 1 for match in matches)


def test_inspector_templates(tmp_path):
    for value in (["claude", "{model}"], ["claude", "{model}", "{effort}", "{bad}"], "claude"):
        with pytest.raises(Exception):
            load_adapter(project(tmp_path, {"claude": {"inspector": value}}), "claude")
    adapter = load_adapter(project(tmp_path, {"claude": {"inspector": []}}), "claude")
    assert adapter.inspector == []


def test_inspector_home_is_validated_like_the_model_check_home(tmp_path):
    claude = load_adapter(project(tmp_path, {}), "claude")
    assert claude.inspector_home == {"env": "CLAUDE_CONFIG_DIR", "files": [".credentials.json"]}
    for value in ({"env": "1bad"}, {"env": "HOME", "files": ["../x"]}, {"env": "HOME", "files": ["/etc/x"]},
                  {"env": "HOME", "from": 3}):
        with pytest.raises(Exception):
            load_adapter(project(tmp_path, {"claude": {"inspector_home": value}}), "claude")


def test_devin_composer_checks_complete_multiline_draft():
    from kankan.adapters import devin_composer

    screen = """────────────────────
❭ First line
  Second line
────────────────────
SWE-2.1 Medium · bypass
"""
    assert devin_composer(screen, "First line\nSecond line") == "draft"
    assert devin_composer(screen, "First line\nChanged line") == "ambiguous"
    assert devin_composer(screen, "First line") == "ambiguous"


def test_devin_composer_refuses_a_draft_whose_line_breaks_or_padding_are_not_attributable():
    from kankan.adapters import devin_composer

    rule = "─" * 40
    first, second = "x" * 36, "tail"

    def screen(*rows: str) -> str:
        return "\n".join([rule, *rows, rule, "SWE-2.1 Medium · bypass", ""])

    # a typed break after a long line could equally be the terminal's wrap of an edited draft with no break
    assert devin_composer(screen(f"❭ {first}", f"  {second}"), f"{first}\n{second}") == "ambiguous"
    assert devin_composer(screen(f"❭ {first[:10]}", f"  {second}"), f"{first[:10]}\n{second}") == "draft"
    assert devin_composer(screen("❭ short", "", "  tail"), "short\n\ntail") == "draft"
    # the rows are stripped of padding: a typed trailing space cannot be told from none
    assert devin_composer(screen("❭ short", "  tail"), "short \ntail") == "ambiguous"
    assert devin_composer(screen("❭ short", "  tail"), "short\ntail ") == "ambiguous"
    assert devin_composer(screen("❭ short", "  tail", ""), "short\ntail\n") == "ambiguous"


def test_devin_echo_requires_unique_appended_transcript():
    from kankan.adapters import devin_new_echo

    before = "header\n│ old prompt\nanswer\n"
    assert devin_new_echo(before, "│ old prompt\nanswer\n│ new prompt\nworking\n", "new prompt")
    assert not devin_new_echo(before, before, "old prompt")
    assert not devin_new_echo(before, "│ old prompt\nanswer\n│ edited\n", "new prompt")


def test_devin_echo_matches_whitespace_and_wrapped_rows():
    from kankan.adapters import devin_new_echo

    def capture(rows: str, width: int = 80) -> str:
        return f"kankan-pane-capture {width} 32 0 2000 2000\n{rows}"

    before = "header\nanswer\n"
    assert devin_new_echo(capture(before), capture(before + "│ first\n│ second\n"), "first\nsecond")
    assert devin_new_echo(before, before + "│ first\n│ second\n", "first\nsecond")
    assert not devin_new_echo(capture(before, 0), capture(before + "│ reply\n", 0), "reply")
    long, tail = "x" * 70, "tailend123"
    rows = f"│ start\n│ {long}\n│ {tail}\n"
    assert devin_new_echo(capture(before), capture(before + rows), f"start\n{long}\n{tail}")
    assert devin_new_echo(capture(before), capture(before + rows), f"start\n{long} {tail}")


def test_devin_composer_uses_conservative_unicode_widths():
    first, tail = "界" * 35, "tailend123"
    rule = "─" * 80
    screen = f"{rule}\n❭ {first}\n  {tail}\n{rule}\nSWE-2.1 Medium · bypass\n"
    assert adapters.devin_composer(screen, f"{first}\n{tail}") == "ambiguous"
    assert adapters.devin_composer(screen.replace(first, "café"), "café\n" + tail) == "draft"


def test_devin_echo_requires_the_retained_prefix_of_the_previous_capture():
    from kankan.adapters import devin_new_echo

    def capture(counters: str, rows: str) -> str:
        return f"kankan-pane-capture 80 32 {counters}\n{rows}"

    old = "old prefix\n● anchor A\nanchor B\n"
    # an in-place redraw keeps a short tail and repeats the prompt below it: nothing shows the echo was appended
    assert not devin_new_echo(capture("0 2000 2000", old), capture("0 2000 2000", "new prefix\nanchor B\n│ reply\n"), "reply")
    old = "old prefix\nanchor A\nanchor B\n"
    assert not devin_new_echo(capture("0 2000 2000", old),
                              capture("0 2000 2000", "new prefix\nanchor A\nanchor B\n│ reply\n"), "reply")
    assert not devin_new_echo(capture("2000 2000 2000", old),
                              capture("2000 2000 2000", "new prefix\nanchor A\nanchor B\n│ reply\n"), "reply")
    assert devin_new_echo(capture("0 2000 2000", old),
                          capture("0 2000 2000", old + "│ reply\n"), "reply")
    # a scroll of one row drops the head of the previous capture, and the rest stays the same
    assert devin_new_echo(capture("2 2000 3", old), capture("4 2000 3", "anchor A\nanchor B\n│ reply\n"), "reply")
    assert devin_new_echo(capture("2000 2000 2000", old),
                          capture("2000 2000 2000", "anchor A\nanchor B\n│ reply\n"), "reply")


def test_submit_delay_seconds_is_validated_and_kept_when_an_override_omits_it(agent_path, isolated_home):
    from tests.helpers import enable_devin

    enable_devin(agent_path)
    _merge_user_override(isolated_home, "devin", {"exit_command": "/exit"})
    assert load_adapter(None, "devin").submit_delay_seconds == 0.05
    for invalid in (True, -1, "bad", float("nan"), float("inf"), 2_147_483_648, 1e20, 10**400):
        _merge_user_override(isolated_home, "devin", {"submit_delay_seconds": invalid})
        with pytest.raises(KankanError, match="submit_delay_seconds") as err:
            load_adapter(None, "devin")
        assert err.value.status == Status.CONFIG_ERROR


def test_devin_delivery_captures_confirm_wrapped_echoes():
    prompt = ("Reply with OK and do not use tools. This is a scratch delivery layout check.\n"
              "Keep this sample URL unchanged: https://example.com/kankan-devin-delivery-sample-extension.\n"
              "Second paragraph marker.")
    before = (SCREENS / "ready__devin_delivery_baseline.txt").read_text()
    draft = (SCREENS / "unknown__devin_delivery_draft.txt").read_text()
    wrapped = (SCREENS / "unknown__devin_delivery_wrapped_draft.txt").read_text()
    after = (SCREENS / "working__devin_delivery_echo.txt").read_text()
    narrow_before = (SCREENS / "ready__devin_delivery_narrow_baseline.txt").read_text()
    narrow_after = (SCREENS / "working__devin_delivery_wrapped_echo.txt").read_text()
    layout = "kankan-pane-capture 160 32 0 2000 2000\n"
    narrow = "kankan-pane-capture 80 32 0 2000 2000\n"
    capped = "kankan-pane-capture 160 32 2000 2000 2000\n"
    assert adapters.devin_composer(draft, prompt) == "draft"
    assert adapters.devin_composer(wrapped, prompt) == "ambiguous"
    assert adapters.devin_new_echo(layout + before, layout + after, prompt)
    assert adapters.devin_new_echo(capped + before, capped + after, prompt)
    assert adapters.devin_new_echo(narrow + narrow_before, narrow + narrow_after, prompt)
    edited = prompt.replace("delivery-sample-extension.", "delivery-\nsample-extension.")
    assert adapters.devin_new_echo(narrow + narrow_before, narrow + narrow_after, edited)
    assert not adapters.devin_new_echo(layout + before, layout.replace("160", "80") + after, prompt)
    assert not adapters.devin_new_echo(layout + before, layout + after, prompt.splitlines()[0])


@pytest.mark.parametrize("mark", ["│", "┃"])
@pytest.mark.parametrize("prompt", ["resume", "answer\nresume", "answer\n\nresume"])
def test_devin_last_submitted_prompt_reads_whole_block(mark, prompt):
    adapter = load_adapter(None, "devin")
    rows = "\n".join(mark + (" " + row if row else "") for row in prompt.split("\n"))
    if mark == "┃":
        rows = rows.replace("\n", "  11:34\n", 1) if "\n" in rows else rows + "  11:34"
    assert adapters.last_submitted_prompt(adapter, rows + "\nworking\n❭ guide devin while it works\n") == prompt


@pytest.mark.parametrize("mark", ["│", "┃"])
def test_devin_echo_matches_complete_text_in_both_layouts(mark):
    before = "header\nanswer\n"

    def matches(rows, expected):
        return adapters.devin_new_echo(before, before + rows + "\nworking\n", expected)

    assert matches(f"{mark} hello\n{mark} world", "hello world")
    assert matches(f"{mark} abc\n{mark} def\n{mark}\n{mark} tail", "abcdef\n\ntail")
    assert not matches(f"{mark} hello\n{mark} world", "hello")
    assert not matches(f"{mark} edited", "original")
    assert not matches(mark, " \n ")
    if mark == "┃":
        assert matches("┃ meet at 11:34  12:45", "meet at 11:34")
        assert not matches("┃ meet at  11:34", "meet at 11:34")
        assert matches("┃ no timestamp", "no timestamp")


def test_devin_working_composer_requires_bottom_empty_working_composer():
    def read(name):
        return (SCREENS / f"{name}.txt").read_text()

    working = read("working__devin_echo_line")
    ready = read("ready__devin_echo_baseline")
    assert adapters.devin_working_composer(working)
    assert adapters.devin_working_composer(read("working__devin_echo_wrapped"))
    assert not adapters.devin_working_composer(ready)
    assert not adapters.devin_working_composer(read("unknown__devin_delivery_draft"))
    assert not adapters.devin_working_composer("unknown screen")
    assert not adapters.devin_working_composer("guide devin while it works\n" + ready)


def test_framed_claude_composer_reads_one_prompt_line():
    from dataclasses import replace

    adapter = replace(load_adapter(None, "claude"), prompt_line=[r"^│\s*❯\s*"])
    screen = "│ ❯ earlier\n│ ❯ resume\n│ ❯ \n"
    assert adapters.last_submitted_prompt(adapter, screen) == "resume"


def test_devin_new_layout_captures_confirm_echoes():
    def read(name):
        return (SCREENS / f"{name}.txt").read_text()

    line = "Reply with OK and do not use tools. This is a scratch delivery layout check."
    prompt = (line + "\nKeep this sample URL unchanged: "
              "https://example.com/kankan-devin-delivery-sample-extension.\n\nSecond paragraph marker.")
    assert adapters.devin_new_echo(read("ready__devin_echo_baseline"), read("working__devin_echo_line"), line)
    assert adapters.devin_new_echo(read("ready__devin_echo_narrow_baseline"),
                                   read("working__devin_echo_wrapped"), prompt)


def test_devin_working_excerpt_inside_draft_is_not_composer():
    from kankan import adapters
    rule = "─" * 40
    text = "reply\n" + rule + "\n❭ Guide Devin while it works\n" + rule + "\n  SWE-2.1 Medium · bypass"
    screen = "\n".join([rule, "❭ reply", *["  " + row for row in text.splitlines()[1:]],
                        rule, "  SWE-2.1 Medium · bypass"])
    assert not adapters.devin_working_composer(screen)
    assert adapters.devin_composer(screen) != "empty"
    assert adapters.devin_composer(screen, text) != "empty"


def test_devin_working_composer_rejects_controls_after_footer():
    working = (SCREENS / 'working__devin_echo_line.txt').read_text().rstrip('\n')
    usage = 'Pro · 60% remaining (resets in 9h 7m)'
    controls = '──────\n» Type here\n──────\nunknown footer'
    for suffix in ('', '\n\n', '\n' + usage, '\n' + usage + '\n\n',
                   '\nTeams · 7% remaining (resets in 2d 3h)', '\nPro · 60% remaining'):
        assert adapters.devin_working_composer(working + suffix)
    for suffix in ('\n' + controls, '\n' + usage + '\n' + controls, '\n\n' + controls,
                   '\n\n' + usage, '\n' + usage + '\n' + usage):
        screen = working + suffix
        assert not adapters.devin_working_composer(screen)
        assert adapters.devin_composer(screen) == 'empty'


# ---------------------------------------------------------------------- the usage key (harness-usage T§2, T§3)

def test_shipped_usage_keys(shipped):
    assert load_adapter(None, "claude").usage["protocol"] == "claude-usage"
    assert load_adapter(None, "codex").usage == {"protocol": "codex-app-server", "command": ["codex", "app-server"]}


@pytest.mark.parametrize("usage", [
    "claude", [], {"command": None}, {"protocol": "other", "command": ["x"]},
    {"protocol": "claude-usage", "command": []}, {"protocol": "claude-usage", "command": "x"},
    {"protocol": "claude-usage", "command": ["{model}"]},
    {"protocol": "claude-usage", "command": ["x"], "more": 1}])
def test_invalid_usage_keys(tmp_path, usage):
    assert "invalid adapter for claude" in refused(project(tmp_path, {"claude": {"usage": usage}}))


def test_usage_null_deletes_the_key(tmp_path):
    assert load_adapter(project(tmp_path, {"claude": {"usage": None}}), "claude").usage == {}


@pytest.mark.parametrize("text, now, year", [
    ("resets Jan 2, 11am", datetime(2026, 12, 24, tzinfo=timezone.utc), 2027),
    ("resets Dec 30, 11am", datetime(2026, 12, 24, tzinfo=timezone.utc), 2026),
    ("resets Dec 24, 11am", datetime(2026, 12, 25, tzinfo=timezone.utc), 2026),
    ("resets Jan 2, 2026, 11am", datetime(2026, 12, 24, tzinfo=timezone.utc), 2026)])
def test_resume_date_without_a_year_at_the_end_of_the_year(text, now, year):
    assert parse_resume(text, now, timezone.utc).year == year


# ---------------------------------------------------------------------- continuable team review (teamreview-loop T§2)

TEAMREVIEW_KEYS = ("teamreview", "teamreview_keep", "teamreview_continue")
TR = ["claude", "-p", "{model}", "{effort}"]
KEEP = TR + ["--session-id", "{partner_session}"]
CONTINUE = TR + ["--resume", "{session}"]


def templates(adapter):
    return tuple(getattr(adapter, key) for key in TEAMREVIEW_KEYS)


def test_shipped_continuable_teamreview_templates(shipped):
    claude, codex, devin = (load_adapter(None, name) for name in ("claude", "codex", "devin"))
    read_only = ["--permission-mode", "plan", "--disallowedTools", "Edit,Write,NotebookEdit"]
    for argv in (claude.teamreview_keep, claude.teamreview_continue):
        assert argv[-4:] == read_only and "--no-session-persistence" not in argv  # --disallowedTools stays last
    assert expand(claude.teamreview_keep, model="m", effort="low", partner_session="p")[2:4] == ["--session-id", "p"]
    assert expand(claude.teamreview_continue, model="m", effort="low", session="s")[2:4] == ["--resume", "s"]
    for argv in (codex.teamreview_keep, codex.teamreview_continue):
        assert argv[:4] == ["codex", "exec", "--sandbox", "read-only"] and "--ephemeral" not in argv
        assert "--json" in argv and argv[argv.index("--output-last-message") + 1] == "{report}"
    assert codex.teamreview_continue[4:6] == ["resume", "{session}"]
    assert (devin.teamreview_keep, devin.teamreview_continue) == (devin.partner, devin.partner_continue)
    # analysis keeps its templates
    assert "--no-session-persistence" in claude.teamreview and "--ephemeral" in codex.teamreview


@pytest.mark.parametrize("key, argv", [
    ("teamreview_keep", TR + ["{session}"]),
    ("teamreview_keep", TR + ["{bogus}"]),
    ("teamreview_keep", ["claude", "-p", "{effort}"]),
    ("teamreview_keep", ["claude", "-p", "{model}"]),
    ("teamreview_keep", TR + ["{model}"]),
    ("teamreview_keep", TR + ["{report}", "{report}"]),
    ("teamreview_keep", TR + ["{partner_session}", "{partner_session}"]),
    ("teamreview_keep", TR + ["{export}", "{export}"]),
    ("teamreview_keep", "claude"),
    ("teamreview_continue", TR),  # no {session}
    ("teamreview_continue", CONTINUE + ["{partner_session}"]),
    ("teamreview_continue", CONTINUE + ["{session}"]),
    ("teamreview_continue", CONTINUE + ["{report}", "{report}"]),
    ("teamreview_continue", CONTINUE + ["{export}", "{export}"]),
    ("teamreview_continue", ["claude", "{effort}", "{session}"]),
    ("teamreview_continue", ["claude", "{model}", "{session}"]),
])
def test_continuable_teamreview_placeholders_are_validated(tmp_path, shipped, key, argv):
    assert refused(checkout=project(tmp_path, {"claude": {key: argv}}))


def test_continuable_teamreview_templates_need_no_full_access(tmp_path, shipped):
    layer = {"teamreview": TR, "teamreview_keep": KEEP + ["{report}", "{export}"],
             "teamreview_continue": CONTINUE + ["{report}", "{export}"]}
    adapter = load_adapter(project(tmp_path, {"claude": layer}), "claude")
    assert not adapters.has_full_access(adapter, adapter.teamreview_keep)


def test_continuable_teamreview_templates_of_an_effort_in_model_adapter(tmp_path, agent_path):
    change = {"teamreview_continue": ["devin", "--model", "{model}", "-r", "{session}"]}
    assert load_adapter(project(tmp_path, {"devin": change}), "devin").teamreview_continue == change["teamreview_continue"]


@pytest.mark.parametrize("given", [(), ("teamreview",), ("teamreview_keep",), ("teamreview_continue",),
                                   ("teamreview", "teamreview_keep"), ("teamreview_keep", "teamreview_continue"),
                                   TEAMREVIEW_KEYS])
def test_one_override_layer_clears_the_dependent_teamreview_templates(tmp_path, shipped, given):
    base = dict(zip(TEAMREVIEW_KEYS, templates(load_adapter(None, "claude"))))
    mine = dict(zip(TEAMREVIEW_KEYS, (TR, KEEP, CONTINUE)))
    expected = {key: mine[key] if key in given else base[key] for key in TEAMREVIEW_KEYS}
    if "teamreview" in given:
        expected.update({key: [] for key in TEAMREVIEW_KEYS[1:] if key not in given})
    elif "teamreview_keep" in given and "teamreview_continue" not in given:
        expected["teamreview_continue"] = []
    adapter = load_adapter(project(tmp_path, {"claude": {key: mine[key] for key in given}}), "claude")
    assert templates(adapter) == tuple(expected.values())


@pytest.mark.parametrize("layer", [
    {"teamreview": TR, "teamreview_continue": CONTINUE},  # nothing keeps the conversation to continue
    {"teamreview_keep": [], "teamreview_continue": CONTINUE},
    {"teamreview_keep": None, "teamreview_continue": CONTINUE},
    {"teamreview": [], "teamreview_keep": KEEP},
])
def test_teamreview_templates_without_what_they_depend_on_are_refused(tmp_path, shipped, layer):
    assert refused(checkout=project(tmp_path, {"claude": layer}))


@pytest.mark.parametrize("layer", [{"teamreview": []}, {"teamreview": None}])
def test_removing_the_teamreview_template_removes_the_other_two(tmp_path, shipped, layer):
    assert templates(load_adapter(project(tmp_path, {"claude": layer}), "claude")) == ([], [], [])


def test_removing_the_keeping_template_removes_the_continuation(tmp_path, shipped):
    adapter = load_adapter(project(tmp_path, {"claude": {"teamreview_keep": []}}), "claude")
    assert adapter.teamreview and (adapter.teamreview_keep, adapter.teamreview_continue) == ([], [])


@pytest.mark.parametrize("change, expected", [
    ({"teamreview": TR + ["-x"]}, (TR + ["-x"], [], [])),
    ({"teamreview_keep": KEEP + ["-x"]}, (TR, KEEP + ["-x"], [])),
    ({"teamreview_continue": CONTINUE + ["-x"]}, (TR, KEEP, CONTINUE + ["-x"])),
])
def test_a_later_layer_changes_one_teamreview_template(tmp_path, shipped, isolated_home, change, expected):
    user_file(isolated_home, {"claude": {"teamreview": TR, "teamreview_keep": KEEP, "teamreview_continue": CONTINUE}})
    assert templates(load_adapter(project(tmp_path, {"claude": change}), "claude")) == expected


# ---------------------------------------------------------------------- unsaved team review arguments (card-cost T§5.2)

@pytest.mark.parametrize("harness, unsaved", [
    ("claude", ["--no-session-persistence"]), ("codex", ["--ephemeral"]), ("devin", [])])
def test_shipped_unsaved_teamreview_arguments(shipped, harness, unsaved):
    adapter = load_adapter(None, harness)
    assert adapter.teamreview_unsaved == unsaved
    for arg in unsaved:
        assert arg in adapter.teamreview
        assert arg not in adapter.teamreview_keep and arg not in adapter.teamreview_continue
    expected = list(adapter.teamreview)
    for arg in unsaved:
        expected.remove(arg)
    assert saved_teamreview(adapter) == expected


def test_an_override_without_the_unsaved_arguments_is_returned_as_it_is(tmp_path, shipped):
    adapter = load_adapter(project(tmp_path, {"claude": {"teamreview": TR}}), "claude")
    assert saved_teamreview(adapter) == TR


@pytest.mark.parametrize("value", ["--ephemeral", [""], [1], [None], {}, ["a\x00b"]])
def test_invalid_unsaved_teamreview_arguments(tmp_path, shipped, value):
    assert "teamreview_unsaved" in refused(project(tmp_path, {"claude": {"teamreview_unsaved": value}}))


def test_agy_screen_classification_and_submitted_prompt():
    adapter = load_adapter(None, "agy")
    ready = (SCREENS / "ready__agy_composer.txt").read_text()
    working = (SCREENS / "working__agy_generating.txt").read_text()
    trust_screen = (SCREENS / "trust__agy_workspace.txt").read_text()
    assert classify(adapter, ready).state == "ready"
    assert classify(adapter, working).state == "working"
    assert adapters.last_submitted_prompt(adapter, working) == "Implement the task"
    trust = classify(adapter, trust_screen + "\n? for shortcuts")
    assert trust.state == "trust"
    assert trust.answer == ["Enter"]
    assert adapters.last_submitted_prompt(adapter, "> earlier\n> resume\n> \n") == "resume"


@pytest.mark.parametrize("fixture, row, reset", [
    ("limit__agy_quota_dialog", "  Wait until quota resets 10:16 PM", "10:16 PM"),
    ("limit__agy_quota_limit", "⚠ You've reached your Google AI Pro quota limit. Resets 3:16 AM.", "3:16 AM"),
])
def test_agy_quota_classification_names_the_row_that_states_the_reset(shipped, fixture, row, reset):
    """agy-quota-resume T§1: the row of the blocking limit, without the menu and footer text joined to it."""
    adapter = load_adapter(None, "agy")
    result = classify(adapter, (SCREENS / f"{fixture}.txt").read_text())
    assert (result.state, result.limit_row) == ("limit", row)
    assert adapters.limit_line(adapter, row)
    assert agy_quota_resume.reset_token(result.limit_row) == reset


def test_agy_resume_echo_is_told_from_a_draft_of_the_same_text(shipped):
    """agy-quota-resume T§4, on the live captures: a submitted `resume` is the last prompt, a draft is not."""
    adapter = load_adapter(None, "agy")
    echo = (SCREENS / "working__agy_quota_resume_echo.txt").read_text()
    draft = (SCREENS / "unknown__agy_quota_resume_draft.txt").read_text()
    assert adapters.last_submitted_prompt(adapter, echo) == "resume"
    assert adapters.last_submitted_prompt(adapter, draft) != "resume"
    assert classify(adapter, echo).limit_row is None and classify(adapter, draft).limit_row is None


@pytest.mark.parametrize("hour, expected_day", [(20, 30), (23, 31)])
def test_agy_quota_menu_limit_reset_and_freshness(shipped, hour, expected_day):
    adapter = load_adapter(None, "agy")
    zone = ZoneInfo("Europe/Rome")
    now = datetime(2026, 12, 30, hour, tzinfo=zone)
    screen = (SCREENS / "limit__agy_quota_dialog.txt").read_text()
    result = classify(adapter, screen, tail_lines=30, now=now, tz=zone)
    assert result.state == "limit"
    assert result.resume_at == datetime(2026, 12, expected_day, 22, 16, tzinfo=zone)
    assert result.limit_resumes == 0


@pytest.mark.parametrize("warning", ["⚠", "⚠️"])
def test_agy_quota_warning_closed_and_resumed(shipped, warning):
    adapter = load_adapter(None, "agy")
    zone = ZoneInfo("Europe/Rome")
    now = datetime(2026, 12, 30, 20, tzinfo=zone)
    line = f"{warning} You've reached your Google AI Pro quota limit. Resets 10:16 PM."
    result = classify(adapter, line + "\n> \n? for shortcuts", now=now, tz=zone)
    assert result.state == "limit"
    assert result.resume_at == datetime(2026, 12, 30, 22, 16, tzinfo=zone)
    assert classify(adapter, line + "\n> resume\n> \n? for shortcuts", now=now, tz=zone).state == "ready"
    assert classify(adapter, line + "\n> resume\nGenerating...", now=now, tz=zone).state == "working"


def test_agy_quota_menu_requires_reset_time_and_ignores_prose(shipped):
    adapter = load_adapter(None, "agy")
    zone = ZoneInfo("Europe/Rome")
    now = datetime(2026, 12, 30, 20, tzinfo=zone)
    for screen in ("The agent mentioned a quota limit reached during its response.",
                   "  Wait until quota resets sometime later"):
        assert classify(adapter, screen, now=now, tz=zone).state != "limit"
    result = classify(adapter, "  Wait until quota resets Jan 2, 2027 10:16 PM",
                      now=now, tz=zone)
    assert result.state == "limit"
    assert result.resume_at == datetime(2027, 1, 2, 22, 16, tzinfo=zone)


@pytest.mark.parametrize("reset", [
    "99:99",
    "24:00",
    "12:60 PM",
    "13:16 PM",
    "10:16 pmish",
    "janitor 2 10:16 PM",
    "Jan 32 10:16 PM",
])
def test_agy_quota_menu_rejects_malformed_reset(shipped, reset):
    adapter = load_adapter(None, "agy")
    now = datetime(2026, 12, 30, 20, tzinfo=ZoneInfo("Europe/Rome"))
    result = classify(adapter, f"  Wait until quota resets {reset}", now=now, tz=now.tzinfo)
    assert result.state != "limit"


@pytest.mark.parametrize("reset, expected", [
    ("00:16", datetime(2026, 12, 31, 0, 16)),
    ("23:59", datetime(2026, 12, 30, 23, 59)),
    ("12 AM", datetime(2026, 12, 31, 0, 0)),
    ("January 2, 2027 at 10:16 PM", datetime(2027, 1, 2, 22, 16)),
    ("Sept 2, 2027 10:16 PM", datetime(2027, 9, 2, 22, 16)),
])
def test_agy_quota_menu_valid_reset_with_following_row(shipped, reset, expected):
    adapter = load_adapter(None, "agy")
    zone = ZoneInfo("Europe/Rome")
    now = datetime(2026, 12, 30, 20, tzinfo=zone)
    screen = f"  Wait until quota resets {reset}\n? for shortcuts"
    result = classify(adapter, screen, now=now, tz=zone)
    assert result.state == "limit"
    assert result.resume_at == expected.replace(tzinfo=zone)


@pytest.mark.parametrize("warning", ["⚠", "⚠️", ""])
@pytest.mark.parametrize("hour, expected", [
    (2, datetime(2026, 12, 31, 3, 16, tzinfo=ZoneInfo("Europe/Rome"))),
    (4, datetime(2027, 1, 1, 3, 16, tzinfo=ZoneInfo("Europe/Rome"))),
])
def test_agy_captured_quota_notice_reset(shipped, warning, hour, expected):
    adapter = load_adapter(None, "agy")
    zone = ZoneInfo("Europe/Rome")
    screen = (SCREENS / "limit__agy_quota_limit.txt").read_text()
    prefix = "⚠ "
    assert screen.startswith(prefix)
    screen = (f"{warning} " if warning else "") + screen[len(prefix):]
    result = classify(adapter, screen, tail_lines=30,
                      now=datetime(2026, 12, 31, hour, tzinfo=zone), tz=zone)
    assert (result.state, result.resume_at, result.limit_resumes) == ("limit", expected, 0)
    assert adapters.partner_failure(adapter, screen) == "usage_limit"


def test_agy_captured_quota_notice_freshness_and_prose(shipped):
    adapter = load_adapter(None, "agy")
    screen = (SCREENS / "limit__agy_quota_limit.txt").read_text()
    rule = "─" * 10
    position = screen.index(rule)
    stale = screen[:position] + "> resume\n" + screen[position:]
    fresh = "> resume\n" + screen
    prose = screen.replace("⚠ ", "The agent quoted ⚠ ", 1)
    zone = ZoneInfo("Europe/Rome")
    now = datetime(2026, 12, 31, 2, tzinfo=zone)
    assert classify(adapter, stale, now=now, tz=zone).state == "ready"
    result = classify(adapter, fresh, now=now, tz=zone)
    assert (result.state, result.limit_resumes) == ("limit", 0)
    assert classify(adapter, prose, now=now, tz=zone).state == "ready"
    assert adapters.partner_failure(adapter, prose) is None


@pytest.mark.parametrize("warning", ["⚠", "⚠️"])
def test_agy_warning_prefix_stays_on_its_row(shipped, warning):
    adapter = load_adapter(None, "agy")
    diagnostic = "  You've reached your Google AI Pro quota limit. Resets 3:16 AM."
    text = f"{warning}\n{diagnostic}"
    matches = [re.search(pattern, text, adapters._FLAGS) for pattern in adapter.limit_lines]
    diagnostic_start = len(warning) + 1
    assert any(match and match.start() == diagnostic_start for match in matches)
    assert all(not match or match.start() >= diagnostic_start for match in matches)


@pytest.mark.parametrize("harness, lead_in", [
    ("agy", ""),
    ("claude", "one two three "),
    ("codex", "one two three "),
    ("devin", ""),
])
def test_agy_warning_prefix_is_specific_to_agy(shipped, harness, lead_in):
    prefix = load_adapter(None, harness).limit_line_prefix
    assert re.fullmatch(prefix, f"  {lead_in}")
    for warning in ("⚠", "⚠️"):
        assert bool(re.fullmatch(prefix, f"  {warning}")) == (harness == "agy")
        # Use the entire generic word allowance so it cannot hide a rule
        # that consumes the warning marker separately.
        assert bool(re.fullmatch(prefix, f"  {warning} {lead_in}")) == (harness == "agy")


# ---------------------------------------------------------------------- agy quota groups (agy-quota-groups T§2, T§3)

AGY_MODELS_TSV = Path(__file__).parent / "fixtures" / "models" / "agy-models.tsv"
AGY_GEMINI_TSV = "tests/fixtures/models/agy-gemini-models.tsv"


def _add_user_override(home: Path, agents: dict) -> None:
    path = home / ".config" / "kankan" / "agents.json"
    current = json.loads(path.read_text()) if path.exists() else {}
    current.update(agents)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(current))


def _fake_agy_run(monkeypatch, stdout: str, version: str = "fake-v2"):
    """Fake ``subprocess.run`` for ``agy`` catalog probes, recording every call."""
    import subprocess
    calls: list[list[str]] = []

    def run(argv, **kwargs):
        calls.append(list(argv))
        if list(argv) == ["agy", "models"]:
            return subprocess.CompletedProcess(argv, 0, stdout, "")
        if list(argv) == ["agy", "--version"]:
            return subprocess.CompletedProcess(argv, 0, f"{version}\n", "")
        raise AssertionError(f"unexpected command: {argv}")

    monkeypatch.setattr(model_catalog.subprocess, "run", run)
    return calls


def test_agy_fixture_catalog_splits_between_agy_and_agy3p(agent_path):
    from tests.helpers import enable_agy

    enable_agy(agent_path)
    assert adapters.program("agy") == "agy"
    assert adapters.program("agy3p") == "agy"
    assert adapters.program("claude") == "claude"
    assert adapters.program_harnesses("agy") == ["agy", "agy3p"]
    assert adapters.program_harnesses("agy3p") == ["agy", "agy3p"]

    agy = load_adapter(None, "agy")
    agy3p = load_adapter(None, "agy3p")
    cached = model_catalog.cached("agy")
    assert cached is not None
    assert (agy.label_color, agy3p.label_color) == ("yellow", "yellow_dark")
    assert (agy.quota_group, agy3p.quota_group) == ("gemini", "3p")
    assert not (set(agy.models) & set(agy3p.models))
    assert set(agy.models) | set(agy3p.models) == set(cached["models"])
    assert "orchestrator" in agy.models and "orchestrator" not in agy3p.models
    assert "gemini-helium-xhigh" in agy.models
    assert set(agy3p.models) == {"claude-opus-5-5-high", "claude-sonnet-5-5-medium"}
    assert all(item.name.startswith("agy-") for item in model_catalog.offered_types(agy))
    assert all(item.name.startswith("agy3p-") for item in model_catalog.offered_types(agy3p))

    gemini_group = ("gemini-4-neon-xhigh", "gemma-3-high", "Gemma.3-high",
                    "orchestrator", "gemini-pro-orchestrator-neon", "orchestrator-neon")
    other_group = ("claude-opus-5-5-high", "gpt-6-high", "other-model-low")
    claude = load_adapter(None, "claude")
    for uid in gemini_group:
        assert adapters.in_group(agy, uid) and not adapters.in_group(agy3p, uid)
        assert adapters.in_group(claude, uid)
    for uid in other_group:
        assert not adapters.in_group(agy, uid) and adapters.in_group(agy3p, uid)
        assert adapters.in_group(claude, uid)


def test_agy3p_inheritance_overrides_null_deletion_drop_and_order(tmp_path, isolated_home, agent_path):
    from tests.helpers import enable_agy

    enable_agy(agent_path)
    all_types = adapter_types(None, installed_only=False)
    installed_types = adapter_types(None, installed_only=True)
    assert all_types.index("agy3p") == all_types.index("agy") + 1
    assert installed_types.index("agy3p") == installed_types.index("agy") + 1
    assert adapters.optional_harness("agy3p") is True

    _add_user_override(isolated_home, {
        "agy": {"ready": ["user-ready"], "working": ["user-working"]},
        "agy3p": {"working": ["user-3p-working"], "usage": None, "skills_dir": None,
                  "prompt_cache": {"lifetime_minutes": None}},
    })
    checkout = project(tmp_path, {
        "agy": {"ready": ["proj-ready"], "working": ["proj-working"], "skills_dir": "~/shared",
                "prompt_cache": {"lifetime_minutes": 20}},
        "agy3p": {"ready": ["proj-3p-ready"]},
    })
    agy = load_adapter(checkout, "agy")
    agy3p = load_adapter(checkout, "agy3p")
    assert agy.ready == ["proj-ready"] and agy.working == ["proj-working"]
    assert agy.skills_dir == "~/shared" and agy.usage
    assert agy.prompt_cache["lifetime_minutes"] == 20
    # agy3p inherits the project agy override, applies its own user/project layers, and deletes inherited keys with null
    assert agy3p.ready == ["proj-3p-ready"] and agy3p.working == ["user-3p-working"]
    assert agy3p.skills_dir == "" and agy3p.usage == {}
    # null deletes the inherited 20 (from project's agy override), leaving the field default (30)
    assert agy3p.prompt_cache["lifetime_minutes"] == adapters.DEFAULT_PROMPT_CACHE["lifetime_minutes"] == 30
    assert agy3p.prompt_cache["expiry"] == "estimated"
    assert adapters.has_shipped_full_access("agy3p", agy3p.partner)

    # an agy override with no agy3p override reaches both
    only_parent = project(tmp_path, {"agy": {"ready": ["shared-ready"]}})
    assert load_adapter(only_parent, "agy").ready == ["shared-ready"]
    assert load_adapter(only_parent, "agy3p").ready == ["shared-ready"]

    # agy3p: null drops only agy3p
    drop_child = project(tmp_path, {"agy3p": None})
    assert "agy" in adapter_types(drop_child, installed_only=False)
    assert "agy3p" not in adapter_types(drop_child, installed_only=False)
    assert "no adapter defined" in refused(checkout=drop_child, harness="agy3p")

    # agy: null drops both
    drop_parent = project(tmp_path, {"agy": None})
    assert "agy" not in adapter_types(drop_parent, installed_only=False)
    assert "agy3p" not in adapter_types(drop_parent, installed_only=False)
    assert "no adapter defined" in refused(checkout=drop_parent, harness="agy")
    assert "no adapter defined" in refused(checkout=drop_parent, harness="agy3p")


@pytest.mark.parametrize("override", [
    {"agy3p": {"based_on": "claude"}},
    {"agy": {"based_on": "claude"}},
    {"custom": {"based_on": "agy"}},
    {"agy3p": {"based_on": None}},
])
def test_based_on_override_is_refused(tmp_path, override):
    assert "based_on" in refused(checkout=project(tmp_path, override), harness=next(iter(override)))


@pytest.mark.parametrize("bad_uid, bad_harness, good_harness", [
    ("claude-opus-5-5-high", "agy3p", "agy"),
    ("gemini-4-neon-xhigh", "agy", "agy3p"),
])
def test_invalid_agy_names_entry_stops_only_its_harness_and_keeps_refresh(
        isolated_home, agent_path, monkeypatch, bad_uid, bad_harness, good_harness):
    from tests.helpers import enable_agy

    enable_agy(agent_path)
    _add_user_override(isolated_home, {"agy": {"names": {bad_uid: {"name": "Bad-Name"}}}})
    assert load_adapter(None, good_harness).type == good_harness
    refused(harness=bad_harness)
    assert load_adapter(None, bad_harness, names=False).type == bad_harness

    calls = _fake_agy_run(monkeypatch, AGY_MODELS_TSV.read_text())
    refreshed = model_catalog.refresh(None, "agy", force=True)
    assert refreshed["source"] == "command"
    assert calls.count(["agy", "models"]) == 1
    assert model_catalog.refresh(None, "agy3p", force=True)["models"] == refreshed["models"]
    assert calls.count(["agy", "models"]) == 1


@pytest.mark.parametrize("bad_uid, expected_synced", [
    (None, ["agy", "agy3p"]),
    ("claude-opus-5-5-high", ["agy"]),
    ("gemini-4-neon-xhigh", ["agy3p"]),
])
def test_dispatcher_catalog_refresh_runs_agy_models_once_and_survives_invalid_name(
        git_repo, fake_trello, monkeypatch, isolated_home, agent_path, bad_uid, expected_synced):
    import time
    from kankan import dispatcher, settings_setup
    from tests.helpers import bind_project, enable_agy

    enable_agy(agent_path)
    if bad_uid is not None:
        _add_user_override(isolated_home, {"agy": {"names": {bad_uid: {"name": "Bad-Name"}}}})
    old = time.time_ns() - (dispatcher.CATALOG_DAY_SECONDS + 3600) * 10**9
    cached = model_catalog.cached("agy")
    assert cached is not None
    # write directly: model_catalog._save keeps an entry whose observed_at is newer
    model_catalog.cache_path("agy").write_text(json.dumps({**cached, "ok_at": old, "observed_at": old}))
    age = model_catalog.catalog_age_seconds("agy")
    assert age is not None and age >= dispatcher.CATALOG_DAY_SECONDS
    proj = bind_project(git_repo, fake_trello, monkeypatch)
    monkeypatch.setattr(dispatcher, "_CATALOG_TRIED", {})
    monkeypatch.setattr(dispatcher, "_CATALOG_RUNNING", {})
    monkeypatch.setattr(dispatcher, "_CATALOG_SYNCED", {})
    synced: list[str] = []
    monkeypatch.setattr(settings_setup, "sync_catalog", lambda project, harness: synced.append(harness) or True)
    calls = _fake_agy_run(monkeypatch, AGY_MODELS_TSV.read_text())

    thread = dispatcher.catalog_refresh(proj)
    assert thread is not None
    thread.join(30)
    assert calls.count(["agy", "models"]) == 1
    assert synced == expected_synced


def test_valid_claude_name_gives_agy3p_type_and_maker_does_not_move_model(isolated_home, agent_path):
    from tests.helpers import enable_agy

    enable_agy(agent_path)
    _add_user_override(isolated_home, {"agy": {"names": {"claude-opus-5-5-high": {"name": "myopus", "maker": "google"}}}})
    agy = load_adapter(None, "agy")
    agy3p = load_adapter(None, "agy3p")
    selected = model_catalog.parse_type("agy3p-myopus-high", {"agy": agy, "agy3p": agy3p})
    assert selected.model == "claude-opus-5-5-high"
    assert agy3p.models["claude-opus-5-5-high"]["maker"] == "google"
    assert "claude-opus-5-5-high" not in agy.models
    assert "claude-opus-5-5-high" not in agy.unlisted_names


def test_gemini_only_account_hides_agy3p_until_catalog_gains_a_model(agent_path):
    import time
    from kankan import agy_catalog
    from tests.helpers import enable_agy

    enable_agy(agent_path, catalog=AGY_GEMINI_TSV)
    assert "agy" in adapter_types(None)
    assert "agy3p" not in adapter_types(None)
    assert "agy3p" in adapter_types(None, installed_only=False)
    assert adapters.absent_harness(None, "agy3p")

    enable_agy(agent_path)
    types = adapter_types(None)
    assert types.index("agy3p") == types.index("agy") + 1
    assert not adapters.absent_harness(None, "agy3p")

    # an unnamed Claude model alone also makes agy3p known (T§2)
    models, skipped, colliding, unnamed = agy_catalog.parse_all("gemini-4-flash-high\tFlash\nclaude--bad\tBad\n")
    model_catalog._save("agy", {
        "version": "fake-v1", "source": "command", "models": models, "observed_at": time.time_ns(),
        "protocol": "agy-tsv", "skipped": [list(row) for row in skipped],
        "colliding": colliding, "unnamed": unnamed, "ok_at": time.time_ns(),
    })
    assert "agy3p" in adapter_types(None)


@pytest.mark.parametrize("parent, child, missing", [
    ("missing-agy", sys.executable, "missing-agy"),
    ("missing-agy", "missing-agy3p", "missing-agy"),
    (sys.executable, "missing-agy3p", "missing-agy3p"),
])
@pytest.mark.parametrize("required", [None, "agy", "agy3p"])  # the entry whose configuration says `optional: false`
def test_agy3p_needs_both_commands(isolated_home, agent_path, parent, child, missing, required):
    from types import SimpleNamespace
    from kankan import boardsettings
    from tests.helpers import enable_agy

    enable_agy(agent_path)
    full_access = "--dangerously-skip-permissions"
    agents = {"agy": {"command": [parent, full_access]}, "agy3p": {"command": [child, full_access]}}
    if required:
        agents[required]["optional"] = False
    _add_user_override(isolated_home, agents)

    assert "agy3p" not in adapter_types(None)
    assert "agy3p" in adapter_types(None, installed_only=False)
    # whichever command is missing, the models are not what is missing
    assert not adapters.lacks_models(None, "agy3p")
    assert adapters.absent_reason(None, "agy3p") == "the agy3p harness is not installed"
    assert boardsettings._program(SimpleNamespace(main_checkout=None), "agy3p") == missing


@pytest.mark.parametrize("catalog, expected", [
    ("uninstalled", "the agy3p harness is not installed"),
    (None, "agy's catalog has not been read yet"),
    (AGY_GEMINI_TSV, "the agy3p harness is not available: Antigravity offers no Claude or GPT model to this account"),
])
def test_agy3p_refusals_in_parse_type(agent_path, catalog, expected):
    from tests.helpers import enable_agy

    if catalog != "uninstalled":
        enable_agy(agent_path, catalog=catalog)
    with pytest.raises(KankanError) as error:
        model_catalog.parse_type("agy3p-opus55-high", {})
    assert error.value.status is Status.CONFIG_ERROR
    assert error.value.message == expected


def test_refresh_for_doctor_agy3p_is_none(tmp_path, agent_path, monkeypatch):
    from tests.helpers import enable_agy

    enable_agy(agent_path)
    cache = model_catalog.cache_path("agy")
    saved = cache.read_bytes()
    run = FakeRun(monkeypatch, {})
    assert model_catalog.refresh_for_doctor(tmp_path, "agy3p") is None
    assert run.calls == []
    assert cache.read_bytes() == saved
