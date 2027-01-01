(function (root, factory) {
	if (typeof module !== 'undefined' && module.exports) {
		module.exports = factory();
	} else {
		root.KankanPresence = factory();
	}
})(typeof window !== 'undefined' ? window : globalThis, function () {
	const INTERVAL = 15000;
	const SKEW = 5000;

	function create(options) {
		const { t, document, storage, now, setTimeout, clearTimeout, random, onStatus } = options;
		let disposed = false;
		let suspended = false;
		let run = 0; // Changes on every pause, so a check begun before it cannot act after it.
		let ownTs = 0; // This mount's last publish, known even when nothing else can be read.
		let notBefore = 0; // Earliest publish while neither Trello nor browser storage has a record.
		let readonly = false;
		let inFlight = false;
		let pendingSync = false;
		let pendingForce = false;
		let archived = false;
		let timer = null;
		let key = null;
		try {
			const context = t.getContext();
			if (typeof context.board === 'string' && context.board &&
				typeof context.card === 'string' && context.card) {
				key = 'kankan:presence:' + context.board + ':' + context.card;
			}
		} catch (_error) {}

		function read(suffix = '') {
			try { return key && storage ? storage.getItem(key + suffix) : null; } catch (_error) { return null; }
		}
		function write(value, suffix = '') {
			try {
				if (key && storage) {
					if (value === null) storage.removeItem(key + suffix);
					else storage.setItem(key + suffix, value);
				}
			} catch (_error) {}
		}
		function hidden() {
			return document.hidden || document.visibilityState === 'hidden';
		}
		function clear() {
			if (timer !== null) clearTimeout(timer);
			timer = null;
		}
		function schedule(delay, force = false) {
			if (disposed || suspended || readonly || hidden()) return;
			clear();
			timer = setTimeout(() => sync({ force }), delay + Math.floor(random() * 2000));
		}
		// An archived card gets no status and no timer; only a redraw or a visibility change resumes it.
		function pauseIfArchived(card) {
			archived = Boolean(card.closed);
			if (archived) onStatus('archived');
			return archived;
		}
		// Gives up on the check in progress: its promises may settle late, or never.
		function abandon() {
			run++;
			inFlight = false;
			pendingSync = false;
			pendingForce = false;
			clear();
		}
		async function sync({ force = false } = {}) {
			clear();
			if (disposed || suspended || readonly) return;
			if (hidden()) {
				if (!archived) onStatus('paused');
				return;
			}
			if (inFlight) {
				pendingSync = true;
				pendingForce = pendingForce || force;
				return;
			}
			inFlight = true;
			const mine = run;
			const stale = () => disposed || mine !== run || hidden();
			try {
				const writable = await t.memberCanWriteToModel('card');
				if (stale()) return;
				if (!writable) {
					readonly = true;
					onStatus('readonly');
					return;
				}
				const card = await t.card('closed');
				if (stale()) return;
				if (pauseIfArchived(card)) return;
				const current = now();
				const raw = read();
				let local = Number(raw);
				if (!Number.isFinite(local) || local <= 0 || local > current + SKEW) local = 0;
				let remote = 0;
				let remoteRead = false;
				try {
					const value = await t.get('card', 'shared', 'presenceAt');
					remoteRead = true;
					if (typeof value === 'number' && Number.isFinite(value) && value > 0) remote = value;
				} catch (_error) {}
				if (stale()) return;
				const retryKey = ':skew-retry';
				const storedRetry = read(retryKey);
				if (!force && remote > current + SKEW) {
					let retryAt = Number(storedRetry);
					if (!(retryAt > 0 && retryAt <= current + INTERVAL)) {
						retryAt = current + INTERVAL;
						write(String(retryAt), retryKey);
					}
					if (retryAt > current) {
						onStatus('active');
						schedule(retryAt - current, true);
						return;
					}
					force = true;
				}
				if (storedRetry !== null) write(null, retryKey);
				const own = ownTs <= current + SKEW ? ownTs : 0;
				const latest = Math.max(local, own, force ? 0 : remote);
				if (latest > 0 && current - latest < INTERVAL) {
					onStatus('active');
					schedule(Math.min(INTERVAL, Math.max(0, INTERVAL - (current - latest))));
					return;
				}
				// Check permissions again immediately before publishing.
				const stillWritable = await t.memberCanWriteToModel('card');
				if (stale()) return;
				if (!stillWritable) {
					readonly = true;
					onStatus('readonly');
					return;
				}
				const latestCard = await t.card('closed');
				if (stale()) return;
				if (pauseIfArchived(latestCard)) return;
				const previous = read();
				const timestamp = now();
				const newerLocal = Number(previous);
				if (Number.isFinite(newerLocal) && newerLocal > 0 &&
					newerLocal <= timestamp + SKEW && timestamp - newerLocal < INTERVAL) {
					onStatus('active');
					schedule(Math.min(INTERVAL, Math.max(0, INTERVAL - (timestamp - newerLocal))));
					return;
				}
				write(String(timestamp));
				// A publish reloads the section. With no record that survives the reload, only
				// publish after this mount has waited one interval, or each reload would publish.
				if (!remoteRead && read() !== String(timestamp)) {
					if (!(notBefore > 0 && notBefore <= timestamp + INTERVAL)) {
						notBefore = timestamp + INTERVAL;
					}
					if (notBefore > timestamp) {
						onStatus('error');
						schedule(notBefore - timestamp);
						return;
					}
				}
				const previousOwn = ownTs;
				ownTs = timestamp;
				notBefore = timestamp + INTERVAL;
				try {
					await t.set('card', 'shared', 'presenceAt', timestamp);
					if (!stale()) onStatus('active');
				} catch (_error) {
					if (read() === String(timestamp)) write(previous);
					if (ownTs === timestamp) ownTs = previousOwn;
					if (!stale()) onStatus('error');
				}
				if (!stale()) schedule(INTERVAL);
			} catch (_error) {
				if (!stale()) {
					onStatus('error');
					schedule(INTERVAL);
				}
			} finally {
				// An abandoned check leaves these to the check that replaced it.
				if (mine === run) {
					inFlight = false;
					const follow = pendingSync;
					const followForce = pendingForce;
					pendingSync = false;
					pendingForce = false;
					if (follow && !disposed && !readonly && !hidden()) {
						void sync({ force: followForce });
					}
				}
			}
		}
		function visibility() {
			if (readonly || disposed || suspended) return;
			if (hidden()) {
				abandon();
				if (!archived) onStatus('paused');
			} else {
				void sync();
			}
		}
		// The browser may keep a left page and restore it later, so leaving it only suspends.
		function suspend() {
			suspended = true;
			abandon();
		}
		function restore(event) {
			if (disposed || !event.persisted) return;
			suspended = false;
			void sync();
		}
		function dispose() {
			disposed = true;
			abandon();
			document.removeEventListener('visibilitychange', visibility);
			if (options.window) {
				options.window.removeEventListener('pagehide', suspend);
				options.window.removeEventListener('pageshow', restore);
			}
		}
		document.addEventListener('visibilitychange', visibility);
		if (options.window) {
			options.window.addEventListener('pagehide', suspend);
			options.window.addEventListener('pageshow', restore);
		}
		void sync();
		if (typeof t.render === 'function') {
			// A restore can arrive while a check that still sees the card archived is in flight.
			t.render(() => {
				if (archived || inFlight) void sync();
			});
		}
		return { sync, dispose };
	}
	return { create };
});
