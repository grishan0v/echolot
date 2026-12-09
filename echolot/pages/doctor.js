// Check computer. The button is the start page head's, sending the card's
// form, and works without any of this: the checks run, and the start page
// comes back with their verdict. With script
// on, the rows of the card are redrawn in place with what each check said;
// a press that gets no rows back is sent as the form instead. Where every
// check passed, the answer says where the page reads the new verdict
// (data-again), and the page goes there: the head and Readiness follow at
// once, not only the card.
(function () {
  var E = window.echolot, form = E.$('doctor-form'), rows = E.$('doctor-rows'), go = E.$('doctor-go');
  if (!form || !rows || !go || !window.fetch) return;
  var word = go.textContent;
  form.addEventListener('submit', function (ev) {
    ev.preventDefault();
    go.disabled = true; go.textContent = W('doctor.running'); rows.setAttribute('aria-busy', 'true');
    // A URLSearchParams body is sent as a form, the only body the server reads.
    fetch(form.action, { method: 'POST', cache: 'no-store', credentials: 'same-origin',
                         body: new URLSearchParams({ rows: '1' }) })
      .then(function (reply) { if (!reply.ok) throw new Error(reply.status); return reply.text(); })
      .then(function (html) {
        rows.innerHTML = html;
        var again = rows.querySelector('[data-again]');
        if (again) { window.location.assign(again.getAttribute('data-again')); return; }
        rows.removeAttribute('aria-busy'); go.disabled = false; go.textContent = word;
      }, function () { form.submit(); });
  });
})();
