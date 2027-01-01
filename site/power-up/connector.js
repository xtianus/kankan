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

	// The same tab can rerender both capabilities at the presence refresh cadence.
	const capabilityCalls = new Map();

	function recordVisit(t, cardSection) {
		const context = typeof t.getContext === 'function' ? t.getContext() : null;
		if (context?.board && (!cardSection || context.card)) {
			const key = 'kankan.turboCapabilityAt:' + context.board + (cardSection ? ':' + context.card : '');
			const now = Date.now();
			const last = capabilityCalls.get(key) ?? readStored(key);
			capabilityCalls.set(key, now);
			writeStored(key, now);
			const sent = lastSentByBoard.get(context.board) ?? readStored(STORAGE_PREFIX + context.board);
			if (sent !== null && last !== null && now >= last && now - last < 20000) {
				return;
			}
		}
		recordActivity(t);
	}

	window.TrelloPowerUp.initialize({
		'board-buttons': (t) => {
			recordVisit(t, false);
			return [];
		},
		'card-back-section': (t) => {
			recordVisit(t, true);
			return {
				title: 'kankan',
				icon: new URL('./icon.svg', window.location.href).href,
				content: {
					type: 'iframe',
					url: t.signUrl('./section.html'),
					height: 40
				}
			};
		}
	});
})();
