"""The command that starts this installation's kankan v0.2 in another process (agents technical §4.4: the agents'
``kankan`` wrapper execs it). Until the swap (plan Task 21) v0.2 is reached through the hidden ``kankan v2`` entry,
so the command carries it; the swap removes this module and its callers use ``build.command``."""

from __future__ import annotations

from typing import List

from kankan import build


def command(*args: str) -> List[str]:
    """argv running this installation's kankan v0.2 with ``args``, whatever the working directory holds."""
    return build.command("v2", *args)
