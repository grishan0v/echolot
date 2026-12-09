// The start page: a button that copies the command beside it. Where the
// clipboard is refused, the command is selected instead, ready for a copy by hand.
(function () {
  var E = window.echolot;
  function select(el) {
    var range = document.createRange(); range.selectNodeContents(el);
    var sel = window.getSelection(); sel.removeAllRanges(); sel.addRange(range);
  }
  E.wire(function () { E.all('[data-copy]').forEach(function (btn) {
    if (!E.once(btn, 'copy')) return;
    var word = btn.textContent, back = null;
    var src = function () { return E.$(btn.getAttribute('data-copy')); };
    var said = E.$('next-said');
    function say(text, shown) {
      said = E.$('next-said');
      btn.textContent = shown; if (said) said.textContent = text;
      clearTimeout(back); back = setTimeout(function () { btn.textContent = word; }, 2000);
    }
    function byHand() {
      select(src());
      var done = false;
      try { done = document.execCommand('copy'); } catch (err) { done = false; }
      if (done) say(W('kit.copied'), W('kit.copied')); else say(W('kit.selected_copy'), W('kit.selected'));
    }
    btn.addEventListener('click', function () {
      if (!src()) return;
      var text = src().textContent;
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).then(function () { say(W('kit.copied'), W('kit.copied')); }, byHand);
      } else byHand();
    });
  }); });
})();

// The button that checks the app. It is a form and works without any of
// this; with script on, the button and the line beside it follow the choice
// of a scenario and the number of launches, and the list of a run is redrawn
// in place instead of the whole page being loaded again.
(function () {
  var E = window.echolot;
  // A sentence of the page's, with a name written in backticks as code.
  function say(el, text) {
    el.textContent = '';
    String(text).split('`').forEach(function (part, i) {
      var node = i % 2 ? document.createElement('code') : document.createTextNode('');
      node.textContent = part; el.appendChild(node);
    });
  }
  // The form's pieces as the page stands now: the start page may have drawn
  // them anew in place.
  function parts() {
    return { form: E.$('check-form'), go: E.$('check-go'), hint: E.$('check-hint'), count: E.$('launches'),
             field: E.$('launches-f'), anew: E.$('check-anew') };
  }
  var typed = false, sent = false;
  function picked(form) {
    var offers = {};
    try { offers = JSON.parse(form.getAttribute('data-offers') || '{}'); } catch (err) { offers = {}; }
    var one = E.all('input[name="what"]').filter(function (el) { return el.type !== 'radio' || el.checked; })[0];
    return one ? offers[one.value] : null;
  }
  // The number in the field, when it is one the server takes; '' else.
  function number(count) {
    if (!count || count.disabled || !count.validity.valid || !/^[0-9]+$/.test(count.value)) return '';
    return String(parseInt(count.value, 10));
  }
  // `chose`: another scenario was chosen. The field takes its number,
  // unless one was typed: that one is the person's.
  function show(chose) {
    var x = parts(), count = x.count, go = x.go;
    if (!x.form || !go || !x.hint) return;
    var offer = picked(x.form); if (!offer) return;
    if (count) {
      if (chose && !typed && offer.n) count.value = String(offer.n);
      // A choice whose launches a macrobenchmark decides takes no number:
      // none is shown, and none is sent.
      if (x.field) x.field.hidden = !offer.asks;
      count.disabled = !offer.asks;
    }
    var n = number(count), wrong = !!count && !count.disabled && !n;
    if (count) {
      if (wrong) count.setAttribute('aria-invalid', 'true'); else count.removeAttribute('aria-invalid');
    }
    // The head's button opens with the state's word for the press, and
    // takes the choice's once another scenario is chosen.
    if (chose || !go.hasAttribute('data-dash')) go.textContent = offer.label;
    go.disabled = !!offer.why;
    // A why the note above already names (`noted`) is not said again.
    say(x.hint, offer.why ? (offer.noted ? '' : offer.why)
      : wrong ? W('start.count.wrong', { min: count.min, max: count.max })
      : (offer.hints && offer.hints[n]) || offer.hint);
    // What a press runs says the number a press would send.
    if (n && offer.hints && offer.hints[n]) {
      E.all('pre[data-n]').forEach(function (pre) { pre.textContent = pre.textContent.replace(/ -n [0-9]+/, ' -n ' + n); });
    }
    if (x.anew) x.anew.hidden = !offer.anew;
  }
  // Fewer and More, drawn hidden for a page without script: each steps the
  // number by one within the field's bounds, and is off at its bound.
  function bounds() {
    var count = E.$('launches');
    if (!count) return;
    var n = parseInt(count.value, 10);
    E.all('.step-b').forEach(function (b) {
      var by = +b.getAttribute('data-step');
      b.disabled = count.disabled || (/^[0-9]+$/.test(count.value) && (by < 0 ? n <= +count.min : n >= +count.max));
    });
  }
  E.wire(function () {
    var x = parts();
    if (!x.form || !x.go || !x.hint) return;
    E.all('input[name="what"]').forEach(function (el) {
      if (E.once(el, 'check')) el.addEventListener('change', function () { show(true); bounds(); });
    });
    if (x.count && E.once(x.count, 'check')) {
      typed = false;
      x.count.addEventListener('input', function () { typed = true; show(false); bounds(); });
    }
    if (x.count) {
      E.all('.step-b').forEach(function (b) {
        b.hidden = false;
        if (!E.once(b, 'check')) return;
        b.addEventListener('click', function () {
          var count = E.$('launches');
          if (!count) return;
          var n = parseInt(count.value, 10), by = +b.getAttribute('data-step');
          n = isNaN(n) ? +count.min : Math.min(+count.max, Math.max(+count.min, n + by));
          count.value = String(n); typed = true; show(false); bounds();
        });
      });
    }
    // One press is one press: a second click while the first is on its way
    // would be answered "a check is already running" in place of the run.
    if (E.once(x.form, 'check')) {
      sent = false;
      x.form.addEventListener('submit', function (ev) { if (sent) ev.preventDefault(); sent = true; });
    }
    // A browser may bring the page back with another choice than it was drawn with.
    show(false);
    bounds();
  });
  window.addEventListener('pageshow', function () { sent = false; });

  // The run's pieces, read again whenever the page is drawn anew in place
  // (`read`): `url` is where the page asks how things stand, `box` the part
  // of the page that changes height with the run (the run's card where it
  // has one, else the part that checks the app), `sub` the line under the
  // page's headline, which names the launch under way.
  var M = E.motion, root = document.documentElement;
  var run, url, live, said, box, sub, going;
  function read() {
    var dash = document.querySelector('.dash');
    run = E.$('run'); live = E.$('run-live'); said = E.$('run-said');
    url = (dash && dash.getAttribute('data-poll')) || (run && run.getAttribute('data-poll'));
    box = (run && run.closest('section')) || E.$('check');
    sub = document.querySelector('.dash-sub > span');
    going = !!run && run.getAttribute('data-state') === 'running';
  }
  read();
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
  document.addEventListener('submit', function (ev) {
    if (!box || !ev.target || !box.contains(ev.target) || ev.defaultPrevented) return;
    if (ev.target.id === 'check-form' || (run && run.contains(ev.target))) remember(false);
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
  // under way breathes, as long as someone can see them (`motion.loop`):
  // until the run ends, on this page as it is drawn anew in place.
  var loops = [];
  function loop() {
    loops.forEach(function (l) { l.stop(); });
    loops = [];
    if (!going || !M) return;
    var mark = document.querySelector('.top .mark');
    if (mark) loops.push(M.loop(mark, 'ping'));
    loops.push(M.loop(run, 'beating'));
  }
  loop();
  if (!url || !window.fetch || !window.DOMParser) return;
  // How often the page asks: every second while a run goes, else every
  // IDLE ms, whether anything that moves the page from one state to another
  // happened without it: a run started or ended, an agent, a hunt
  // (`ui._watched`).
  var IDLE = 2000, last = null, timer = null;
  function later(ms) { clearTimeout(timer); timer = setTimeout(going && live ? ask : look, ms || (going && live ? 1000 : IDLE)); }
  function look() {
    fetch(url, { cache: 'no-store', credentials: 'same-origin' }).then(function (reply) {
      if (!reply.ok) throw new Error('refused');
      return reply.text();
    }).then(function (text) {
      var now = new DOMParser().parseFromString(text, 'text/html').getElementById('run-now');
      var dash = document.querySelector('.dash'), mark = now && now.getAttribute('data-mark');
      if (mark && dash && mark !== dash.getAttribute('data-mark')) { redraw(false); return; }
      later();
    }).catch(function () { later(); });
  }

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
    var go = function () { redraw(true); };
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
    }).catch(function () { later(); });
  }

  // ---------- the page drawn anew in place ----------
  // Something moved the page to another state (a run started or ended, an
  // agent ended, a hunt closed): the page as the server draws it now is put
  // in place of this one, and the page is not loaded again. A card that
  // stays is the same element, brought up to date without a motion; a card
  // that comes is new, and comes in (`M.T.state`) where motion is on; one
  // that goes, goes. What the reader did on a card that stays stays: an open
  // fold, a number typed. The wirings of the page's scripts run again
  // (`E.rewire`). Where the page that answers needs other scripts than this
  // one has, or does not answer, the page is loaded again as it was before.
  // A run that ended says how (`echolot.chime`) once the page is in place.
  function redraw(ended) {
    clearTimeout(timer);
    var back = function () { if (ended) { remember(true); E.ended(); } location.replace(location.pathname); };
    fetch(location.pathname + location.search, { cache: 'no-store', credentials: 'same-origin' }).then(function (reply) {
      if (!reply.ok) throw new Error('refused');
      return reply.text();
    }).then(function (text) {
      if (!fit(new DOMParser().parseFromString(text, 'text/html'))) { back(); return; }
      last = null;
      E.rewire();
      if (ended && E.chime) E.chime.say(document.querySelector('.dash[data-chime]'));
    }).catch(back);
  }
  // A child is found among the old ones by what it is: a card by the part it
  // holds, anything with an id by its id, a piece of the run by its name,
  // the rest by its place among the unnamed.
  function named(n) { return n.nodeType === 1 ? (n.getAttribute('data-holds') || n.id || n.getAttribute('data-k') || '') : ''; }
  function alike(a, b) { return a.nodeType === b.nodeType && a.nodeName === b.nodeName && named(a) === named(b); }
  var spare = {}, fresh = [];
  // `a` brought up to `b`, a node of this document that is no part of it yet.
  function same(a, b) {
    if (a.nodeType === 3 || a.nodeType === 8) { if (a.nodeValue !== b.nodeValue) a.nodeValue = b.nodeValue; return; }
    if (a.nodeType !== 1) return;
    // a fold stays as the reader left it
    var mine = function (name) { return name === 'open' && a.nodeName === 'DETAILS'; };
    [].slice.call(b.attributes).forEach(function (at) { if (!mine(at.name) && a.getAttribute(at.name) !== at.value) a.setAttribute(at.name, at.value); });
    [].slice.call(a.attributes).forEach(function (at) { if (!mine(at.name) && !b.hasAttribute(at.name)) a.removeAttribute(at.name); });
    var ac = kids(a), bc = [].slice.call(b.childNodes), keyed = {}, out = [];
    ac.forEach(function (n) { if (named(n)) keyed[named(n)] = n; });
    var loose = ac.filter(function (n) { return !named(n); });
    bc.forEach(function (n) {
      var k = named(n), old = k ? keyed[k] || spare[k] : loose.shift();
      if (k) { delete keyed[k]; delete spare[k]; }
      if (old && alike(old, n)) { same(old, n); out.push(old); } else { out.push(n); adopt(n); }
    });
    ac.forEach(function (n) { if (out.indexOf(n) < 0 && n.parentNode === a) n.remove(); });
    for (var i = out.length - 1, ref = null; i >= 0; ref = out[i], i--) {
      if (out[i].parentNode !== a || out[i].nextSibling !== ref) a.insertBefore(out[i], ref);
    }
  }
  // A part that came new may hold a card that stood elsewhere on the page:
  // that card, brought up to date, takes its place in it.
  function adopt(n) {
    if (n.nodeType !== 1) return;
    fresh.push(n);
    E.all('[data-holds]', n).forEach(function (c) {
      var k = c.getAttribute('data-holds'), old = spare[k];
      if (!old || old.nodeName !== c.nodeName) return;
      delete spare[k];
      same(old, c);
      c.parentNode.replaceChild(old, c);
    });
  }
  function fit(doc) {
    var mine = document.querySelector('body > script'), theirs = doc.querySelector('body > script');
    var page = document.querySelector('body > .page'), next = doc.querySelector('body > .page');
    if (!mine || !theirs || mine.textContent !== theirs.textContent || !page || !next || !document.querySelector('.dash')
        || !next.querySelector('.dash')) return false;
    var style = document.querySelector('head > style'), styled = doc.querySelector('head > style');
    if (style && styled && style.textContent !== styled.textContent) style.textContent = styled.textContent;
    document.title = doc.title;
    // A card may change columns: it is the same card in its new place.
    spare = {}; fresh = [];
    E.all('.dash [data-holds]').forEach(function (c) { spare[c.getAttribute('data-holds')] = c; });
    var had = E.all('.dash-card, .dash-kpis');
    same(page, document.importNode(next, true));
    // The drawers stand after the page (`kit.document`), in the server's
    // order: each by its id.
    var drawers = {};
    E.all('body > .drawer').forEach(function (d) { drawers[d.id] = d; });
    E.all('body > .drawer', doc).forEach(function (d) {
      var old = drawers[d.id], n = document.importNode(d, true);
      delete drawers[d.id];
      if (old) same(old, n);
      document.body.insertBefore(old || n, mine);
    });
    Object.keys(drawers).forEach(function (id) {
      var d = drawers[id];
      if (d.classList.contains('on')) document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
      d.remove();
    });
    // What came new comes in: the cards, and the figures over them.
    if (moving()) {
      fresh.forEach(function (n) {
        (n.matches('.dash-card, .dash-kpis') ? [n] : E.all('.dash-card, .dash-kpis', n)).forEach(function (card) {
          if (had.indexOf(card) >= 0) return;
          M.anim(card, [{ opacity: 0, transform: 'translateY(8px)' }, { opacity: 1, transform: 'none' }],
            { duration: M.T.state, easing: M.E.out, fill: 'backwards' });
        });
      });
    }
    return true;
  }

  // The run's part of the page, wired again once the page is drawn anew in place.
  var first = true;
  E.wire(function () {
    if (first) { first = false; later(); return; }
    read();
    loop();
    later();
  });
})();

// A cause's fix on the Causes card is one line (#1626). The page comes with
// the whole fix, cut by the sheet where its row ends. Here a fix longer than
// its row is cut after the last whole word that fits, and the comma or space
// before the ellipsis goes with the rest: "…from a snapshot…", not
// "…from a snapshot, …". The fix's own markup, a name in code, is kept as far
// as it goes. Cut again from the whole fix when the row changes its width,
// and once the page's face has loaded.
(function () {
  var E = window.echolot;
  var TAIL = /[\s,;:.\u2013\u2014-]+$/;
  var wholes = window.WeakMap ? new WeakMap() : null;
  // The fix as the page brought it, put back in place of what was cut.
  function restore(el, whole) {
    while (el.firstChild) el.removeChild(el.firstChild);
    Array.prototype.forEach.call(whole.childNodes, function (n) { el.appendChild(n.cloneNode(true)); });
  }
  function upTo(el, whole, k) {
    restore(el, whole);
    var walk = document.createTreeWalker(el, NodeFilter.SHOW_TEXT), seen = 0;
    while (walk.nextNode()) {
      var n = walk.currentNode, re = /\S+/g, m;
      while ((m = re.exec(n.data))) {
        if (++seen < k) continue;
        var rest = document.createRange();
        rest.setStart(n, m.index + m[0].length); rest.setEndAfter(el.lastChild); rest.deleteContents();
        n.data = n.data.replace(TAIL, '');
        el.appendChild(document.createTextNode('\u2026'));
        return;
      }
    }
  }
  function fit(el) {
    if (!wholes) return;
    if (!wholes.has(el)) wholes.set(el, el.cloneNode(true));
    var whole = wholes.get(el);
    restore(el, whole);
    if (el.scrollWidth <= el.clientWidth) return;
    var words = (el.textContent.match(/\S+/g) || []).length, lo = 1, hi = words - 1;
    while (lo < hi) {
      var k = Math.ceil((lo + hi) / 2);
      upTo(el, whole, k);
      if (el.scrollWidth <= el.clientWidth) lo = k; else hi = k - 1;
    }
    upTo(el, whole, lo);
  }
  E.wire(function () {
    var fixes = E.all('.cz-fix');
    if (!fixes.length) return;
    function all() { fixes.forEach(fit); }
    all();
    if (document.fonts && document.fonts.ready) document.fonts.ready.then(all);
    if (!window.ResizeObserver) return;
    var due = false;
    var seen = new ResizeObserver(function () {
      if (due) return;
      due = true;
      requestAnimationFrame(function () { due = false; all(); });
    });
    fixes.forEach(function (el) { if (E.once(el, 'fit')) seen.observe(el.parentNode); });
  });
})();
