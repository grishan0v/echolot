// The agent at work, on its investigation's page. The page loads itself again
// where script is off; with script on it asks this server every two seconds
// what the agent is doing and how long it has worked, says both in place, and
// draws the page anew when a round came in, the investigation closed, or the
// agent ended: the page drawn anew says how it ended (`echolot.chime`).
//
// While it works, the dot beside what it does breathes, as long as someone
// can see it, and a sentence that changes rolls over to its new words
// (`echolot.motion`).
(function () {
  var E = window.echolot, box = E.$('dig'), url = box && box.getAttribute('data-poll'), M = E.motion;
  if (box && box.getAttribute('data-state') === 'running' && M) M.loop(box, 'beating');
  if (!url || !window.fetch || !window.DOMParser) return;
  var phase = E.$('dig-phase'), said = E.$('dig-said'), quiet = E.$('dig-quiet'), quietText = E.$('dig-quiet-t');
  var ran = E.$('dig-ran');
  var rev = box.getAttribute('data-rev');
  function later() { setTimeout(look, 2000); }
  function look() {
    fetch(url, { cache: 'no-store', credentials: 'same-origin' }).then(function (reply) {
      if (!reply.ok) throw new Error('refused');
      return reply.text();
    }).then(function (text) {
      var now = new DOMParser().parseFromString(text, 'text/html').getElementById('dig-now');
      if (!now || now.getAttribute('data-state') !== 'running' || now.getAttribute('data-rev') !== rev) {
        E.ended(); location.replace(location.pathname); return;
      }
      var words = now.getAttribute('data-said') || '';
      if (phase && phase.textContent !== words) { if (M) M.say(phase, words); else phase.textContent = words; }
      if (said && said.textContent !== words) said.textContent = words;
      var long = now.getAttribute('data-ran') || '';
      if (ran && long && ran.textContent !== long) { if (M) M.say(ran, long); else ran.textContent = long; }
      var q = now.getAttribute('data-quiet') || '';
      if (quiet && quietText) { quiet.hidden = !q; if (quietText.textContent !== q) quietText.textContent = q; }
      if (now.getAttribute('data-stopping')) E.all('#dig button[type="submit"]').forEach(function (b) { b.disabled = true; });
      later();
    }).catch(later);
  }
  later();
})();
