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
      // The head's button opens with the state's word for the press, and
      // takes the choice's once another scenario is chosen.
      if (chose || !go.hasAttribute('data-dash')) go.textContent = offer.label;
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
    // Fewer and More, drawn hidden for a page without script: each steps the
    // number by one within the field's bounds, and is off at its bound.
    var steps = E.all('.step-b');
    function bounds() {
      var n = parseInt(count.value, 10);
      steps.forEach(function (b) {
        var by = +b.getAttribute('data-step');
        b.disabled = count.disabled || (/^[0-9]+$/.test(count.value) && (by < 0 ? n <= +count.min : n >= +count.max));
      });
    }
    if (count) {
      steps.forEach(function (b) {
        b.hidden = false;
        b.addEventListener('click', function () {
          var n = parseInt(count.value, 10), by = +b.getAttribute('data-step');
          n = isNaN(n) ? +count.min : Math.min(+count.max, Math.max(+count.min, n + by));
          count.value = String(n); typed = true; show(false); bounds();
        });
      });
      count.addEventListener('input', bounds);
      E.all('input[name="what"]').forEach(function (el) { el.addEventListener('change', bounds); });
      bounds();
    }
    // One press is one press: a second click while the first is on its way
    // would be answered "a check is already running" in place of the run.
    var sent = false;
    form.addEventListener('submit', function (ev) { if (sent) ev.preventDefault(); sent = true; });
    window.addEventListener('pageshow', function () { sent = false; });
    // A browser may bring the page back with another choice than it was drawn with.
    show(false);
  }

  var run = E.$('run'), url = run && run.getAttribute('data-poll'), live = E.$('run-live'), said = E.$('run-said');
  // The part of the page that changes height with the run: the run's card
  // where it has one, else the part that checks the app.
  var M = E.motion, box = (run && run.closest('section')) || E.$('check'), root = document.documentElement;
  // The line under the page's headline, which names the launch under way.
  var sub = document.querySelector('.dash-sub > span');
  var going = !!run && run.getAttribute('data-state') === 'running';
  // Motion here is all or nothing (#1391): where the reader asked for less of
  // it, or the browser plays none, the run changes at once.
  function moving() { return !!M && M.on(); }

  // A press on the button or on Stop is answered with this page drawn anew.
  // What the press leaves for that page, in this tab alone: how tall the part
  // of the page that checks the app was, whether a run was on show, and
  // whether it had ended. The page that answers takes it once (`settle`).
  var KEY = 'echolot-press';
  function remember(ended) {
    try {
      sessionStorage.setItem(KEY, JSON.stringify({ h: box ? box.getBoundingClientRect().height : 0, run: going, ended: !!ended }));
    } catch (err) { /* no storage: the page comes in as a page that is opened does */ }
  }
  if (box) box.addEventListener('submit', function (ev) {
    if (!ev.defaultPrevented && ev.target && (ev.target.id === 'check-form' || (run && run.contains(ev.target)))) remember(false);
  });
  var press = null;
  try { press = JSON.parse(sessionStorage.getItem(KEY) || 'null'); sessionStorage.removeItem(KEY); } catch (err) { press = null; }

  function rise(el, delay, dy) {
    M.anim(el, [{ opacity: 0, transform: 'translateY(' + (dy == null ? 8 : dy) + 'px)' }, { opacity: 1, transform: 'none' }],
      { duration: M.T.arrive, delay: delay, easing: M.E.out, fill: 'backwards' });
  }
  // The stages draw one after another from `at`: the line to a stage grows
  // first, where the stages stand in a row and it is filled, then the stage's
  // mark lands at its end.
  var STRIDE = 110;
  function draw(ladder, at) {
    [].slice.call(ladder.children).forEach(function (li, k) {
      var t = at + k * STRIDE, mark = li.querySelector(':scope > .ld-i > *');
      var line = getComputedStyle(li, '::after');
      if (k && li.className !== 'wait' && line.content !== 'none' && line.display !== 'none') {
        try {
          M.anim(li, [{ transform: 'scaleX(0)' }, { transform: 'scaleX(1)' }],
            { pseudoElement: '::after', duration: M.T.move, delay: t - STRIDE, easing: M.E.out, fill: 'backwards' });
        } catch (err) { /* a browser that moves no pseudo-element: the line is there at once */ }
      }
      if (mark) M.anim(mark, [{ opacity: 0, transform: 'scale(.45)' }, { opacity: 1, transform: 'none' }],
        { duration: 300, delay: t, easing: M.E.out, fill: 'backwards' });
    });
  }
  // The page that answers a press is this one carried on, and does not come
  // back tile by tile as a page that is opened does: the part that checks the
  // app changes height from where the press left it, the tiles under it
  // glide to their places, and what came with the answer comes in. A run that
  // starts comes in piece by piece in reading order and then draws its
  // stages; a run that ended brings how it ended, where Stop was.
  function settle() {
    if (!press || !box || !moving()) return;
    root.classList.remove('arrive');
    var below = [];
    for (var n = box.nextElementSibling; n; n = n.nextElementSibling) below.push(n);
    if (+press.h > 0 && Math.abs(box.getBoundingClientRect().height - press.h) > .5) {
      box.style.height = press.h + 'px';
      M.glide(box, function () { box.style.height = ''; }, { watch: below });
    }
    var pieces = [], at = 60;
    if (going && !press.run) {
      pieces = E.all('#run > form, #run-live .lx > :not(.lx-cells):not(.ladder), #run-live .lx-cells > li, #run-live .ladder, #run-rows > li, #run-note');
      pieces.sort(function (a, b) { return a.compareDocumentPosition(b) & 4 ? -1 : 1; });
    } else if (!going && press.ended && run) {
      pieces = E.all('#run > :not(.lx):not(.run):not(.vh), #check-form');
    }
    pieces.forEach(function (el, i) {
      rise(el, at + i * M.T.step);
      if (el.matches('.ladder')) draw(el, at + i * M.T.step + 160);
    });
  }
  settle();

  // While the phone works, the mark in the top bar pings slowly and what is
  // under way breathes, as long as someone can see them (`motion.loop`).
  if (going && M) {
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
  // over, the launch's number rolls. Where the stages stand in a row, the
  // line to the next stage grows first and its mark lands at its end.
  function kids(el) {
    return [].slice.call(el.childNodes).filter(function (n) {
      return !(n.nodeType === 1 && (n.classList.contains('m-ghost') || n.classList.contains('m-ring')));
    });
  }
  function land(el, delay) {
    if (!moving()) return;
    M.anim(el, [{ opacity: 0, transform: 'scale(.45)' }, { opacity: 1, transform: 'none' }],
      { duration: 300, delay: delay || 0, easing: M.E.out, fill: 'backwards' });
  }
  function enter(n) {
    if (n.nodeType !== 1 || !moving()) return;
    var items = n.matches('.ladder') ? [].slice.call(n.children) : [n];
    items.forEach(function (li, i) {
      M.anim(li, [{ opacity: 0, transform: 'translateY(4px)' }, { opacity: 1, transform: 'none' }],
        { duration: M.T.state, delay: i * M.T.step, easing: M.E.out, fill: 'backwards' });
    });
  }
  function changed(el, was) {
    var now = el.className, mark = el.querySelector(':scope > .ld-i > *, :scope > .run-i > *');
    var onto = /\bnow\b/.test(now) && el.parentNode && el.parentNode.classList.contains('ladder') && el.previousElementSibling;
    if (mark && now !== 'wait') land(mark, onto ? M.T.move * .55 : 0);
    if (el.parentNode && el.parentNode.classList && el.parentNode.classList.contains('lx-cells')) {
      var glyph = el.querySelector(':scope > svg, :scope > b');
      if (glyph) land(glyph);
      if (/\bdone\b/.test(now) && !/\bdone\b/.test(was) && moving()) M.ping(el);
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
    // The class the server gave, beside the one this script keeps on a fill;
    // and a fold stays as the reader left it.
    var was = (a.getAttribute('class') || '').replace(/\s*\bsteady\b/g, '').trim(), keep = a.classList.contains('steady');
    var mine = function (name) { return name === 'class' || (name === 'open' && a.nodeName === 'DETAILS'); };
    [].slice.call(b.attributes).forEach(function (at) {
      if (mine(at.name)) return;
      if (at.name === 'style' && a.getAttribute('style') !== at.value) { steady(a, at.value); keep = a.classList.contains('steady'); }
      if (a.getAttribute(at.name) !== at.value) a.setAttribute(at.name, at.value);
    });
    [].slice.call(a.attributes).forEach(function (at) { if (!mine(at.name) && !b.hasAttribute(at.name)) a.removeAttribute(at.name); });
    var cls = b.getAttribute('class') || '';
    if (cls !== was) { if (cls) a.setAttribute('class', cls); else a.removeAttribute('class'); }
    if (keep) a.classList.add('steady');
    var ac = kids(a), bc = [].slice.call(b.childNodes);
    bc.forEach(function (n, i) { if (ac[i]) morph(ac[i], n); else { var c = n.cloneNode(true); a.appendChild(c); enter(c); } });
    ac.slice(bc.length).forEach(function (n) { n.remove(); });
    if (cls !== was) changed(a, was);
  }
  function put(now) {
    var ac = kids(live), bc = [].slice.call(document.importNode(now, true).childNodes);
    bc.forEach(function (n, i) { if (ac[i]) morph(ac[i], n); else { var c = n.cloneNode(true); live.appendChild(c); enter(c); } });
    ac.slice(bc.length).forEach(function (n) { n.remove(); });
  }
  // The pieces of the run, by what they are: an answer that brings another
  // set of them (the round's stages and cells leave once its recordings are
  // gathered, the list gains a row) changes the height of the part of the
  // page. What leaves fades out where it stands first; then the rest glides
  // to its place, the tiles under it with it (`motion.glide`).
  function key(n) {
    return n.tagName + '.' + (n.getAttribute('class') || '').replace(/\b(steady|now|done|wait|failed|stopped|cut)\b/g, '')
      .replace(/\s+/g, ' ').trim() + '#' + (n.getAttribute('data-k') || '');
  }
  function shape(el) { return [].map.call(el.querySelectorAll('.lx > *, .run > li'), key).join('|'); }
  function glide(now, gone) {
    var next = {};
    [].forEach.call(now.querySelectorAll('.lx > *'), function (n) { next[key(n)] = true; });
    var leaving = E.all('#run-live .lx > *').filter(function (n) { return !next[key(n)]; });
    if (gone) leaving.push(gone);
    var watch = E.all('#run-live .lx > *, #run-live .run > li, #run-note, #check > :not(#run)').filter(function (n) {
      return leaving.indexOf(n) < 0;
    });
    for (var n = box.nextElementSibling; n; n = n.nextElementSibling) watch.push(n);
    var move = function () {
      M.glide(box, function () {
        if (gone) gone.hidden = true;
        put(now);
        leaving.forEach(function (el) { if (el.isConnected && el.getAnimations) el.getAnimations().forEach(function (a) { a.cancel(); }); });
      }, { watch: watch });
    };
    if (!leaving.length) { move(); return; }
    leaving.forEach(function (el) {
      M.anim(el, [{ opacity: 1, transform: 'none' }, { opacity: 0, transform: 'translateY(-4px)' }],
        { duration: M.T.exit, easing: M.E.exit, fill: 'forwards' });
    });
    setTimeout(move, M.T.exit);
  }
  // It ended, one way or another: the page that says how is this one, drawn
  // anew. First the run as it ended is put in place as every answer is, the
  // part of the page gliding to its new height while what left fades where
  // it stood, Stop with it: the page drawn anew has no Stop, and carries on
  // from where this one left off (`settle`) instead of sliding under it.
  function leave(now) {
    var go = function () { remember(true); location.replace(location.pathname); };
    if (!now || !box || !moving() || !M.near(box, 0)) { go(); return; }
    glide(now, run.querySelector(':scope > form'));
    // The page is drawn anew once the glide has ended: every animation that
    // ends, ended (the loops of a waiting page never do).
    setTimeout(function () {
      var playing = document.getAnimations ? document.getAnimations().filter(function (a) {
        return a.effect && a.effect.getComputedTiming().endTime !== Infinity && a.playState !== 'finished';
      }) : [];
      Promise.all(playing.map(function (a) { return a.finished.then(null, function () { /* cancelled */ }); })).then(go, go);
    }, M.T.exit + 20);
  }
  function ask() {
    fetch(url, { cache: 'no-store', credentials: 'same-origin' }).then(function (reply) {
      if (!reply.ok) throw new Error('refused');
      return reply.text();
    }).then(function (text) {
      var now = new DOMParser().parseFromString(text, 'text/html').getElementById('run-now');
      if (!now || now.getAttribute('data-state') !== 'running') { leave(now); return; }
      if (text !== last) {
        if (box && moving() && shape(live) !== shape(now)) glide(now); else put(now);
        last = text;
      }
      var words = now.getAttribute('data-said') || '';
      if (said && said.textContent !== words) said.textContent = words;
      var line = now.getAttribute('data-sub');
      if (sub && line && sub.textContent !== line) { if (moving()) M.say(sub, line); else sub.textContent = line; }
      later();
    }).catch(later);
  }
  later();
})();

// Beside Launches the two columns end level where they nearly do (#1520):
// with their cards at their own heights, where the columns' ends are at
// most NEAR apart, the grid gets `level` and the last card of each grows to
// the taller column's end (start.css). Further apart, a card stretched to
// the other column would be mostly empty: each keeps its own height. The
// columns are measured again whenever a card in them changes its size, as
// the run's list or the agent's flags change it, and not where they stand
// one under the other.
(function () {
  var NEAR = 64;
  Array.prototype.forEach.call(document.querySelectorAll('.dash-cols:not(.one)'), function (grid) {
    if (!grid.querySelector('[data-card="launches"]')) return;
    var cols = Array.prototype.filter.call(grid.children, function (el) { return el.classList.contains('dash-col'); });
    if (cols.length !== 2) return;
    function measure() {
      grid.classList.remove('level');
      var a = cols[0].getBoundingClientRect(), b = cols[1].getBoundingClientRect();
      // Side by side: two boxes at one top. Not where they stand one under
      // the other, or are opened into the grid and have no box of their own.
      var side = a.height > 0 && b.height > 0 && Math.abs(a.top - b.top) < 1;
      grid.classList.toggle('level', side && Math.round(Math.abs(a.height - b.height)) <= NEAR);
    }
    measure();
    if (!window.ResizeObserver) return;
    // Its own toggle resizes the cards too; the next frame measures once.
    var due = false;
    var seen = new ResizeObserver(function () {
      if (due) return;
      due = true;
      requestAnimationFrame(function () { due = false; measure(); });
    });
    seen.observe(grid);
    cols.forEach(function (col) { Array.prototype.forEach.call(col.children, function (el) { seen.observe(el); }); });
  });
})();
