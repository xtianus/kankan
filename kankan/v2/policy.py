"""The verification policy of a card (workflow technical §10.2): documentation-only changes need no tests, otherwise the
card's test options decide. Pure: the caller reads the card's options and the paths of ``git diff --name-only
<integration_branch>...<branch>``. The path matcher is the one of ``overlap`` (segment globs, ``*`` not crossing ``/``,
``**`` crossing), so affected files and documentation globs mean the same thing.
"""

from __future__ import annotations

from typing import Literal, Mapping, Sequence

from kankan.v2 import overlap

Policy = Literal["docs_only", "none", "focused", "full"]

SKIP_ALL = "skip all tests"
SKIP_FULL = "skip full test suite and kankan verify"
OPTION_ITEMS: tuple[str, ...] = (SKIP_ALL, SKIP_FULL)


def policy(diff_paths: Sequence[str], doc_globs: Sequence[str], options: Mapping[str, bool]) -> Policy:
    """``docs_only`` when every changed path matches a documentation glob (an empty diff is not documentation-only, and
    documentation beats the test skips); else ``none`` when ``skip all tests`` is on (it beats the other skip),
    ``focused`` when ``skip full test suite and kankan verify`` is, and ``full``. ``options`` says by item name whether
    each of ``OPTION_ITEMS`` is on (a missing name is off)."""
    if diff_paths and all(any(overlap.path_matches(glob, path) for glob in doc_globs) for path in diff_paths):
        return "docs_only"
    if options.get(SKIP_ALL, False):
        return "none"
    if options.get(SKIP_FULL, False):
        return "focused"
    return "full"
