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
      if (done) say('Copied', 'Copied'); else say('Selected: copy it now', 'Selected');
    }
    btn.addEventListener('click', function () {
      if (!src) return;
      var text = src.textContent;
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).then(function () { say('Copied', 'Copied'); }, byHand);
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
      say(hint, offer.why || (wrong ? 'The number of launches has to be a whole number from ' + count.min + ' to '
        + count.max + '.' : (offer.hints && offer.hints[n]) || offer.hint));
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

  var run = E.$('run'), url = run && run.getAttribute('data-poll'), rows = E.$('run-rows'), said = E.$('run-said');
  var M = E.motion, bar = E.$('run-bar');
  // While the phone works, the mark in the top bar pings slowly and the step
  // in progress breathes, as long as someone can see them (`motion.loop`).
  if (run && run.getAttribute('data-state') === 'running' && M) {
    var mark = document.querySelector('.top .mark');
    if (mark) M.loop(mark, 'ping');
    M.loop(run, 'beating');
  }
  if (!url || !rows || !window.fetch || !window.DOMParser) return;
  var last = null;
  function later() { setTimeout(ask, 1000); }
  // A row is put in place only when it changed, so a step in progress keeps
  // breathing; a step that ends lands its mark, and the bar moves on. How
  // long a step has run moves on in place, every time the page asks.
  function words(li) {
    var t = li.querySelector('time');
    return t ? li.textContent.slice(0, li.textContent.length - t.textContent.length) : li.textContent;
  }
  function since(was, li) {
    var a = was.querySelector('time'), b = li.querySelector('time');
    if (!a || !b) return a === b;
    if (a.textContent !== b.textContent) { a.textContent = b.textContent; a.setAttribute('datetime', b.getAttribute('datetime')); }
    return true;
  }
  function redraw(list) {
    var old = [].slice.call(rows.children), fresh = [].slice.call(document.importNode(list, true).children), done = 0;
    fresh.forEach(function (li, i) {
      var was = old[i];
      if (li.className === 'done') done++;
      if (was && was.className === li.className && words(was) === words(li) && since(was, li)) return;
      if (was) rows.replaceChild(li, was); else rows.appendChild(li);
      var mark = li.querySelector('.run-i > *');
      if (was && was.className !== li.className && li.className !== 'wait' && mark && M && M.on()) {
        M.anim(mark, [{ opacity: 0, transform: 'scale(.45)' }, { opacity: 1, transform: 'none' }], { duration: 300, easing: M.E.out });
      }
    });
    old.slice(fresh.length).forEach(function (li) { li.remove(); });
    if (bar && fresh.length) bar.firstElementChild.style.transform = 'scaleX(' + (done / fresh.length).toFixed(4) + ')';
  }
  function ask() {
    fetch(url, { cache: 'no-store', credentials: 'same-origin' }).then(function (reply) {
      if (!reply.ok) throw new Error('refused');
      return reply.text();
    }).then(function (text) {
      var now = new DOMParser().parseFromString(text, 'text/html').getElementById('run-now');
      // It ended, one way or another: the page that says how is this one, drawn anew.
      if (!now || now.getAttribute('data-state') !== 'running') { location.replace(location.pathname); return; }
      var list = now.querySelector('ol');
      if (list && text !== last) {
        redraw(list);
        last = text;
      }
      var words = now.getAttribute('data-said') || '';
      if (said && said.textContent !== words) said.textContent = words;
      later();
    }).catch(later);
  }
  later();
})();
