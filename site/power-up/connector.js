(() => {
	const THROTTLE_MS = 30000;
	const STORAGE_PREFIX = 'kankan.turboActivitySentAt:';
	const lastSentByBoard = new Map();
	const inFlightByBoard = new Map();

	function readStored(key) {
		try {
			const raw = sessionStorage.getItem(key);
			if (raw === null || raw === '') {
				return null;
			}
			const parsed = Number(raw);
			return Number.isFinite(parsed) && parsed > 0 ? parsed : null;
		} catch (_err) {
			return null;
		}
	}

	function writeStored(key, value) {
		try {
			sessionStorage.setItem(key, String(value));
		} catch (_err) {
			// Ignore storage errors (blocked or full sessionStorage).
		}
	}

	function recordActivity(t) {
		const boardId = (typeof t.getContext === 'function' && t.getContext()?.board) || 'default';
		const storageKey = STORAGE_PREFIX + boardId;
		const now = Date.now();
		if (inFlightByBoard.get(boardId)) {
			return;
		}
		const memSent = lastSentByBoard.get(boardId);
		const storedSent = readStored(storageKey);
		const candidates = [];
		if (typeof memSent === 'number') {
			candidates.push(memSent);
		}
		if (typeof storedSent === 'number') {
			candidates.push(storedSent);
		}
		if (candidates.length > 0) {
			const elapsed = now - Math.max(...candidates);
			if (elapsed >= 0 && elapsed < THROTTLE_MS) {
				return;
			}
		}
		inFlightByBoard.set(boardId, true);
		let canWrite;
		try {
			canWrite = typeof t.memberCanWriteToModel === 'function'
				? Promise.resolve(t.memberCanWriteToModel('board'))
				: Promise.resolve(true);
		} catch (_err) {
			inFlightByBoard.delete(boardId);
			return;
		}
		canWrite
			.then((allowed) => {
				if (!allowed) {
					return undefined;
				}
				return Promise.resolve(t.set('board', 'shared', 'turboActivityAt', now))
					.then(() => {
						lastSentByBoard.set(boardId, now);
						writeStored(storageKey, now);
					});
			})
			.catch(() => {})
			.finally(() => {
				inFlightByBoard.delete(boardId);
			});
	}

	window.TrelloPowerUp.initialize({
		'board-buttons': (t) => {
			recordActivity(t);
			return [];
		},
		'card-back-section': (t) => {
			recordActivity(t);
			return {
				title: 'kankan',
				icon: new URL('./icon.svg', window.location.href).href,
				content: {
					type: 'iframe',
					url: t.signUrl('./section.html'),
					height: 54
				}
			};
		}
	});
})();
