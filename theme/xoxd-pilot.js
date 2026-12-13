/* The pilot banner's close button: set the cookie, remove the banner, no reload. */
(function () {
	var b = document.getElementById('xoxd-pilot');
	if (!b) return;
	b.querySelector('form').addEventListener('submit', function (e) {
		e.preventDefault();
		document.cookie = 'xoxd_pilot=closed; Max-Age=31536000; Path=/; SameSite=Lax' + (location.protocol === 'https:' ? '; Secure' : '');
		b.remove();
		var q = document.getElementById('q');
		if (q) q.focus();
	});
})();
