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
			if (disposed || readonly || hidden()) return;
			clear();
			timer = setTimeout(() => sync({ force }), delay + Math.floor(random() * 2000));
		}
		// An archived card gets no status and no timer; only a redraw or a visibility change resumes it.
		function pauseIfArchived(card) {
			archived = Boolean(card.closed);
			if (archived) onStatus('archived');
			return archived;
		}
		async function sync({ force = false } = {}) {
			clear();
			if (disposed || readonly) return;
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
			try {
				if (!await t.memberCanWriteToModel('card')) {
					readonly = true;
					onStatus('readonly');
					return;
				}
				const card = await t.card('closed');
				if (disposed || hidden()) return;
				if (pauseIfArchived(card)) return;
				const current = now();
				const raw = read();
				let local = Number(raw);
				if (!Number.isFinite(local) || local <= 0 || local > current + SKEW) local = 0;
				let remote = 0;
				try {
					const value = await t.get('card', 'shared', 'presenceAt');
					if (typeof value === 'number' && Number.isFinite(value) && value > 0) remote = value;
				} catch (_error) {}
				if (disposed || hidden()) return;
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
				const latest = force ? local : Math.max(local, remote);
				if (latest > 0 && current - latest < INTERVAL) {
					onStatus('active');
					schedule(Math.min(INTERVAL, Math.max(0, INTERVAL - (current - latest))));
					return;
				}
				// Check permissions again immediately before publishing.
				if (!await t.memberCanWriteToModel('card')) {
					readonly = true;
					onStatus('readonly');
					return;
				}
				const latestCard = await t.card('closed');
				if (disposed || hidden()) return;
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
				try {
					await t.set('card', 'shared', 'presenceAt', timestamp);
					if (!disposed && !hidden()) onStatus('active');
				} catch (_error) {
					if (read() === String(timestamp)) write(previous);
					if (!disposed && !hidden()) onStatus('error');
				}
				schedule(INTERVAL);
			} catch (_error) {
				if (!disposed && !hidden()) {
					onStatus('error');
					schedule(INTERVAL);
				}
			} finally {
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
		function visibility() {
			if (readonly || disposed) return;
			if (hidden()) {
				clear();
				if (!archived) onStatus('paused');
			} else {
				void sync();
			}
		}
		function dispose() {
			disposed = true;
			clear();
			document.removeEventListener('visibilitychange', visibility);
			if (options.window) {
				options.window.removeEventListener('pagehide', dispose);
				options.window.removeEventListener('beforeunload', dispose);
			}
		}
		document.addEventListener('visibilitychange', visibility);
		if (options.window) {
			options.window.addEventListener('pagehide', dispose);
			options.window.addEventListener('beforeunload', dispose);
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
