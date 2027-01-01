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
		let timer = null;
		let key = null;
		try {
			const context = t.getContext();
			if (typeof context.board === 'string' && context.board &&
				typeof context.card === 'string' && context.card) {
				key = 'kankan:presence:' + context.board + ':' + context.card;
			}
		} catch (_error) {}

		function read() {
			try { return key && storage ? storage.getItem(key) : null; } catch (_error) { return null; }
		}
		function write(value) {
			try {
				if (key && storage) {
					if (value === null) storage.removeItem(key);
					else storage.setItem(key, value);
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
		async function sync({ force = false } = {}) {
			clear();
			if (disposed || readonly) return;
			if (hidden()) {
				onStatus('paused');
				return;
			}
			if (inFlight) {
				pendingSync = true;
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
				if (card.closed || disposed || hidden()) return;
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
				if (!force && remote > current + SKEW) {
					onStatus('active');
					schedule(INTERVAL, true);
					return;
				}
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
				if (latestCard.closed || disposed || hidden()) return;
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
				if (pendingSync && !disposed && !readonly && !hidden()) {
					pendingSync = false;
					void sync();
				}
			}
		}
		function visibility() {
			if (readonly || disposed) return;
			if (hidden()) {
				clear();
				onStatus('paused');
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
		return { sync, dispose };
	}
	return { create };
});
