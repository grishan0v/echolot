// The start page: a button that copies the command beside it. Where the
// clipboard is refused, the command is selected instead, ready for a copy by hand.
(function () {
  var E = window.echolot;
  function select(el) {
    var range = document.createRange(); range.selectNodeContents(el);
    var sel = window.getSelection(); sel.removeAllRanges(); sel.addRange(range);
  }
  E.all('[data-copy]').forEach(function (btn) {
    var src = E.$(btn.getAttribute('data-copy')), said = E.$('next-said'), word = btn.textContent, back = null;
    function say(text, shown) {
      btn.textContent = shown; if (said) said.textContent = text;
      clearTimeout(back); back = setTimeout(function () { btn.textContent = word; }, 2000);
    }
    function byHand() {
      select(src);
      var done = false;
      try { done = document.execCommand('copy'); } catch (err) { done = false; }
      if (done) say(W('kit.copied'), W('kit.copied')); else say(W('kit.selected_copy'), W('kit.selected'));
    }
    btn.addEventListener('click', function () {
      if (!src) return;
      var text = src.textContent;
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).then(function () { say(W('kit.copied'), W('kit.copied')); }, byHand);
      } else byHand();
    });
  });
})();

// The button that checks the app. It is a form and works without any of
// this; with script on, the button and the line beside it follow the choice
// of a scenario and the number of launches, and the list of a run is redrawn
// in place instead of the whole page being loaded again.
(function () {
  var E = window.echolot, form = E.$('check-form'), go = E.$('check-go'), hint = E.$('check-hint');
  // A sentence of the page's, with a name written in backticks as code.
  function say(el, text) {
    el.textContent = '';
    String(text).split('`').forEach(function (part, i) {
      var node = i % 2 ? document.createElement('code') : document.createTextNode('');
      node.textContent = part; el.appendChild(node);
    });
  }
  if (form && go && hint) {
    var offers = {};
    try { offers = JSON.parse(form.getAttribute('data-offers') || '{}'); } catch (err) { offers = {}; }
    var count = E.$('launches'), field = E.$('launches-f'), anew = E.$('check-anew'), typed = false;
    function picked() {
      var one = E.all('input[name="what"]').filter(function (el) { return el.type !== 'radio' || el.checked; })[0];
      return one ? offers[one.value] : null;
    }
    // The number in the field, when it is one the server takes; '' else.
    function number() {
      if (!count || count.disabled || !count.validity.valid || !/^[0-9]+$/.test(count.value)) return '';
      return String(parseInt(count.value, 10));
    }
    // `chose`: another scenario was chosen. The field takes its number,
    // unless one was typed: that one is the person's.
    function show(chose) {
      var offer = picked(); if (!offer) return;
      if (count) {
        if (chose && !typed && offer.n) count.value = String(offer.n);
        // A choice whose launches a macrobenchmark decides takes no number:
        // none is shown, and none is sent.
        if (field) field.hidden = !offer.asks;
        count.disabled = !offer.asks;
      }
      var n = number(), wrong = !!count && !count.disabled && !n;
      if (count) {
        if (wrong) count.setAttribute('aria-invalid', 'true'); else count.removeAttribute('aria-invalid');
      }
      go.textContent = offer.label;
      go.disabled = !!offer.why;
      say(hint, offer.why || (wrong ? W('start.count.wrong', { min: count.min, max: count.max })
        : (offer.hints && offer.hints[n]) || offer.hint));
      // What a press runs says the number a press would send.
      if (n && offer.hints && offer.hints[n]) {
        E.all('pre[data-n]').forEach(function (pre) { pre.textContent = pre.textContent.replace(/ -n [0-9]+/, ' -n ' + n); });
      }
      if (anew) anew.hidden = !offer.anew;
    }
    E.all('input[name="what"]').forEach(function (el) { el.addEventListener('change', function () { show(true); }); });
    if (count) count.addEventListener('input', function () { typed = true; show(false); });
    // One press is one press: a second click while the first is on its way
    // would be answered "a check is already running" in place of the run.
    var sent = false;
    form.addEventListener('submit', function (ev) { if (sent) ev.preventDefault(); sent = true; });
    window.addEventListener('pageshow', function () { sent = false; });
    // A browser may bring the page back with another choice than it was drawn with.
    show(false);
  }

  var run = E.$('run'), url = run && run.getAttribute('data-poll'), live = E.$('run-live'), said = E.$('run-said');
  var M = E.motion;
  // While the phone works, the mark in the top bar pings slowly and what is
  // under way breathes, as long as someone can see them (`motion.loop`).
  if (run && run.getAttribute('data-state') === 'running' && M) {
    var mark = document.querySelector('.top .mark');
    if (mark) M.loop(mark, 'ping');
    M.loop(run, 'beating');
  }
  if (!url || !live || !window.fetch || !window.DOMParser) return;
  var last = null;
  function later() { setTimeout(ask, 1000); }

  // The run as the server drew it is put in place piece by piece, and only
  // what changed: a step under way keeps breathing, a time moves on in
  // place, a fill glides. `data-k` names a piece that is new when its name
  // is: the stages of the next launch come in one after another. What
  // changed says so in the page's motion: a stage or a launch that ends
  // lands its mark, a launch recorded rings once, the stage's name changes
  // over, the launch's number rolls.
  function kids(el) {
    return [].slice.call(el.childNodes).filter(function (n) {
      return !(n.nodeType === 1 && (n.classList.contains('m-ghost') || n.classList.contains('m-ring')));
    });
  }
  function land(el) {
    if (!M || !document.documentElement.animate) return;
    if (!M.on()) { M.anim(el, [{ opacity: 0 }, { opacity: 1 }], { duration: M.T.quick, easing: M.E.out }); return; }
    M.anim(el, [{ opacity: 0, transform: 'scale(.45)' }, { opacity: 1, transform: 'none' }], { duration: 300, easing: M.E.out });
  }
  function enter(n) {
    if (n.nodeType !== 1 || !M || !document.documentElement.animate) return;
    var items = n.matches('.ladder') ? [].slice.call(n.children) : [n];
    items.forEach(function (li, i) {
      M.anim(li, M.on() ? [{ opacity: 0, transform: 'translateY(4px)' }, { opacity: 1, transform: 'none' }] : [{ opacity: 0 }, { opacity: 1 }],
        { duration: M.on() ? M.T.state : M.T.quick, delay: M.on() ? i * M.T.step : 0, easing: M.E.out, fill: 'backwards' });
    });
  }
  function changed(el, was) {
    var now = el.className, mark = el.querySelector(':scope > .ld-i > *, :scope > .run-i > *');
    if (mark && now !== 'wait') land(mark);
    if (el.parentNode && el.parentNode.classList && el.parentNode.classList.contains('lx-cells')) {
      var glyph = el.querySelector(':scope > svg, :scope > b');
      if (glyph) land(glyph);
      if (/\bdone\b/.test(now) && !/\bdone\b/.test(was) && M && M.on()) M.ping(el);
    }
  }
  // A fill that moved a little moved within a step: it glides at an even
  // pace to the next answer. One that jumped (a step ended) settles on the
  // page's spring.
  function amount(style) { var m = /\(([-0-9.]+)/.exec(style || ''); return m ? +m[1] : 0; }
  function steady(el, style) {
    var d = Math.abs(amount(style) - amount(el.getAttribute('style')));
    el.classList.toggle('steady', d < (/cq/.test(style) ? 6 : 0.06));
  }
  function morph(a, b) {
    if (a.nodeType !== b.nodeType || a.nodeName !== b.nodeName
        || (a.nodeType === 1 && a.getAttribute('data-k') !== b.getAttribute('data-k'))) {
      var n = b.cloneNode(true); a.parentNode.replaceChild(n, a); enter(n); return;
    }
    if (a.nodeType === 3) { if (a.nodeValue !== b.nodeValue) a.nodeValue = b.nodeValue; return; }
    if (a.nodeType !== 1) return;
    if (b.hasAttribute('data-say')) { if (a.textContent !== b.textContent && M) M.say(a, b.textContent); return; }
    if (b.hasAttribute('data-count')) {
      var to = b.textContent;
      if ((a.dataset.n != null ? a.dataset.n : a.textContent.trim()) !== to && M) M.count(a, to);
      return;
    }
    // The class the server gave, beside the one this script keeps on a fill.
    var was = (a.getAttribute('class') || '').replace(/\s*\bsteady\b/g, '').trim(), keep = a.classList.contains('steady');
    [].slice.call(b.attributes).forEach(function (at) {
      if (at.name === 'class') return;
      if (at.name === 'style' && a.getAttribute('style') !== at.value) { steady(a, at.value); keep = a.classList.contains('steady'); }
      if (a.getAttribute(at.name) !== at.value) a.setAttribute(at.name, at.value);
    });
    [].slice.call(a.attributes).forEach(function (at) { if (at.name !== 'class' && !b.hasAttribute(at.name)) a.removeAttribute(at.name); });
    var cls = b.getAttribute('class') || '';
    if (cls !== was) { if (cls) a.setAttribute('class', cls); else a.removeAttribute('class'); }
    if (keep) a.classList.add('steady');
    var ac = kids(a), bc = [].slice.call(b.childNodes);
    bc.forEach(function (n, i) { if (ac[i]) morph(ac[i], n); else { var c = n.cloneNode(true); a.appendChild(c); enter(c); } });
    ac.slice(bc.length).forEach(function (n) { n.remove(); });
    if (cls !== was) changed(a, was);
  }
  function ask() {
    fetch(url, { cache: 'no-store', credentials: 'same-origin' }).then(function (reply) {
      if (!reply.ok) throw new Error('refused');
      return reply.text();
    }).then(function (text) {
      var now = new DOMParser().parseFromString(text, 'text/html').getElementById('run-now');
      // It ended, one way or another: the page that says how is this one, drawn anew.
      if (!now || now.getAttribute('data-state') !== 'running') { location.replace(location.pathname); return; }
      if (text !== last) {
        var ac = kids(live), bc = [].slice.call(document.importNode(now, true).childNodes);
        bc.forEach(function (n, i) { if (ac[i]) morph(ac[i], n); else { var c = n.cloneNode(true); live.appendChild(c); enter(c); } });
        ac.slice(bc.length).forEach(function (n) { n.remove(); });
        last = text;
      }
      var words = now.getAttribute('data-said') || '';
      if (said && said.textContent !== words) said.textContent = words;
      later();
    }).catch(later);
  }
  later();
})();
