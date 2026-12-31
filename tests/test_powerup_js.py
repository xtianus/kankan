"""Tests for the optional Trello Power-Up passive presence script."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
from typing import Any

import pytest

POWERUP_DIR = Path(__file__).resolve().parent.parent / "site" / "power-up"
CONNECTOR_JS = POWERUP_DIR / "connector.js"
SECTION_HTML = POWERUP_DIR / "section.html"
NODE = shutil.which("node")

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")

_HARNESS = r"""
const fs = require('node:fs');
const vm = require('node:vm');

const unhandled = [];
process.on('unhandledRejection', (err) => {
    unhandled.push(String(err && err.stack || err));
});

const source = fs.readFileSync(process.env.CONNECTOR_PATH, 'utf8');
const scenario = process.env.SCENARIO;

function flush() {
    return new Promise((resolve) => setImmediate(() => setImmediate(resolve)));
}

function deferred() {
    let resolve;
    let reject;
    const promise = new Promise((res, rej) => {
        resolve = res;
        reject = rej;
    });
    return { promise, resolve, reject };
}

function createEnv(initialStorage, startNow, options = {}) {
    let now = startNow;
    const storage = initialStorage || new Map();
    const timers = { intervals: 0, timeouts: 0 };
    let capabilities = null;

    class FakeDate {
        static now() {
            return now;
        }
    }

    const sessionStorage = options.throwingStorage
        ? {
            getItem() { throw new Error('storage blocked'); },
            setItem() { throw new Error('storage blocked'); },
        }
        : {
            getItem(key) { return storage.has(key) ? storage.get(key) : null; },
            setItem(key, value) { storage.set(key, String(value)); },
        };

    const window = {
        location: { href: 'https://example.test/power-up/index.html' },
        TrelloPowerUp: {
            initialize(caps) {
                capabilities = caps;
            },
        },
    };

    const context = {
        window,
        sessionStorage,
        Date: FakeDate,
        URL,
        Map,
        Promise,
        Number,
        String,
        setInterval() {
            timers.intervals += 1;
            return timers.intervals;
        },
        setTimeout() {
            timers.timeouts += 1;
            return timers.timeouts;
        },
    };
    vm.runInNewContext(source, context, { filename: 'connector.js' });

    function makeT(boardId, extra = {}) {
        const calls = { set: [], canWrite: [], signed: [] };
        const t = {
            getContext() {
                return boardId === undefined ? {} : { board: boardId };
            },
            signUrl(path) {
                calls.signed.push(path);
                return `signed:${path}`;
            },
            memberCanWriteToModel(model) {
                calls.canWrite.push(model);
                if (extra.onCanWrite) {
                    return extra.onCanWrite(model);
                }
                return Promise.resolve(true);
            },
            set(scope, visibility, key, value) {
                calls.set.push({ scope, visibility, key, value });
                if (extra.onSet) {
                    return extra.onSet(scope, visibility, key, value);
                }
                return Promise.resolve();
            },
        };
        if (extra.omitGetContext) {
            delete t.getContext;
        }
        if (extra.omitCanWrite) {
            delete t.memberCanWriteToModel;
        }
        return { t, calls };
    }

    return {
        getCapabilities() { return capabilities; },
        getNow() { return now; },
        advance(ms) { now += ms; },
        storage,
        timers,
        makeT,
    };
}

async function run() {
    let result;
    if (scenario === 'capabilities') {
        const env = createEnv(null, 100000);
        const caps = env.getCapabilities();
        const { t, calls } = env.makeT('board-1');
        const buttons = caps['board-buttons'](t);
        const section = caps['card-back-section'](t);
        await flush();
        result = {
            keys: Object.keys(caps).sort(),
            buttons,
            section,
            setCalls: calls.set,
            canWriteCalls: calls.canWrite,
            signed: calls.signed,
            timers: env.timers,
            storage: Object.fromEntries(env.storage),
        };
    } else if (scenario === 'card_open_writes_and_missing_helpers') {
        const env = createEnv(null, 200000);
        const caps = env.getCapabilities();
        const { t, calls } = env.makeT(undefined, {
            omitGetContext: true,
            omitCanWrite: true,
        });
        const section = caps['card-back-section'](t);
        await flush();
        result = {
            section,
            setCalls: calls.set,
            storage: Object.fromEntries(env.storage),
            timers: env.timers,
        };
    } else if (scenario === 'throttle_memory_and_boards') {
        const env = createEnv(null, 1000000, { throwingStorage: true });
        const caps = env.getCapabilities();
        const a = env.makeT('board-a');
        const b = env.makeT('board-b');

        caps['board-buttons'](a.t);
        await flush();
        env.advance(29999);
        caps['card-back-section'](a.t);
        await flush();
        caps['board-buttons'](b.t);
        await flush();
        env.advance(1);
        caps['card-back-section'](a.t);
        await flush();

        result = {
            aSet: a.calls.set,
            bSet: b.calls.set,
            timers: env.timers,
        };
    } else if (scenario === 'throttle_session_storage_reload') {
        const sharedStorage = new Map();
        const env1 = createEnv(sharedStorage, 500000);
        const caps1 = env1.getCapabilities();
        const first = env1.makeT('board-s');
        caps1['board-buttons'](first.t);
        await flush();

        const env2 = createEnv(sharedStorage, 529999);
        const caps2 = env2.getCapabilities();
        const second = env2.makeT('board-s');
        const other = env2.makeT('board-other');
        caps2['card-back-section'](second.t);
        caps2['board-buttons'](other.t);
        await flush();

        const env3 = createEnv(sharedStorage, 530000);
        const caps3 = env3.getCapabilities();
        const third = env3.makeT('board-s');
        caps3['board-buttons'](third.t);
        await flush();

        result = {
            firstSet: first.calls.set,
            secondSet: second.calls.set,
            otherSet: other.calls.set,
            thirdSet: third.calls.set,
            storage: Object.fromEntries(sharedStorage),
        };
    } else if (scenario === 'inflight_race') {
        const env = createEnv(null, 800000);
        const caps = env.getCapabilities();
        const gate = deferred();
        const shared = env.makeT('board-race', {
            onCanWrite() { return gate.promise; },
        });

        const buttons = caps['board-buttons'](shared.t);
        const section = caps['card-back-section'](shared.t);
        await flush();
        const whilePending = {
            canWriteCount: shared.calls.canWrite.length,
            setCount: shared.calls.set.length,
        };

        gate.resolve(true);
        await flush();

        env.advance(30000);
        const afterGate = env.makeT('board-race');
        caps['board-buttons'](afterGate.t);
        await flush();

        result = {
            buttons,
            sectionUrl: section.content.url,
            whilePending,
            sharedSet: shared.calls.set,
            afterGateSet: afterGate.calls.set,
        };
    } else if (scenario === 'readonly_observer') {
        const env = createEnv(null, 900000);
        const caps = env.getCapabilities();
        const ro = env.makeT('board-ro', {
            onCanWrite() { return Promise.resolve(false); },
        });
        caps['board-buttons'](ro.t);
        await flush();

        const rw = env.makeT('board-ro', {
            onCanWrite() { return Promise.resolve(true); },
        });
        caps['card-back-section'](rw.t);
        await flush();

        result = {
            roCanWrite: ro.calls.canWrite,
            roSet: ro.calls.set,
            rwCanWrite: rw.calls.canWrite,
            rwSet: rw.calls.set,
            storage: Object.fromEntries(env.storage),
        };
    } else if (scenario === 'swallows_errors_and_clears_inflight') {
        const env = createEnv(null, 1200000);
        const caps = env.getCapabilities();

        const syncThrow = env.makeT('board-err', {
            onCanWrite() { throw new Error('sync boom'); },
        });
        caps['board-buttons'](syncThrow.t);
        await flush();

        const rejectCanWrite = env.makeT('board-err', {
            onCanWrite() { return Promise.reject(new Error('perm boom')); },
        });
        caps['board-buttons'](rejectCanWrite.t);
        await flush();

        const rejectSet = env.makeT('board-err', {
            onSet() { return Promise.reject(new Error('write boom')); },
        });
        caps['card-back-section'](rejectSet.t);
        await flush();

        const storageAfterRejectSet = Object.fromEntries(env.storage);

        const immediateRetry = env.makeT('board-err');
        caps['board-buttons'](immediateRetry.t);
        await flush();

        const storageAfterRetry = Object.fromEntries(env.storage);

        env.advance(10000);
        const throttledRetry = env.makeT('board-err');
        caps['board-buttons'](throttledRetry.t);
        await flush();

        env.advance(20000);
        const afterCooldown = env.makeT('board-err');
        caps['board-buttons'](afterCooldown.t);
        await flush();

        result = {
            syncThrowSet: syncThrow.calls.set,
            rejectCanWriteSet: rejectCanWrite.calls.set,
            rejectSet: rejectSet.calls.set,
            storageAfterRejectSet,
            immediateRetrySet: immediateRetry.calls.set,
            storageAfterRetry,
            throttledRetrySet: throttledRetry.calls.set,
            afterCooldownSet: afterCooldown.calls.set,
        };
    } else if (scenario === 'backward_clock_jump') {
        const sharedStorage = new Map();
        const env1 = createEnv(sharedStorage, 1000000);
        const caps1 = env1.getCapabilities();
        const initial = env1.makeT('board-clock');
        caps1['board-buttons'](initial.t);
        await flush();

        env1.advance(-100000);
        const afterMemJump = env1.makeT('board-clock');
        caps1['card-back-section'](afterMemJump.t);
        await flush();
        const storageAfterMemJump = Object.fromEntries(sharedStorage);

        env1.advance(10000);
        const throttledAfterJump = env1.makeT('board-clock');
        caps1['board-buttons'](throttledAfterJump.t);
        await flush();

        const env2 = createEnv(sharedStorage, 800000);
        const caps2 = env2.getCapabilities();
        const afterStorageJump = env2.makeT('board-clock');
        caps2['board-buttons'](afterStorageJump.t);
        await flush();
        const storageAfterStorageJump = Object.fromEntries(sharedStorage);

        env2.advance(29999);
        const stillThrottled = env2.makeT('board-clock');
        caps2['card-back-section'](stillThrottled.t);
        await flush();

        env2.advance(1);
        const afterCooldown = env2.makeT('board-clock');
        caps2['card-back-section'](afterCooldown.t);
        await flush();

        result = {
            initialSet: initial.calls.set,
            afterMemJumpSet: afterMemJump.calls.set,
            storageAfterMemJump,
            throttledAfterJumpSet: throttledAfterJump.calls.set,
            afterStorageJumpSet: afterStorageJump.calls.set,
            storageAfterStorageJump,
            stillThrottledSet: stillThrottled.calls.set,
            afterCooldownSet: afterCooldown.calls.set,
        };
    } else if (scenario === 'no_timers') {
        const env = createEnv(null, 1500000);
        const caps = env.getCapabilities();
        const actor = env.makeT('board-t');
        caps['board-buttons'](actor.t);
        caps['card-back-section'](actor.t);
        await flush();
        env.advance(120000);
        await flush();
        result = {
            timers: env.timers,
            setCount: actor.calls.set.length,
        };
    } else {
        throw new Error(`Unknown scenario: ${scenario}`);
    }

    await flush();
    if (unhandled.length > 0) {
        process.stderr.write(`Unhandled rejections: ${unhandled.join('\n')}\n`);
        process.exit(2);
    }
    process.stdout.write(JSON.stringify(result));
}

run().catch((err) => {
    process.stderr.write(String(err && err.stack || err) + '\n');
    process.exit(1);
});
"""


def _run_scenario(scenario: str) -> dict[str, Any]:
    assert NODE is not None
    proc = subprocess.run(
        [NODE, "-e", _HARNESS],
        env={"CONNECTOR_PATH": str(CONNECTOR_JS), "SCENARIO": scenario},
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"node failed ({proc.returncode}): {proc.stderr}"
    data = json.loads(proc.stdout)
    assert isinstance(data, dict)
    return data


def test_registers_capabilities_and_writes_activity() -> None:
    result = _run_scenario("capabilities")
    assert result["keys"] == ["board-buttons", "card-back-section"]
    assert result["buttons"] == []
    assert result["section"] == {
        "title": "kankan",
        "icon": "https://example.test/power-up/icon.svg",
        "content": {
            "type": "iframe",
            "url": "signed:./section.html",
            "height": 54,
        },
    }
    assert result["signed"] == ["./section.html"]
    assert result["canWriteCalls"] == ["board"]
    assert result["setCalls"] == [
        {
            "scope": "board",
            "visibility": "shared",
            "key": "turboActivityAt",
            "value": 100000,
        }
    ]
    assert result["storage"] == {"kankan.turboActivitySentAt:board-1": "100000"}
    assert result["timers"] == {"intervals": 0, "timeouts": 0}


def test_card_open_writes_with_missing_optional_helpers() -> None:
    result = _run_scenario("card_open_writes_and_missing_helpers")
    assert result["section"]["content"]["url"] == "signed:./section.html"
    assert result["setCalls"] == [
        {
            "scope": "board",
            "visibility": "shared",
            "key": "turboActivityAt",
            "value": 200000,
        }
    ]
    assert result["storage"] == {"kankan.turboActivitySentAt:default": "200000"}
    assert result["timers"] == {"intervals": 0, "timeouts": 0}


def test_throttle_in_memory_and_independent_boards() -> None:
    result = _run_scenario("throttle_memory_and_boards")
    assert [call["value"] for call in result["aSet"]] == [1000000, 1030000]
    assert [call["value"] for call in result["bSet"]] == [1029999]
    assert result["timers"] == {"intervals": 0, "timeouts": 0}


def test_throttle_via_session_storage_across_reloads() -> None:
    result = _run_scenario("throttle_session_storage_reload")
    assert [call["value"] for call in result["firstSet"]] == [500000]
    assert result["secondSet"] == []
    assert [call["value"] for call in result["otherSet"]] == [529999]
    assert [call["value"] for call in result["thirdSet"]] == [530000]
    assert result["storage"] == {
        "kankan.turboActivitySentAt:board-s": "530000",
        "kankan.turboActivitySentAt:board-other": "529999",
    }


def test_prevents_concurrent_inflight_race() -> None:
    result = _run_scenario("inflight_race")
    assert result["buttons"] == []
    assert result["sectionUrl"] == "signed:./section.html"
    assert result["whilePending"] == {"canWriteCount": 1, "setCount": 0}
    assert result["sharedSet"] == [
        {
            "scope": "board",
            "visibility": "shared",
            "key": "turboActivityAt",
            "value": 800000,
        }
    ]
    assert result["afterGateSet"] == [
        {
            "scope": "board",
            "visibility": "shared",
            "key": "turboActivityAt",
            "value": 830000,
        }
    ]


def test_respects_readonly_member_and_clears_inflight() -> None:
    result = _run_scenario("readonly_observer")
    assert result["roCanWrite"] == ["board"]
    assert result["roSet"] == []
    assert result["rwCanWrite"] == ["board"]
    assert result["rwSet"] == [
        {
            "scope": "board",
            "visibility": "shared",
            "key": "turboActivityAt",
            "value": 900000,
        }
    ]
    assert result["storage"] == {"kankan.turboActivitySentAt:board-ro": "900000"}


def test_swallows_errors_and_clears_inflight() -> None:
    result = _run_scenario("swallows_errors_and_clears_inflight")
    assert result["syncThrowSet"] == []
    assert result["rejectCanWriteSet"] == []
    assert result["rejectSet"] == [
        {
            "scope": "board",
            "visibility": "shared",
            "key": "turboActivityAt",
            "value": 1200000,
        }
    ]
    assert result["storageAfterRejectSet"] == {}
    assert result["immediateRetrySet"] == [
        {
            "scope": "board",
            "visibility": "shared",
            "key": "turboActivityAt",
            "value": 1200000,
        }
    ]
    assert result["storageAfterRetry"] == {
        "kankan.turboActivitySentAt:board-err": "1200000"
    }
    assert result["throttledRetrySet"] == []
    assert result["afterCooldownSet"] == [
        {
            "scope": "board",
            "visibility": "shared",
            "key": "turboActivityAt",
            "value": 1230000,
        }
    ]


def test_backward_clock_jump_writes_and_resumes_throttle() -> None:
    result = _run_scenario("backward_clock_jump")
    assert [call["value"] for call in result["initialSet"]] == [1000000]
    assert [call["value"] for call in result["afterMemJumpSet"]] == [900000]
    assert result["storageAfterMemJump"] == {
        "kankan.turboActivitySentAt:board-clock": "900000"
    }
    assert result["throttledAfterJumpSet"] == []
    assert [call["value"] for call in result["afterStorageJumpSet"]] == [800000]
    assert result["storageAfterStorageJump"] == {
        "kankan.turboActivitySentAt:board-clock": "800000"
    }
    assert result["stillThrottledSet"] == []
    assert [call["value"] for call in result["afterCooldownSet"]] == [830000]


def test_registers_no_periodic_timer() -> None:
    result = _run_scenario("no_timers")
    assert result["timers"] == {"intervals": 0, "timeouts": 0}
    assert result["setCount"] == 1
    assert "setInterval" not in CONNECTOR_JS.read_text(encoding="utf-8")


def test_section_html_probe_unchanged() -> None:
    html = SECTION_HTML.read_text(encoding="utf-8")
    assert (
        'window.TrelloPowerUp.iframe().set("card", "shared", "presenceProbeAt", Date.now())'
        in html
    )
    assert "turboActivityAt" not in html
