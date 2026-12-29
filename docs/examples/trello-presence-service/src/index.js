import { importSPKI, jwtVerify } from 'jose';

const ID = /^[0-9a-f]{24}$/;
const HEARTBEAT_INTERVAL = 10000;
const HEARTBEAT_LIFETIME = 20000;
const AUTH_TIMEOUT = 5000;
const MAX_PENDING = 32;
const MAX_PENDING_PER_IP = 8;
const encoder = new TextEncoder();
const empty = (status) => new Response('', { status, headers: { 'Cache-Control': 'no-store' } });

export default {
	async fetch(request, env) {
		const match = /^\/v1\/boards\/([0-9a-f]{24})\/(views|open-cards)$/.exec(new URL(request.url).pathname);
		if (request.method !== 'GET' || !match || match[1] !== env.BOARD_ID || !ID.test(env.POWER_UP_ID)) return empty(404);
		if (match[2] === 'views') {
			if (request.headers.get('Origin') !== env.PAGES_ORIGIN || request.headers.get('Upgrade')?.toLowerCase() !== 'websocket') return empty(403);
		} else {
			const supplied = encoder.encode(request.headers.get('Authorization') || '');
			const expected = encoder.encode(`Bearer ${env.PRESENCE_BEARER}`);
			if (!/^[0-9a-f]{64}$/.test(env.PRESENCE_BEARER || '') || supplied.length !== expected.length || !crypto.subtle.timingSafeEqual(supplied, expected)) return empty(401);
		}
		return env.PRESENCE.get(env.PRESENCE.idFromName(match[1])).fetch(request);
	}
};

export class Presence {
	constructor(ctx, env) {
		this.ctx = ctx;
		this.env = env;
		this.keys = [];
		this.keysFetched = 0;
		this.nextKeyFetch = 0;
		this.keyRequest = null;
		this.enabledCache = null;
		this.enabledRequest = null;
	}

	async fetch(request) {
		if (new URL(request.url).pathname.endsWith('/open-cards')) {
			const now = Date.now();
			const ids = new Set();
			for (const socket of this.ctx.getWebSockets()) {
				const state = socket.deserializeAttachment();
				if (!state || socket.readyState !== WebSocket.OPEN) continue;
				if (state.deadline <= now || (state.expiresAt && state.expiresAt <= now)) {
					this.close(socket);
				} else if (state.cardId) {
					ids.add(state.cardId);
				}
			}
			return Response.json({ boardId: this.env.BOARD_ID, cardIds: [...ids] }, { headers: { 'Cache-Control': 'no-store' } });
		}
		const source = request.headers.get('CF-Connecting-IP') || '';
		const sockets = this.ctx.getWebSockets();
		if (sockets.length >= 256) return empty(503);
		const pending = sockets.map(socket => socket.deserializeAttachment()).filter(state => state && !state.cardId);
		if (pending.length >= MAX_PENDING || pending.filter(state => state.source === source).length >= MAX_PENDING_PER_IP) {
			return empty(429);
		}
		const [client, socket] = Object.values(new WebSocketPair());
		this.ctx.acceptWebSocket(socket);
		const now = Date.now();
		this.challenge(socket, { deadline: now + AUTH_TIMEOUT, source }, now);
		if (await this.ctx.storage.getAlarm() === null) await this.ctx.storage.setAlarm(now + 5000);
		return new Response(null, { status: 101, webSocket: client });
	}

	challenge(socket, state, now) {
		delete state.pending;
		state.nonce = crypto.randomUUID();
		state.issued = now;
		socket.serializeAttachment(state);
		socket.send(JSON.stringify({ type: 'challenge', nonce: state.nonce }));
	}

	async alarm() {
		const now = Date.now();
		for (const socket of this.ctx.getWebSockets()) {
			const state = socket.deserializeAttachment();
			if (!state || socket.readyState !== WebSocket.OPEN) continue;
			if (state.deadline <= now || (state.expiresAt && state.expiresAt <= now)) {
				this.close(socket);
			} else if (state.cardId && now - state.issued >= HEARTBEAT_INTERVAL) {
				try {
					this.challenge(socket, state, now);
				} catch {
					this.close(socket);
				}
			}
		}
		if (this.ctx.getWebSockets().some(socket => socket.readyState === WebSocket.OPEN)) await this.ctx.storage.setAlarm(Date.now() + 5000);
	}

	async requestTrello(path) {
		const { TRELLO_API_KEY: key, TRELLO_API_TOKEN: token } = this.env;
		if (!key || !token) throw new Error('Trello credentials missing');
		const result = await fetch(`https://api.trello.com/1/${path}`, {
			headers: { Authorization: `OAuth oauth_consumer_key="${key}", oauth_token="${token}"` },
			redirect: 'error',
			signal: AbortSignal.timeout(2500)
		});
		if (!result.ok) throw new Error('Trello unavailable');
		return result.json();
	}

	async enabled() {
		const now = Date.now();
		if (this.enabledCache && now < this.enabledCache.until) return this.enabledCache.value;
		this.enabledRequest ??= this.fetchEnabled().finally(() => { this.enabledRequest = null; });
		return this.enabledRequest;
	}

	async fetchEnabled() {
		const now = Date.now();
		const plugins = await this.requestTrello(`boards/${this.env.BOARD_ID}/boardPlugins`);
		if (!Array.isArray(plugins)) throw new Error('Invalid plugins');
		const value = plugins.some(plugin => (plugin.idPlugin ?? plugin.id) === this.env.POWER_UP_ID);
		this.enabledCache = { value, until: now + 5000 };
		return value;
	}

	async refreshKeys(force = false) {
		const now = Date.now();
		if (this.keyRequest) return this.keyRequest;
		if ((!force && this.keys.length && now - this.keysFetched < 3600000) || now < this.nextKeyFetch) return;
		this.keyRequest = this.fetchKeys().then(
			() => { this.nextKeyFetch = Date.now() + 60000; },
			(error) => {
				this.nextKeyFetch = Date.now() + 2000;
				throw error;
			}
		).finally(() => { this.keyRequest = null; });
		return this.keyRequest;
	}

	async fetchKeys() {
		const result = await fetch('https://api.trello.com/1/resource/jwt-public-keys', { signal: AbortSignal.timeout(3000) });
		if (!result.ok) throw new Error('Keys unavailable');
		const data = await result.json();
		if (!Array.isArray(data.keys) || !data.keys.length || data.keys.length > 20) throw new Error('Invalid keys');
		this.keys = await Promise.all(data.keys.map(key => importSPKI(key.replaceAll('\\n', '\n'), 'RS256')));
		this.keysFetched = Date.now();
	}

	async verify(token) {
		await this.refreshKeys();
		for (let attempt = 0; attempt < 2; attempt++) {
			for (const key of this.keys) {
				try {
					const { payload } = await jwtVerify(token, key, { algorithms: ['RS256'], issuer: 'trello', requiredClaims: ['exp'] });
					if (payload.idBoard !== this.env.BOARD_ID || payload.idPlugin !== this.env.POWER_UP_ID || (typeof payload.idMember !== 'string' || !ID.test(payload.idMember))) throw new Error('Invalid claims');
					return payload;
				} catch { /* Try the next published key. */ }
			}
			await this.refreshKeys(true);
		}
		throw new Error('Invalid token');
	}

	async webSocketMessage(socket, message) {
		try {
			if (typeof message !== 'string' || encoder.encode(message).length > 16384) throw new Error('Invalid frame');
			const data = JSON.parse(message);
			const state = socket.deserializeAttachment();
			const now = Date.now();
			if (!state?.nonce || data.nonce !== state.nonce || now >= state.deadline || now >= state.issued + HEARTBEAT_LIFETIME) throw new Error('Invalid challenge');
			const { issued, nonce } = state;
			// Consume the challenge before awaiting any external reads.
			state.nonce = null;
			state.pending = nonce;
			socket.serializeAttachment(state);
			if (!state.cardId) {
				if (data.type !== 'authenticate' || typeof data.token !== 'string' || typeof data.cardId !== 'string' || !ID.test(data.cardId)) throw new Error('Invalid authentication');
				const [payload, memberships, enabled] = await Promise.all([
					this.verify(data.token),
					this.requestTrello(`boards/${this.env.BOARD_ID}/memberships`),
					this.enabled()
				]);
				if (!enabled) throw new Error('Disabled');
				if (!Array.isArray(memberships) || !memberships.some(m => m.idMember === payload.idMember && m.unconfirmed === false && ['admin', 'normal'].includes(m.memberType))) throw new Error('Not a writer');
				delete state.source;
				state.cardId = data.cardId;
				state.expiresAt = payload.exp * 1000;
			} else if (data.type !== 'heartbeat' || !await this.enabled()) {
				throw new Error('Heartbeat refused');
			}
			if (socket.readyState !== WebSocket.OPEN || socket.deserializeAttachment()?.pending !== nonce || Date.now() >= state.deadline || Date.now() >= issued + HEARTBEAT_LIFETIME || Date.now() >= state.expiresAt) throw new Error('Expired');
			delete state.pending;
			state.deadline = issued + HEARTBEAT_LIFETIME;
			socket.serializeAttachment(state);
			if (data.type === 'authenticate') socket.send(JSON.stringify({ type: 'authenticated', expiresAt: state.expiresAt }));
		} catch {
			this.close(socket);
		}
	}

	close(socket) {
		try { socket.serializeAttachment(null); socket.close(1000, 'Presence ended'); } catch { /* Already closed. */ }
	}

	webSocketClose(socket) { this.close(socket); }
	webSocketError(socket) { this.close(socket); }
}
