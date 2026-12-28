"""slow-tests technical §1: the pace of the kankan processes a test starts. ``apply`` makes the same changes
``tests/conftest.py`` makes in the pytest process — no settle wait in ``kankan init``, no practical request limit —
and lowers the minimum of ``wait_poll_seconds`` to 1, so the journeys can write a one-second cycle. The hook of
``tests/process_hooks/sitecustomize.py`` calls it in every kankan process; ``tests/journeys.py`` calls it in the
test process itself, so both judge the settings the same way."""

import dataclasses
from typing import Callable, Any


def apply(set_: Callable[[Any, str, Any], None] = setattr) -> None:
    """``set_`` is ``setattr`` in a spawned process and ``monkeypatch.setattr`` in the pytest one. SETTINGS and
    BY_KEY are replaced by copies, the originals never mutated, so monkeypatch can restore them; the copies keep
    the order and the identity of the other settings."""
    from kankan import init, trello, tune
    set_(init, "SETTLE_SECONDS", 0.0)
    set_(trello, "_BUCKET", trello._RateBucket(limit=10 ** 9))
    settings = [dataclasses.replace(setting, minimum=1) if setting.key == "wait_poll_seconds" else setting
                for setting in tune.SETTINGS]
    set_(tune, "SETTINGS", settings)
    set_(tune, "BY_KEY", {setting.key: setting for setting in settings})
