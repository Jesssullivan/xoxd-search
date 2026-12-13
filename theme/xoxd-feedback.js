/* The feedback form (feedback.html): the xoxd.ai services intake logic,
 * src/lib/services-intake.ts and ServicesIntakeForm.svelte, for three fields.
 * Every limit, the email pattern, the handler address and every word come
 * from the page's #xoxd-feedback-data, which xoxd_search/pilot.py builds from
 * the bounds file. It sends one JSON body and stores nothing. */
(function () {
	'use strict';
	var form = document.getElementById('fb-form');
	var node = document.getElementById('xoxd-feedback-data');
	if (!form || !node) return;
	var d = JSON.parse(node.textContent);
	var say = d.say;
	var email = new RegExp(d.email, 'u');
	var $ = function (id) {
		return document.getElementById(id);
	};
	var fields = ['tool', 'message', 'email'];
	var check = $('fb-check');
	var send = $('fb-send');
	var proof = '';
	if (check) {
		check.addEventListener('verified', function (e) {
			proof = (e.detail && e.detail.payload) || '';
		});
		check.addEventListener('statechange', function (e) {
			if (!e.detail || e.detail.state !== 'verified') proof = '';
		});
	}
	function fill(text, key, n) {
		return text.replace('{' + key + '}', String(n));
	}
	function values() {
		return {
			tool: $('fb-tool').value,
			message: $('fb-message').value.trim(),
			email: $('fb-email').value.trim(),
			website: $('fb-website').value
		};
	}
	// One sentence per field, its first problem only (validateServicesForm).
	function validate(v) {
		var errors = {};
		var heading = d.headings[v.tool];
		if (!heading) errors.tool = say.app;
		var max = d.buildMax - (heading || '').length - d.sep.length;
		if (v.message.length < d.min) errors.message = fill(say.message, 'min', d.min);
		else if (v.message.length > max) errors.message = fill(say.long, 'max', max);
		if (v.email.length > d.emailMax) errors.email = fill(say.long, 'max', d.emailMax);
		else if (!email.test(v.email)) errors.email = say.email;
		return errors;
	}
	function show(errors) {
		var first = null;
		fields.forEach(function (name) {
			var input = $('fb-' + name);
			var line = $('fb-' + name + '-error');
			var help = name === 'email' ? ' fb-email-help' : '';
			if (errors[name]) {
				line.textContent = errors[name];
				line.hidden = false;
				input.setAttribute('aria-invalid', 'true');
				input.setAttribute('aria-describedby', 'fb-' + name + '-error' + help);
				if (!first) first = input;
			} else {
				line.hidden = true;
				line.textContent = '';
				input.removeAttribute('aria-invalid');
				if (help) input.setAttribute('aria-describedby', help.trim());
				else input.removeAttribute('aria-describedby');
			}
		});
		if (first) first.focus();
		return !first;
	}
	function busy(on) {
		send.disabled = on;
		send.textContent = on ? say.sending : say.send;
	}
	function done() {
		form.hidden = true;
		var sent = $('fb-sent');
		sent.hidden = false;
		sent.focus();
	}
	function fail(kind) {
		var box = $('fb-error');
		$('fb-error-text').textContent = say[kind];
		box.hidden = false;
		box.scrollIntoView({ block: 'center' });
		box.focus();
	}
	form.addEventListener('submit', function (event) {
		event.preventDefault();
		$('fb-error').hidden = true;
		var v = values();
		// A filled honeypot is told what everyone is told, and nothing is sent.
		if (v.website.trim()) return done();
		if (!show(validate(v))) return;
		var body = {
			organization: d.organization,
			build: d.headings[v.tool] + d.sep + v.message,
			scale: d.scale,
			email: v.email,
			code_access: false,
			website: v.website,
			intent: d.intent
		};
		if (proof) body.altcha = proof;
		busy(true);
		var controller = new AbortController();
		var timer = setTimeout(function () {
			controller.abort();
		}, d.timeout);
		fetch(d.endpoint, {
			method: d.method,
			headers: { 'content-type': d.type },
			body: JSON.stringify(body),
			credentials: 'omit',
			signal: controller.signal
		})
			.then(function (res) {
				if (res.ok) done();
				else fail('refused');
			})
			.catch(function (err) {
				fail(err && err.name === 'AbortError' ? 'timeout' : 'unreachable');
			})
			.then(function () {
				clearTimeout(timer);
				busy(false);
			});
	});
	$('fb-retry').addEventListener('click', function () {
		$('fb-error').hidden = true;
		proof = '';
		if (check && check.reset) {
			check.reset();
			check.solve();
		}
		send.focus();
	});
})();
