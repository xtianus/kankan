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
                return boardId === undefined ? {} : { board: boardId, card: extra.card };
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

function turboStorage(storage) {
    return Object.fromEntries([...storage].filter(([key]) => key.startsWith('kankan.turboActivitySentAt:')));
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
            storage: turboStorage(env.storage),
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
            storage: turboStorage(env.storage),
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
            storage: turboStorage(sharedStorage),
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
            storage: turboStorage(env.storage),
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

        const storageAfterRejectSet = turboStorage(env.storage);

        const immediateRetry = env.makeT('board-err');
        caps['board-buttons'](immediateRetry.t);
        await flush();

        const storageAfterRetry = turboStorage(env.storage);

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
        const storageAfterMemJump = turboStorage(sharedStorage);

        env1.advance(10000);
        const throttledAfterJump = env1.makeT('board-clock');
        caps1['board-buttons'](throttledAfterJump.t);
        await flush();

        const env2 = createEnv(sharedStorage, 800000);
        const caps2 = env2.getCapabilities();
        const afterStorageJump = env2.makeT('board-clock');
        caps2['board-buttons'](afterStorageJump.t);
        await flush();
        const storageAfterStorageJump = turboStorage(sharedStorage);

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
    } else if (scenario === 'presenceRedraw') {
        const env = createEnv(null, 100000);
        const open = env.getCapabilities()['card-back-section'];
        const buttons = env.getCapabilities()['board-buttons'];
        const actor = env.makeT('board-a', { card: 'card-a' });
        buttons(actor.t);
        open(actor.t);
        await flush();
        for (let count = 0; count < 4; count++) {
            env.advance(16000);
            buttons(actor.t);
            open(actor.t);
            await flush();
        }
        const redrawWrites = actor.calls.set.length;
        env.advance(45000);
        open(actor.t);
        await flush();
        const anotherTab = createEnv(null, env.getNow());
        const secondActor = anotherTab.makeT('board-a', { card: 'card-a' });
        anotherTab.getCapabilities()['card-back-section'](secondActor.t);
        await flush();
        result = { redrawWrites, writesAfterReopen: actor.calls.set.length, secondTabWrites: secondActor.calls.set.length };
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
            "height": 40,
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


def test_presence_redraws_do_not_keep_turbo_awake() -> None:
    assert _run_scenario("presenceRedraw") == {"redrawWrites": 1, "writesAfterReopen": 2, "secondTabWrites": 1}


def test_section_loads_presence_controller() -> None:
    html = SECTION_HTML.read_text(encoding="utf-8")
    assert 'src="./presence.js"' in html
    assert 'src="./section.js"' in html
    assert 'id="status"' in html
    assert 'id="probe"' not in html
    assert "presenceProbeAt" not in html
    assert "turboActivityAt" not in html
    # The status line must fit the 40px frame without the browser's default spacing.
    assert "html, body, p { margin: 0; padding: 0; }" in html
    assert "font: 12px/16px " in html


def test_presence_refresh_reload_visibility_and_observer() -> None:
    script = r"""
const assert = require('node:assert/strict');
const {create} = require(process.env.PRESENCE_PATH);
let time = 100000;
let remote = 0;
const values = new Map();
const storage = {
    getItem: key => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, value),
    removeItem: key => values.delete(key),
};
const handlers = {};
const doc = {
    hidden: false,
    visibilityState: 'visible',
    addEventListener: (name, fn) => { handlers[name] = fn; },
    removeEventListener: () => {},
};
let calls = 0;
let permitted = true;
const t = {
    getContext: () => ({board: 'b', card: 'c'}),
    memberCanWriteToModel: async () => permitted,
    card: async () => ({closed: false}),
    get: async () => remote,
    set: async (_scope, _access, _key, value) => { calls++; remote = value; },
};
const statuses = [];
const options = {
    t, document: doc, storage, now: () => time, random: () => 0,
    setTimeout: () => 1, clearTimeout: () => {},
    onStatus: status => statuses.push(status),
};
const flush = () => new Promise(resolve => setImmediate(resolve));
(async () => {
    const first = create(options);
    await flush();
    assert.equal(calls, 1);
    first.dispose();
    for (let i = 0; i < 3; i++) {
        const reload = create(options);
        await flush();
        reload.dispose();
    }
    assert.equal(calls, 1);
    const active = create(options);
    await flush();
    doc.hidden = true;
    doc.visibilityState = 'hidden';
    handlers.visibilitychange();
    time += 16000;
    await flush();
    assert.equal(calls, 1);
    doc.hidden = false;
    doc.visibilityState = 'visible';
    handlers.visibilitychange();
    await flush();
    assert.equal(calls, 2);
    active.dispose();
    permitted = false;
    create(options);
    await flush();
    assert.equal(statuses.at(-1), 'readonly');
    doc.hidden = true;
    handlers.visibilitychange();
    assert.equal(statuses.at(-1), 'readonly');
    assert.equal(calls, 2);
})().catch(err => { console.error(err); process.exitCode = 1; });
"""
    assert NODE is not None
    proc = subprocess.run(
        [NODE, "-e", script],
        env={"PRESENCE_PATH": str(POWERUP_DIR / "presence.js")},
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr


def test_presence_storage_concurrency_and_failure_scenarios() -> None:
    script = r"""
const assert = require('node:assert/strict');
const {create} = require(process.env.PRESENCE_PATH);
const flush = () => new Promise(resolve => setImmediate(resolve));
function fixture(opts = {}) {
    let clock = 100000;
    let nextId = 0;
    const timers = new Map(), values = new Map(), shared = new Map();
    const statuses = [], writes = [], listeners = {};
    let writable = true, closed = false, reject = false, gate = null;
    const renders = [];
    const storage = {
        getItem(key) { if (opts.blocked) throw Error('blocked'); return values.get(key) ?? null; },
        setItem(key, value) { if (opts.blocked) throw Error('blocked'); values.set(key, value); },
        removeItem(key) { if (opts.blocked) throw Error('blocked'); values.delete(key); },
    };
    const doc = {
        hidden: false, visibilityState: 'visible',
        addEventListener(name, fn) { listeners[name] = fn; },
        removeEventListener() {},
    };
    function options(board = 'b', card = 'c') {
        const id = board + '/' + card;
        return {
            t: {
                getContext: () => ({board, card}),
                memberCanWriteToModel: async () => { if (gate) await gate; return writable; },
                card: async () => ({closed}),
                render: fn => { renders.push(fn); },
                get: async () => shared.get(id) || 0,
                set: async (_s, _v, _k, value) => {
                    writes.push([id, value]);
                    if (reject) throw Error('failed');
                    shared.set(id, value);
                },
            },
            document: doc, storage, now: () => clock, random: () => 0,
            setTimeout: (fn, delay) => { const id = ++nextId; timers.set(id, {fn, delay}); return id; },
            clearTimeout: id => timers.delete(id),
            onStatus: s => statuses.push(s),
        };
    }
    return {
        options, timers, values, shared, writes, statuses, listeners, doc,
        render() { renders.forEach(fn => fn()); },
        advance(ms) { clock += ms; },
        setClosed(value) { closed = value; },
        setReject(value) { reject = value; },
        setGate(value) { gate = value; },
        fire() { const [id, timer] = timers.entries().next().value; timers.delete(id); timer.fn(); return timer.delay; },
    };
}
(async () => {
    // Shared Trello state prevents reload loops even without browser storage.
    const blocked = fixture({blocked: true});
    for (let i = 0; i < 4; i++) {
        const view = create(blocked.options());
        await flush();
        view.dispose();
    }
    assert.equal(blocked.writes.length, 1);

    // Every board/card gets its own storage key, and views share a card.
    const f = fixture();
    const one = create(f.options());
    const same = create(f.options());
    await flush();
    assert.equal(f.writes.length, 1);
    const second = create(f.options('b', 'd'));
    const third = create(f.options('other', 'c'));
    await flush();
    assert.deepEqual([...f.values.keys()].sort(), [
        'kankan:presence:b:c', 'kankan:presence:b:d', 'kankan:presence:other:c'
    ]);
    one.dispose();
    f.advance(15000);
    await same.sync();
    assert.equal(f.shared.get('b/c'), 115000);
    same.dispose(); second.dispose(); third.dispose();
    assert.equal(f.shared.get('b/c'), 115000);

    const archive = fixture();
    archive.setClosed(true);
    const archivedView = create(archive.options());
    await flush();
    assert.equal(archive.writes.length, 0);
    assert.equal(archive.timers.size, 0);
    assert.equal(archive.statuses.at(-1), 'archived');
    archive.setClosed(false);
    archive.render();
    await flush();
    assert.equal(archive.writes.length, 1);
    assert.equal(archive.statuses.at(-1), 'active');
    assert.equal(archive.timers.size, 1);

    // Archiving while open stops the timer; a redraw after the restore resumes it.
    archive.setClosed(true);
    archive.advance(15000);
    archive.fire();
    await flush();
    assert.equal(archive.writes.length, 1);
    assert.equal(archive.statuses.at(-1), 'archived');
    assert.equal(archive.timers.size, 0);
    archive.render();
    await flush();
    assert.equal(archive.timers.size, 0);
    archive.doc.hidden = true;
    archive.listeners.visibilitychange();
    assert.equal(archive.statuses.at(-1), 'archived');
    archive.doc.hidden = false;
    archive.setClosed(false);
    archive.render();
    await flush();
    assert.equal(archive.writes.length, 2);
    assert.equal(archive.statuses.at(-1), 'active');
    assert.equal(archive.timers.size, 1);
    archivedView.dispose();

    // A section loaded in an already hidden tab publishes nothing until it is shown.
    const background = fixture();
    background.doc.hidden = true;
    background.doc.visibilityState = 'hidden';
    const backgroundView = create(background.options());
    await flush();
    background.render();
    await flush();
    assert.equal(background.writes.length, 0);
    assert.equal(background.values.size, 0);
    assert.equal(background.timers.size, 0);
    assert.equal(background.statuses.at(-1), 'paused');
    background.doc.hidden = false;
    background.doc.visibilityState = 'visible';
    background.listeners.visibilitychange();
    await flush();
    assert.equal(background.writes.length, 1);
    backgroundView.dispose();

    const skew = fixture();
    skew.shared.set('b/c', 9000000);
    const skewView = create(skew.options());
    await flush();
    assert.equal(skew.writes.length, 0);
    assert.equal(skew.fire(), 15000);
    skew.advance(15000);
    await flush();
    assert.equal(skew.shared.get('b/c'), 115000);
    skewView.dispose();

    const remount = fixture();
    for (let i = 0; i < 4; i++) {
        remount.shared.set('b/c', 9000000 + i * 5000);
        const view = create(remount.options());
        await flush();
        view.dispose();
        remount.advance(5000);
    }
    assert.equal(remount.writes.length, 1);
    assert.equal(remount.writes[0][1], 115000);

    const fail = fixture();
    fail.setReject(true);
    const failed = create(fail.options());
    await flush();
    assert.equal(fail.values.size, 0);
    assert.equal(fail.statuses.at(-1), 'error');
    fail.setReject(false);
    fail.advance(15000);
    fail.fire();
    await flush();
    assert.equal(fail.shared.get('b/c'), 115000);
    failed.dispose();

    // A failed in-flight write must not overwrite another tab's newer value.
    const restore = fixture();
    let rejectWrite;
    const restoreOptions = restore.options();
    restoreOptions.t.set = () => new Promise((_resolve, reject) => { rejectWrite = reject; });
    const restoreView = create(restoreOptions);
    await flush();
    restore.values.set('kankan:presence:b:c', '120000');
    rejectWrite(Error('failed'));
    await flush();
    assert.equal(restore.values.get('kankan:presence:b:c'), '120000');
    restoreView.dispose();

    // Missing context must never produce a shared undefined storage key.
    const missing = fixture();
    const missingOptions = missing.options();
    missingOptions.t.getContext = () => ({board: 'b'});
    const missingView = create(missingOptions);
    await flush();
    assert.equal(missing.values.size, 0);
    assert.equal(missing.writes.length, 1);
    missingView.dispose();

    const race = fixture();
    let release;
    race.setGate(new Promise(resolve => { release = resolve; }));
    const racing = create(race.options());
    void racing.sync();
    void racing.sync();
    release();
    await flush();
    assert.equal(race.writes.length, 1);
    racing.dispose();
})().catch(err => { console.error(err); process.exitCode = 1; });
"""
    assert NODE is not None
    proc = subprocess.run(
        [NODE, "-e", script],
        env={"PRESENCE_PATH": str(POWERUP_DIR / "presence.js")},
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr


def test_presence_read_failures_and_page_restoration() -> None:
    script = r"""
const assert = require('node:assert/strict');
const {create} = require(process.env.PRESENCE_PATH);
const flush = () => new Promise(resolve => setImmediate(resolve));
// storage is 'ok', 'blocked' (every access throws) or 'full' (only reads work).
function fixture(storage = 'ok') {
    let clock = 100000;
    let nextId = 0;
    const timers = new Map(), values = new Map(), writes = [], statuses = [];
    const page = {}, handlers = {};
    const doc = {
        hidden: false, visibilityState: 'visible',
        addEventListener(name, fn) { handlers[name] = fn; },
        removeEventListener(name) { delete handlers[name]; },
    };
    const t = {
        getContext: () => ({board: 'b', card: 'c'}),
        memberCanWriteToModel: async () => true,
        card: async () => ({closed: false}),
        get: async () => 0,
        set: async (_scope, _access, _key, value) => { writes.push(value); },
    };
    const options = {
        t, document: doc, now: () => clock, random: () => 0,
        window: {
            addEventListener(name, fn) { page[name] = fn; },
            removeEventListener(name) { delete page[name]; },
        },
        storage: {
            getItem(key) { if (storage === 'blocked') throw Error('blocked'); return values.get(key) ?? null; },
            setItem(key, value) { if (storage !== 'ok') throw Error('blocked'); values.set(key, value); },
            removeItem(key) { if (storage !== 'ok') throw Error('blocked'); values.delete(key); },
        },
        setTimeout: (fn, delay) => { const id = ++nextId; timers.set(id, {fn, delay}); return id; },
        clearTimeout: id => timers.delete(id),
        onStatus: status => statuses.push(status),
    };
    return {
        t, options, doc, page, handlers, timers, writes, statuses,
        advance(ms) { clock += ms; },
        setHidden(value) {
            doc.hidden = value;
            doc.visibilityState = value ? 'hidden' : 'visible';
            handlers.visibilitychange();
        },
        async tick() {
            assert.equal(timers.size, 1);
            const [id, timer] = timers.entries().next().value;
            timers.delete(id);
            clock += timer.delay;
            timer.fn();
            await flush();
            return timer.delay;
        },
    };
}
(async () => {
    // With no record of the last report, reloading the section must not publish.
    for (const storage of ['blocked', 'full']) {
        const f = fixture(storage);
        f.t.get = () => { throw Error('read failed'); };
        for (let i = 0; i < 4; i++) {
            const view = create(f.options);
            await flush();
            view.dispose();
            f.advance(5000);
        }
        assert.deepEqual(f.writes, []);

        let view = create(f.options);
        await flush();
        assert.equal(f.statuses.at(-1), 'error');
        f.advance(5000);
        await view.sync();
        assert.equal(f.writes.length, 0);
        assert.equal(await f.tick(), 10000);
        assert.equal(f.writes.length, 1);

        // The reload caused by that write waits a whole interval again.
        view.dispose();
        view = create(f.options);
        await flush();
        assert.equal(f.writes.length, 1);
        assert.equal(await f.tick(), 15000);
        assert.equal(f.writes.length, 2);
        assert.equal(await f.tick(), 15000);
        assert.equal(f.writes.length, 3);
        view.dispose();
    }

    // Working browser storage is record enough to publish at once.
    const stored = fixture();
    stored.t.get = async () => { throw Error('read failed'); };
    for (let i = 0; i < 3; i++) {
        const view = create(stored.options);
        await flush();
        view.dispose();
    }
    assert.equal(stored.writes.length, 1);

    const cached = fixture();
    const restored = create(cached.options);
    await flush();
    cached.page.pagehide({persisted: true});
    assert.equal(cached.timers.size, 0);
    cached.advance(20000);
    cached.setHidden(false);
    await restored.sync();
    cached.page.pageshow({persisted: false});
    await flush();
    assert.equal(cached.writes.length, 1);
    cached.page.pageshow({persisted: true});
    await flush();
    assert.equal(cached.writes.length, 2);
    assert.equal(cached.timers.size, 1);
    cached.page.pagehide({persisted: true});
    cached.advance(20000);
    cached.page.pageshow({persisted: true});
    await flush();
    assert.equal(cached.writes.length, 3);
    restored.dispose();
    assert.deepEqual(Object.keys(cached.page), []);
    assert.equal(cached.timers.size, 0);

    // A check left unanswered across a restore neither blocks the next one nor acts late.
    const late = fixture('blocked');
    const answers = [];
    late.t.get = () => new Promise(resolve => answers.push(resolve));
    const lateView = create(late.options);
    await flush();
    late.page.pagehide({persisted: true});
    late.page.pageshow({persisted: true});
    await flush();
    assert.equal(answers.length, 2);
    answers[1](0);
    await flush();
    assert.equal(late.writes.length, 1);
    answers[0](0);
    await flush();
    assert.equal(late.writes.length, 1);
    assert.equal(late.timers.size, 1);
    lateView.dispose();

    // Showing the tab while a write is pending does not repeat it.
    const pending = fixture('blocked');
    let rejectWrite;
    pending.t.set = (_scope, _access, _key, value) => {
        pending.writes.push(value);
        return new Promise((_resolve, reject) => { rejectWrite = reject; });
    };
    const pendingView = create(pending.options);
    await flush();
    pending.setHidden(true);
    pending.setHidden(false);
    await flush();
    assert.equal(pending.writes.length, 1);
    assert.equal(pending.timers.size, 1);
    rejectWrite(Error('failed'));
    await flush();
    assert.equal(pending.timers.size, 1);
    await pending.tick();
    assert.equal(pending.writes.length, 2);
    pendingView.dispose();
})().catch(err => { console.error(err); process.exitCode = 1; });
"""
    assert NODE is not None
    proc = subprocess.run(
        [NODE, "-e", script],
        env={"PRESENCE_PATH": str(POWERUP_DIR / "presence.js")},
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr


def test_section_handles_throwing_local_storage_getter_and_missing_status() -> None:
    script = r"""
const fs = require('node:fs');
const vm = require('node:vm');
let passed;
const window = {
    TrelloPowerUp: {iframe: () => ({})},
    KankanPresence: {create: options => { passed = options; }},
    setTimeout() {}, clearTimeout() {},
};
Object.defineProperty(window, 'localStorage', {
    get() { throw new Error('SecurityError'); },
});
const document = {querySelector: () => null};
vm.runInNewContext(fs.readFileSync(process.env.SECTION_PATH, 'utf8'), {
    window, document, Date, Math,
});
if (!passed || passed.storage !== null) process.exit(1);
passed.onStatus('active');
"""
    assert NODE is not None
    proc = subprocess.run(
        [NODE, "-e", script],
        env={"SECTION_PATH": str(POWERUP_DIR / "section.js")},
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
