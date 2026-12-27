"""The phase check of this repository (branch-check functional §3, technical §7): a card that changes the installed
program or its packaging raises ``kankan/VERSION``.

``python3 -I kankan.tune/check-version.py [<integration branch>]`` examines ``HEAD`` of the current directory; without an
argument the branch comes from ``KANKAN_INTEGRATION_BRANCH``. Exit status: 0 passes, 1 refuses, 2 when it cannot
tell. Standard library only: it is not part of the installed program."""

from __future__ import annotations

import io
import os
import re
import subprocess
import sys

VERSION_FILE = "kankan/VERSION"
PROGRAM = (":(top)kankan", ":(top)pyproject.toml")  # the program and its packaging
PASSING_PHASES = ("analysis", "review")
_VERSION = re.compile(rb"\s*([0-9]+)\.([0-9]+)\.([0-9]+)\s*")

Version = tuple[int, ...]  # () for a missing or invalid version, which is lower than any valid one


class Failed(Exception):
    """A Git command that failed; the message is its error."""


def git(*args: str, stdin: bytes = b"", ok: tuple[int, ...] = (0,)) -> subprocess.CompletedProcess[bytes]:
    done = subprocess.run(["git", *args], input=stdin, capture_output=True)
    if done.returncode not in ok:
        raise Failed(f"git {args[0]} failed: {done.stderr.decode('utf-8', 'replace').strip()}")
    return done


def lines(*args: str) -> list[str]:
    return git(*args).stdout.decode("utf-8", "replace").splitlines()


def versions(commits: list[str]) -> dict[str, Version]:
    """The version of each commit, all read by one Git process."""
    out = git("cat-file", "--batch", stdin="".join(f"{c}:{VERSION_FILE}\n" for c in commits).encode()).stdout
    found: dict[str, Version] = {}
    at = 0
    for commit in commits:
        end = out.index(b"\n", at)
        header = out[at:end].split()
        at = end + 1
        content = b""
        kind = b""
        if header[-1] != b"missing":
            kind, size = header[1], int(header[2])
            content = out[at:at + size]
            at += size + 1
        match = _VERSION.fullmatch(content) if kind == b"blob" else None
        found[commit] = tuple(int(part) for part in match.groups()) if match else ()
    return found


def text_of(version: Version) -> str:
    return ".".join(map(str, version)) if version else "(no valid version)"


def changes_program(commit: str) -> bool:
    return bool(git("diff-tree", "-r", "--root", "--no-commit-id", "--name-only", commit, "--", *PROGRAM).stdout)


def at_fault(history: list[list[str]], version: dict[str, Version]) -> list[str]:
    """The commits that change the program and that no increment covers, oldest first. ``history`` lists each commit
    of the branch with its parents, children before parents."""
    covered: set[str] = set()
    found = []
    for commit, *parents in history:
        own = version[commit]
        if commit in covered or (own and all(own > version[parent] for parent in parents)):
            covered.update(parents)
        elif len(parents) < 2 and changes_program(commit):
            found.append(commit)
    return found[::-1]


def title_of(commit: str) -> str:
    out = git("log", "-1", "--no-show-signature", "--format=%h %s", commit, "--").stdout
    return out.decode("utf-8", "replace").removesuffix("\n")


def check(branch: str) -> str:
    """Why ``HEAD`` is refused against the integration branch ``branch``; empty when it passes."""
    ref = f"refs/heads/{branch}"
    start = git("merge-base", ref, "HEAD", ok=(0, 1)).stdout.decode().split()  # 1: no common commit
    if not start:
        raise Failed(f"`HEAD` and the integration branch `{branch}` have no common commit")
    if git("diff", "--quiet", start[0], "HEAD", "--", *PROGRAM, ok=(0, 1)).returncode == 0:
        return ""
    head, latest = lines("rev-parse", "HEAD", ref)
    history = [line.split() for line in lines("rev-list", "--topo-order", "--parents", f"{ref}..HEAD")]
    version = versions(list(dict.fromkeys([head, start[0], latest, *(c for line in history for c in line)])))
    own, base, tip = version[head], version[start[0]], version[latest]  # ``tip`` is for the messages only
    if not own:
        highest = max(base, tip)
        name = f"the version of `{branch}`" if highest == tip else f"the version where this branch last met `{branch}`"
        target = f"above {text_of(highest)}, {name}" if highest else "to three numbers separated by dots"
        return (f"The program changed, but {VERSION_FILE} is missing or is not three numbers separated by dots.\n"
                f"Set {VERSION_FILE} {target}, in a new commit, without rewriting the existing commits.")
    faults = at_fault(history, version)
    if not faults and own > base:
        return ""
    message = []
    if faults:
        message.append(f"These commits change the program or its packaging without raising {VERSION_FILE}:")
        message += [f"  {title_of(commit)}" for commit in faults]
    if own <= base:
        met = (f"the {text_of(base)} of `{branch}`" if tip == base
               else f"{text_of(base)}, the version where this branch last met `{branch}`")
        message.append(f"The version {text_of(own)} is not higher than {met}.")
    message.append(f"Raise {VERSION_FILE} in a new commit above {text_of(max(own, base, tip))} (this branch has "
                   f"{text_of(own)}, `{branch}` has {text_of(tip)}), without rewriting the existing commits.")
    return "\n".join(message)


def main(argv: list[str]) -> int:
    if os.environ.get("KANKAN_PHASE") in PASSING_PHASES:
        return 0
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    branch = argv[0] if argv else os.environ.get("KANKAN_INTEGRATION_BRANCH", "")
    if not branch:
        print("check-version: name the integration branch as the argument or in KANKAN_INTEGRATION_BRANCH")
        return 2
    try:
        refusal = check(branch)
    except (Failed, OSError) as err:
        print(f"check-version: {err}")
        return 2
    if refusal:
        print(refusal)
    return 1 if refusal else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
