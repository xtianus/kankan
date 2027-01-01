"""The verification policy (workflow technical §10.2): merges that change no file, documentation-only changes, then the
test skips."""
import pytest

from kankan import checklists, integrate as policy, overlap

SKIP_FOCUSED = "skip focused tests"
SKIP_FULL = "skip full test suite and kankan verify"
DOC_GLOBS = ["*.md", "*.txt", "docs/**", "aispecs/**", "aiplans/**"]

# (paths of the card's diff, options on, expected policy)
POLICY_TABLE = [
    # no skip: a source change is tested in full
    (["kankan/launcher.py"], [], "full"),
    (["kankan/launcher.py", "tests/test_x.py"], [], "full"),
    (["README.md", "kankan/launcher.py"], [], "full"),  # one source file among documents
    # the skips apply to a source change
    (["kankan/launcher.py"], [SKIP_FOCUSED], "full"),  # only the focused tests are skipped: see phase_tests
    (["kankan/launcher.py"], [SKIP_FULL], "focused"),
    (["kankan/launcher.py"], [SKIP_FOCUSED, SKIP_FULL], "none"),  # both skips: no test at all
    (["README.md", "kankan/launcher.py"], [SKIP_FULL], "focused"),
    # documentation only: no tests whatever the skips say
    (["README.md"], [], "docs_only"),
    (["README.md"], [SKIP_FOCUSED], "docs_only"),
    (["README.md"], [SKIP_FULL], "docs_only"),
    (["README.md"], [SKIP_FOCUSED, SKIP_FULL], "docs_only"),
    (["README.md", "notes.txt", "docs/guide/a.md", "aispecs/v0.2/x_spec_functional.md", "aiplans/x_plan.md"], [],
     "docs_only"),
    # a known, empty diff (commits that change no file): no tests whatever the skips say
    ([], [], "no_changes"),
    ([], [SKIP_FOCUSED], "no_changes"),
    ([], [SKIP_FULL], "no_changes"),
    ([], [SKIP_FOCUSED, SKIP_FULL], "no_changes"),
    # an unknown diff (no branch, no commit yet, a Git failure) is neither empty nor documentation-only: the skips decide
    (None, [], "full"),
    (None, [SKIP_FOCUSED], "full"),
    (None, [SKIP_FULL], "focused"),
    (None, [SKIP_FOCUSED, SKIP_FULL], "none"),
    # `*` does not cross `/`: a nested document does not match `*.md`
    (["sub/README.md"], [], "full"),
    (["docs/a/b/c.png"], [], "docs_only"),  # `docs/**` crosses folders, whatever the file
    (["src/docs/a.md"], [], "full"),
]


@pytest.mark.parametrize("paths, on, expected", POLICY_TABLE,
                         ids=[f"{'unknown' if row[0] is None else '+'.join(row[0]) or 'empty'}-"
                              f"{'+'.join(row[1]) or 'plain'}" for row in POLICY_TABLE])
def test_policy_table(paths, on, expected):
    assert policy.policy(paths, DOC_GLOBS, {name: True for name in on}) == expected


def test_policy_without_documentation_globs_is_never_docs_only():
    assert policy.policy(["README.md"], [], {}) == "full"
    assert policy.policy(None, [], {SKIP_FOCUSED: True, SKIP_FULL: True}) == "none"
    assert policy.policy([], [], {SKIP_FOCUSED: True}) == "no_changes"


def test_policy_reads_unticked_options_as_off():
    assert policy.policy(["a.py"], DOC_GLOBS, {SKIP_FOCUSED: False, SKIP_FULL: False}) == "full"
    assert policy.policy(["a.py"], DOC_GLOBS, {SKIP_FOCUSED: False, SKIP_FULL: True}) == "focused"
    assert policy.policy(["a.py"], DOC_GLOBS, {SKIP_FOCUSED: True, SKIP_FULL: False}) == "full"


def test_policy_uses_the_matcher_of_overlap(monkeypatch):
    seen = []

    def fake(pattern, path):
        seen.append((pattern, path))
        return pattern == "*.md" and path.endswith(".md")

    monkeypatch.setattr(overlap, "path_matches", fake)
    assert policy.policy(["a.md"], ["*.txt", "*.md"], {}) == "docs_only"
    assert seen == [("*.txt", "a.md"), ("*.md", "a.md")]


def test_the_option_names_are_those_of_the_specification():
    assert policy.OPTION_ITEMS == (SKIP_FOCUSED, SKIP_FULL)
    assert set(policy.OPTION_ITEMS) <= set(checklists.WORKFLOW_ITEMS)
