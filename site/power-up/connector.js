window.TrelloPowerUp.initialize({
	'card-back-section': (t) => ({
		title: 'kankan',
		icon: new URL('./icon.svg', window.location.href).href,
		content: {
			type: 'iframe',
			url: t.signUrl('./section.html'),
			height: 54
		}
	})
});
