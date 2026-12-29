(() => {
	const t = window.TrelloPowerUp.iframe();
	const { board, card } = t.getContext();
	const isId = (id) => typeof id === 'string' && /^[0-9a-f]{24}$/.test(id);
	if (!isId(board) || !isId(card) || PRESENCE_ORIGIN.includes('REPLACE-ME')) return;

	const url = new URL(PRESENCE_ORIGIN);
	if (url.protocol !== 'wss:') return;
	url.pathname = `/v1/boards/${board}/views`;

	let mounted = true;
	let active = null;
	let candidate = null;
	let retryTimer;
	let refreshTimer;
	let livenessTimer;
	let backoff = 250;

	function retry() {
		if (!mounted || retryTimer || candidate) return;
		retryTimer = setTimeout(() => {
			retryTimer = undefined;
			connect();
		}, backoff);
		backoff = Math.min(backoff * 2, 5000);
	}

	function connect() {
		if (!mounted || candidate) return;
		const socket = new WebSocket(url);
		const view = { socket, lastChallenge: Date.now() };
		const connectTimeout = setTimeout(() => socket.close(), 8000);
		candidate = view;

		socket.addEventListener('message', async (event) => {
			if (!mounted || (view !== active && view !== candidate)) return;
			try {
				const frame = JSON.parse(event.data);
				if (frame.type === 'challenge' && typeof frame.nonce === 'string') {
					view.lastChallenge = Date.now();
					if (view === active) {
						socket.send(JSON.stringify({ type: 'heartbeat', nonce: frame.nonce }));
					} else {
						const token = await t.jwt();
						if (mounted && view === candidate && socket.readyState === WebSocket.OPEN) {
							socket.send(JSON.stringify({
								type: 'authenticate', nonce: frame.nonce, cardId: card, token
							}));
						}
					}
				} else if (frame.type === 'authenticated' && view === candidate) {
					clearTimeout(connectTimeout);
					const previous = active;
					active = view;
					candidate = null;
					backoff = 250;
					previous?.socket.close();
					clearTimeout(refreshTimer);
					const remaining = frame.expiresAt - Date.now();
					const refreshLead = Math.min(60000, remaining / 4);
					refreshTimer = setTimeout(connect, Math.max(1000, remaining - refreshLead));
				}
			} catch {
				socket.close();
			}
		});

		socket.addEventListener('close', () => {
			clearTimeout(connectTimeout);
			if (view === active) {
				active = null;
				clearTimeout(refreshTimer);
				retry();
			} else if (view === candidate) {
				candidate = null;
				retry();
			}
		});
	}

	function resume() {
		if (!mounted) return;
		const stale = (view) => view && Date.now() - view.lastChallenge > 20000;
		if (stale(active)) {
			active.socket.close();
			active = null;
			clearTimeout(refreshTimer);
		}
		const replacementStale = stale(candidate);
		if (replacementStale) {
			candidate.socket.close();
			candidate = null;
		}
		if (!active || replacementStale) retry();
	}

	// This timer only recovers a dead transport. The Worker controls expiry.
	function start() {
		connect();
		livenessTimer = setInterval(resume, 5000);
	}

	window.addEventListener('pagehide', () => {
		mounted = false;
		clearInterval(livenessTimer);
		clearTimeout(retryTimer);
		retryTimer = undefined;
		clearTimeout(refreshTimer);
		active?.socket.close();
		candidate?.socket.close();
		active = null;
		candidate = null;
	});
	window.addEventListener('pageshow', (event) => {
		if (!event.persisted) return;
		mounted = true;
		start();
	});
	window.addEventListener('online', resume);
	document.addEventListener('visibilitychange', () => {
		if (!document.hidden) resume();
	});
	start();
})();
