(() => {
	let storage = null;
	try {
		storage = window.localStorage;
	} catch (_error) {}
	const status = document.querySelector('#status');
	const labels = {
		active: 'Card presence active',
		paused: 'Card presence paused',
		readonly: 'Card presence unavailable for observers',
		error: 'Card presence temporarily unavailable'
	};
	window.KankanPresence.create({
		t: window.TrelloPowerUp.iframe(),
		document,
		window,
		storage,
		now: () => Date.now(),
		setTimeout: window.setTimeout.bind(window),
		clearTimeout: window.clearTimeout.bind(window),
		random: Math.random,
		onStatus: (value) => { if (status) status.textContent = labels[value] ?? ''; }
	});
})();
