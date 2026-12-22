"""Implementation order and overlapping cards (workflow technical §12): affected files, glob intersection, the
dispatch rule and the path matcher shared with the verification policy (§10.2)."""
import json
import subprocess

import pytest

from kankan import overlap
from kankan.overlap import OverlapInput, affected_files, parse_affected_files, patterns_overlap, path_matches
from tests.conftest import git

# ---------------------------------------------------------------------- glob intersection (§12.4, §21)

OVERLAP_CASES = [
    # literal paths
    ("kankan/launcher.py", "kankan/launcher.py", True),
    ("kankan/launcher.py", "kankan/cards.py", False),
    ("kankan/launcher.py", "kankan", False),
    ("kankan", "kankan/launcher.py", False),
    # the example of §21: some path (src/auth/api.py) matches both
    ("src/*/api.py", "src/auth/*.py", True),
    ("src/auth/*.py", "src/*/api.py", True),
    ("src/*/api.py", "src/auth/models.py", False),
    ("src/*/api.py", "src/a/b/api.py", False),  # `*` never crosses `/`
    ("src/*.py", "src/a/b.py", False),
    # `*`, `?` and literals inside one segment
    ("a*", "*b", True),  # ab
    ("a*c", "*b*", True),  # abc
    ("*.py", "*.md", False),
    ("*.py", "test_*.py", True),
    ("a?c", "ab?", True),
    ("a?c", "abbc", False),
    ("?", "ab", False),
    ("*", "x", True),
    ("test_*.py", "tests", False),
    ("*x*y*", "*y*x*", True),  # xyx has an x before a y and a y before an x
    # classes
    ("[ab].py", "[bc].py", True),
    ("[ab].py", "[cd].py", False),
    ("[a-c].py", "[b-d].py", True),
    ("[a-c].py", "[d-f].py", False),
    ("[!a].py", "a.py", False),
    ("[!a].py", "b.py", True),
    ("[!a].py", "[!b].py", True),
    ("[^a]x", "ax", False),
    ("[ab]*", "c*", False),
    ("[ab]*", "b*", True),
    ("[]a]x", "]x", True),
    ("[a-c]", "?", True),
    ("[!a-z]", "[a-z]", False),
    ("[!a-y]", "[a-z]", True),  # z
    # the multi-segment `**`
    ("**", "**", True),
    ("**", "a/b/c.py", True),
    ("**", "a", True),
    ("**/x.py", "a/b/x.py", True),
    ("**/x.py", "x.py", True),  # zero segments
    ("**/x.py", "a/b/y.py", False),
    ("docs/**", "docs/a/b.md", True),
    ("docs/**", "docs", True),
    ("docs/**", "src/**", False),
    ("**/*.py", "**/*.md", False),
    ("**/*.py", "src/**/test_*.py", True),
    ("src/**/api.py", "src/auth/*.py", True),
    ("src/**/api.py", "src/x/y/z/api.py", True),
    ("src/**/api.py", "lib/**/api.py", False),
    ("a/**/b", "a/b", True),
    ("a/**/b", "a/c/b", True),
    ("a/**/b/**", "a/x/b/y/z", True),
    ("a/**/b", "a/c/d", False),
    ("**/a/**", "**/b/**", True),  # x/a/b/y matches both
    ("a/**/**/b", "a/b", True),
    ("**/**", "x/y", True),
    ("a**b", "a/b", False),  # `**` inside a segment is not a multi-segment wildcard
    ("a**b", "axxb", True),
    # empty patterns
    ("", "", True),
    ("", "a", False),
    ("", "**", True),
]


@pytest.mark.parametrize("first, second, expected", OVERLAP_CASES, ids=lambda value: repr(value))
def test_glob_overlap_cases(first, second, expected):
    assert patterns_overlap(first, second) is expected
    assert patterns_overlap(second, first) is expected  # symmetric


def test_segment_overlap_is_exact_for_interleaved_stars():
    assert not patterns_overlap("*x", "*y")
    assert patterns_overlap("*x", "y*")  # yx
    assert not patterns_overlap("?x", "x??")  # lengths 2 and 3 never meet


def test_a_long_run_of_stars_stays_fast():
    assert patterns_overlap("*a*" * 12 + "z", "*" + "b*" * 12 + "z")  # bounded by the product of the lengths
    assert patterns_overlap("**/" * 8 + "x.py", "**/" * 8 + "*.py")


@pytest.mark.parametrize("pattern, path, expected", [
    ("docs/**", "docs/a/b.md", True),
    ("docs/**", "src/a.md", False),
    ("*.md", "README.md", True),
    ("*.md", "docs/README.md", False),  # `*` does not cross `/`
    ("**/*.md", "docs/deep/README.md", True),
    ("**/*.md", "README.md", True),
    ("aispecs/**", "aispecs/v0.2/workflow_spec_technical.md", True),
    ("src/*/api.py", "src/auth/api.py", True),
    ("src/*/api.py", "src/auth/x/api.py", False),
    ("[ab].txt", "a.txt", True),
    ("[ab].txt", "c.txt", False),
    ("a?c", "abc", True),
    ("README", "README", True),
    ("README", "README.md", False),
])
def test_path_matches_is_the_pathspec_matcher_of_the_policy(pattern, path, expected):
    assert path_matches(pattern, path) is expected


def test_path_matches_treats_the_path_literally():
    assert path_matches("a/*.py", "a/[x].py") is True  # the path's own brackets are characters, not a class
    assert path_matches("a/x.py", "a/*.py") is False  # and its star is not a wildcard


def test_leading_dot_slash_and_double_slashes_are_ignored():
    assert patterns_overlap("./src/a.py", "src/a.py")
    assert patterns_overlap("src//a.py", "src/a.py")


# ---------------------------------------------------------------------- affected files (§12.2)

PLAN = """# Plan

Some text.

## Affected files
- kankan/launcher.py
- `tests/test_*.py`
* ./docs/guide.md
  + indented/item.py
-nospace.py
Prose between items is ignored.
- ``
- ./
-   spaced/name.py

## Next section
- not/this.py
"""


def test_affected_files_parsing():
    assert parse_affected_files(PLAN) == ["kankan/launcher.py", "tests/test_*.py", "docs/guide.md", "indented/item.py",
                                          "spaced/name.py"]


@pytest.mark.parametrize("text, expected", [
    ("# Plan\n\nno section\n- a.py\n", []),
    ("## Affected files\n", []),
    ("## Affected files\n\n## Next\n- a.py\n", []),
    ("## Affected files   \n- a.py\n", ["a.py"]),  # trailing spaces are stripped
    ("### Affected files\n- a.py\n", []),
    ("## Affected Files\n- a.py\n", []),
    ("## Affected files\n- a.py\n#hashtag\n- b.py\n", ["a.py"]),  # the next line starting with `#` ends the section
    ("## Affected files\r\n- a.py\r\n- `b.py`\r\n", ["a.py", "b.py"]),
    ("## Affected files\n- ``x``\n", ["`x`"]),  # one pair of backticks only
    ("## Affected files\n- `unclosed\n- closed`\n", ["`unclosed", "closed`"]),
    ("intro\n## Affected files\n- first.py\n## Affected files\n- second.py\n", ["first.py"]),
])
def test_affected_files_parsing_edges(text, expected):
    assert parse_affected_files(text) == expected


def _commit_plan(repo, branch, text, path="aiplans/plan.md"):
    git(repo, "checkout", "-q", "-B", branch)
    (repo / path).parent.mkdir(parents=True, exist_ok=True)
    (repo / path).write_text(text)
    git(repo, "add", path)
    git(repo, "commit", "-q", "-m", f"plan on {branch}")
    return git(repo, "rev-parse", "HEAD")


def test_affected_files_reads_the_committed_plan_and_caches_by_blob(git_repo, tmp_path):
    cache = tmp_path / "state" / "affected-files.json"
    tip = _commit_plan(git_repo, "card-a", PLAN)
    (git_repo / "aiplans/plan.md").write_text("## Affected files\n- uncommitted.py\n")  # the worktree is never read
    assert affected_files(git_repo, tip, "aiplans/plan.md", cache)[:2] == ["kankan/launcher.py", "tests/test_*.py"]
    blob = git(git_repo, "rev-parse", f"{tip}:aiplans/plan.md")
    assert list(json.loads(cache.read_text())) == [blob]
    cache.write_text(json.dumps({blob: ["from/cache.py"]}))  # a hit serves the stored parse without reading the blob
    assert affected_files(git_repo, tip, "aiplans/plan.md", cache) == ["from/cache.py"]
    git(git_repo, "add", "-A")
    git(git_repo, "commit", "-q", "-m", "revised")
    revised = git(git_repo, "rev-parse", "HEAD")
    assert affected_files(git_repo, revised, "aiplans/plan.md", cache) == ["uncommitted.py"]  # a new blob is parsed again
    assert len(json.loads(cache.read_text())) == 2


def test_unreadable_plans_give_no_files_are_reported_and_are_not_cached(git_repo, tmp_path):
    cache = tmp_path / "affected-files.json"
    tip = _commit_plan(git_repo, "card-b", PLAN)
    reasons: list[str] = []
    assert affected_files(git_repo, tip, "aiplans/missing.md", cache, on_unreadable=reasons.append) == []
    assert affected_files(git_repo, "0" * 40, "aiplans/plan.md", cache, on_unreadable=reasons.append) == []
    assert affected_files(git_repo, "no-such-branch", "aiplans/plan.md", cache) == []  # reporting is optional
    assert len(reasons) == 2 and "aiplans/missing.md" in reasons[0]
    assert not cache.exists()
    cache.write_text("not json")  # a damaged cache is ignored and replaced
    assert affected_files(git_repo, tip, "aiplans/plan.md", cache)[0] == "kankan/launcher.py"
    assert isinstance(json.loads(cache.read_text()), dict)


def test_a_plan_without_the_section_is_cached_as_empty(git_repo, tmp_path):
    cache = tmp_path / "affected-files.json"
    tip = _commit_plan(git_repo, "card-c", "# Plan\nnothing\n")
    assert affected_files(git_repo, tip, "aiplans/plan.md", cache) == []
    assert list(json.loads(cache.read_text()).values()) == [[]]


# ---------------------------------------------------------------------- the dispatch rule (§12.3)

DEFAULT = "kankan-agents"


def card(card_id, *files, order=None, branch=None, label=DEFAULT, impl=True, task=True, skip=False):
    return OverlapInput(card_id=card_id, short_link=f"sl{card_id}", files=files, label_branch=label, claim_order=order,
                        integration_branch=branch, in_implementation=impl, task=task, skip_affected_files_check=skip)


def short_links(cards):
    return {card_id: wait.short_link for card_id, wait in overlap.waits_for(cards).items()}


def test_unstarted_cards_never_wait_for_each_other():
    cards = [card("a", "src/**"), card("b", "src/x.py"), card("c", "src/*.py")]
    assert short_links(cards) == {}


def test_an_unstarted_card_waits_for_a_started_card_it_overlaps():
    started = card("s", "src/auth/*.py", order=4, impl=False)  # in review, say
    assert short_links([card("u", "src/*/api.py"), card("v", "docs/**"), started]) == {"u": "sls"}


def test_started_card_on_other_integration_branch_does_not_block():
    started = card("s", "src/**", order=1, branch="feature-x", label="feature-x")
    assert short_links([card("u", "src/a.py"), started]) == {}
    unrecorded = card("s", "src/**", order=1, label="feature-x")  # no recorded branch: the label's branch counts
    assert short_links([card("u", "src/a.py"), unrecorded]) == {}
    same_label = card("u", "src/a.py", label="feature-x")
    assert short_links([same_label, unrecorded]) == {"u": "sls"}
    recorded_wins = card("s", "src/**", order=1, branch=DEFAULT, label="feature-x")  # the record, not a changed label
    assert short_links([card("u", "src/a.py"), recorded_wins]) == {"u": "sls"}


def test_started_card_in_normalization_still_blocks_overlapping_card():
    in_normalization = card("n", "src/a.py", order=2, impl=False)
    assert short_links([card("u", "src/*.py"), in_normalization]) == {"u": "sln"}


def test_only_cards_of_implementation_wait_but_every_started_card_blocks():
    later = card("d", "src/a.py", order=9, impl=False)  # started, in another phase: it waits for nothing
    earlier = card("e", "src/a.py", order=1, impl=False)
    assert short_links([later, earlier]) == {}
    assert short_links([later, earlier, card("u", "src/a.py")]) == {"u": "sle"}


def test_earlier_claim_wins_between_started_cards():
    first = card("first", "src/a.py", order=3)
    second = card("second", "src/a.py", order=7)
    assert short_links([first, second]) == {"second": "slfirst"}
    assert short_links([second, first]) == {"second": "slfirst"}  # whatever the list order


def test_a_started_card_waits_only_for_earlier_claims():
    cards = [card("a", "src/a.py", order=5), card("b", "src/a.py", order=2), card("c", "src/a.py", order=8)]
    assert short_links(cards) == {"a": "slb", "c": "slb"}


def test_the_earliest_of_several_blockers_is_named():
    cards = [card("u", "src/**"), card("x", "src/a.py", order=6, impl=False), card("y", "src/b.py", order=2, impl=False),
             card("z", "docs/x.md", order=1, impl=False)]
    assert short_links(cards) == {"u": "sly"}


def test_cards_without_files_and_cards_that_are_not_tasks_overlap_nothing():
    no_files = card("n", order=1, impl=False)
    question = card("q", "src/a.py", order=2, impl=False, task=False)
    merge_request = card("m", "src/a.py", task=False)
    assert short_links([no_files, question, merge_request, card("u", "src/a.py"), card("v")]) == {}


def test_a_card_never_waits_for_itself():
    assert short_links([card("a", "src/a.py", order=1)]) == {}


def test_waits_for_uses_the_matcher_of_the_glob_cases():
    assert short_links([card("u", "**/*.md"), card("s", "docs/*.txt", order=1, impl=False)]) == {}
    assert short_links([card("u", "**/*.md"), card("s", "docs/a/*.md", order=1, impl=False)]) == {"u": "sls"}


def test_wait_records_shared_entries_in_plan_order_without_duplicates():
    started = card("s", "src/**", order=1, impl=False)
    waiting = card("u", "src/z.py", "docs/**", "src/*.py", "src/z.py")
    assert overlap.waits_for([waiting, started]) == {"u": overlap.Wait("sls", "s", ("src/z.py", "src/*.py"))}


@pytest.mark.parametrize("pattern, entry, expected", [
    ("docs/**", "docs/user-manual.md", True),
    ("docs/**", "docs/*.md", True),
    ("docs/**", "docs/a/**", True),
    ("docs/**", "docs/**/x.md", True),
    ("docs/**", "**/*.md", False),
    ("docs/**", "doc/a.md", False),
    ("docs/**", "*.md", False),
    ("*.md", "README.md", True),
    ("*.md", "docs/a.md", False),
    ("kankan/VERSION", "kankan/VERSION", True),
    ("src/a.py", "src/[ab].py", False),
    ("src/*.py", "src/[ab].py", True),
    ("src/[ab].py", "src/[ab].py", True),
    ("src/?.py", "src/[ab].py", True),
    ("**/a", "**/a/**", False),
])
def test_pattern_covers(pattern, entry, expected):
    assert overlap.covers(pattern, entry) is expected


def test_exclude_applies_small_files_to_literal_paths_and_keeps_plan_order():
    entries = ["first", "VERSION", "docs/api.md", "V*", "**/*.md", "last"]
    assert overlap.exclude(entries, ["docs/**"], frozenset({"VERSION", "V*"})) == ["first", "V*", "**/*.md", "last"]


def test_small_files_use_the_branch_tip_and_limit(git_repo, tmp_path, monkeypatch):
    cache = tmp_path / "affected-files.json"
    branch = git(git_repo, "branch", "--show-current")
    for path, content in {"VERSION": "0.2.39\n", "docs tab\t.md": "small", "large": "a" * 101}.items():
        (git_repo / path).write_text(content)
    git(git_repo, "add", ".")
    git(git_repo, "commit", "-m", "Add files at both sizes")
    expected = frozenset({"VERSION", "docs tab\t.md"})
    assert overlap.small_files(git_repo, branch, 100, cache) & (expected | {"large"}) == expected
    assert overlap.small_files(git_repo, branch, 0, cache) == frozenset()
    assert overlap.small_files(git_repo, "missing", 100, cache) == frozenset()

    real_run_bytes = overlap.gitutil.run_bytes

    def reject_tree(repo, args, **kwargs):
        assert args[0] != "ls-tree"
        return real_run_bytes(repo, args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(overlap.gitutil, "run_bytes", reject_tree)
        assert expected <= overlap.small_files(git_repo, branch, 100, cache)

    assert "VERSION" not in overlap.small_files(git_repo, branch, 6, cache)
    (git_repo / "VERSION").write_text("a" * 101)
    git(git_repo, "commit", "-am", "Grow version file")
    assert "VERSION" not in overlap.small_files(git_repo, branch, 100, cache)
    cached, = json.loads(cache.read_text()).values()
    assert cached["tip"] == git(git_repo, "rev-parse", "HEAD")
    assert cached["limit"] == 100


def test_unstarted_opted_in_card_does_not_wait():
    assert short_links([card("early", "a.py", order=1), card("later", "a.py", skip=True)]) == {}


def test_opted_in_card_proceeds_and_still_blocks_later_cards():
    early = card("early", "a.py", order=1)
    opted = card("opted", "a.py", "b.py", order=2, skip=True)
    for order in (None, 3):
        later = card("later", "b.py", order=order)
        assert short_links([early, opted, later]) == {"later": "slopted"}
