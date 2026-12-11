// What every page shares: two helpers, one tooltip for every mark that
// carries exact figures, the switch between the themes, the page's motion
// (`echolot.motion`, below), and what a page says when a run the reader
// watched ends (`echolot.chime`, last). The other scripts of a page hang their
// own pieces on `window.echolot`.
(function () {
  var E = window.echolot = { onPick: [] };
  E.$ = function (id) { return document.getElementById(id); };
  E.all = function (sel, root) { return [].slice.call((root || document).querySelectorAll(sel)); };
  // What a script wires on the page's elements is a wiring (`E.wire`): run
  // once as the page loads, and again (`E.rewire`) after the start page drew
  // its main area anew in place (`start.js`), where some elements stayed and
  // some came new. A wiring binds an element once (`E.once`, by what it binds
  // it for) and sets what it sets each time it runs.
  var wires = [], bound = {};
  E.wire = function (fn) { wires.push(fn); fn(); };
  E.rewire = function () {
    wires.forEach(function (fn) { try { fn(); } catch (err) { /* one wiring that fails leaves the others */ } });
  };
  E.once = function (el, why) {
    var seen = bound[why] = bound[why] || (window.WeakSet ? new WeakSet() : null);
    if (!seen) { var k = '__w_' + why; if (el[k]) return false; el[k] = true; return true; }
    if (seen.has(el)) return false;
    seen.add(el);
    return true;
  };

  // The same text on hover and on focus. It lives inside the open dialog of
  // the mark it describes: a modal dialog is drawn above everything outside it.
  var tip = document.createElement('div'), shownFor = null;
  tip.id = 'tip'; tip.hidden = true; tip.setAttribute('role', 'status');
  document.body.appendChild(tip);
  function fill(el) {
    if (shownFor === el) return;
    shownFor = el; tip.textContent = '';
    var home = el.closest('dialog[open]') || document.body;
    if (tip.parentNode !== home) home.appendChild(tip);
    el.getAttribute('data-tip').split('\n').forEach(function (line, i) {
      var node = document.createElement(i ? 'div' : 'strong'); node.textContent = line; tip.appendChild(node);
    });
  }
  function place(x, y) {
    tip.hidden = false;
    var r = tip.getBoundingClientRect(), vw = document.documentElement.clientWidth, vh = window.innerHeight;
    var top = y + 18; if (top + r.height > vh - 8) top = y - r.height - 12;
    tip.style.left = Math.min(Math.max(8, x + 14), vw - r.width - 8) + 'px';
    tip.style.top = Math.max(8, top) + 'px';
  }
  function hide() { tip.hidden = true; shownFor = null; }
  function target(ev) { return ev.target && ev.target.closest ? ev.target.closest('[data-tip]') : null; }
  document.addEventListener('pointermove', function (ev) { var el = target(ev); if (!el) return hide(); fill(el); place(ev.clientX, ev.clientY); });
  document.addEventListener('pointerleave', hide);
  document.addEventListener('focusin', function (ev) {
    var el = target(ev); if (!el) return hide();
    fill(el); var r = el.getBoundingClientRect(); place(r.left + Math.min(r.width / 2, 240), r.bottom - 10);
  });
  document.addEventListener('focusout', hide);
  window.addEventListener('scroll', hide, { passive: true, capture: true });
  E.hideTip = hide;

  // An address that names a place inside a fold opens the fold, and every
  // fold around it, and brings the place into view. A browser opens such a
  // fold by itself only where it finds the place by text, not by its id.
  function reach() {
    var el = location.hash.length > 1 && document.getElementById(decodeURIComponent(location.hash.slice(1)));
    if (!el || !el.closest) return;
    var opened = false;
    for (var fold = el.matches('details') ? el : el.closest('details'); fold; fold = fold.parentElement && fold.parentElement.closest('details')) {
      if (!fold.open) { fold.open = true; opened = true; }
    }
    if (opened) el.scrollIntoView({ block: 'start' });
  }
  reach();
  window.addEventListener('hashchange', reach);
})();

// A drawer (`kit.drawer`): More opens it over the page as a modal. Everything
// else the body holds is inert while it is open, so Tab stays in the drawer;
// Escape, Close and a press beside the panel close it, and focus goes back to
// the More that opened it. An address that names a drawer opens it the same
// way, its More the place focus comes back to. With script off the drawer
// shows while the address names it, and Close is a link back to its More.
(function () {
  var open = null, opener = null;
  function page(off) {
    [].slice.call(document.body.children).forEach(function (el) {
      if (!el.classList.contains('drawer') && el.tagName !== 'SCRIPT') el.inert = off;
    });
  }
  function hide() {
    if (!open) return;
    var to = opener;
    open.classList.remove('on'); open.removeAttribute('aria-modal');
    if (location.hash === '#' + open.id) history.replaceState(null, '', location.pathname + location.search);
    open = opener = null;
    page(false);
    if (to && to.isConnected) to.focus();
  }
  function show(d, from) {
    hide();
    open = d; opener = from || document.getElementById(d.id + '-at');
    d.classList.add('on'); d.setAttribute('aria-modal', 'true');
    page(true);
    d.querySelector('.dr-x').focus();
  }
  document.addEventListener('click', function (ev) {
    var a = ev.target.closest && ev.target.closest('a.dr-o, .drawer [data-close]');
    var d = a && a.classList.contains('dr-o') && document.getElementById(a.getAttribute('aria-controls'));
    if (!a || !(d || open)) return;
    ev.preventDefault();
    if (d) show(d, a); else hide();
  });
  document.addEventListener('keydown', function (ev) {
    if (ev.key === 'Escape' && open) { ev.preventDefault(); hide(); }
  });
  function named() {
    var d = location.hash.length > 1 && document.getElementById(decodeURIComponent(location.hash.slice(1)));
    if (d && d.classList.contains('drawer') && d !== open) show(d);
  }
  named();
  window.addEventListener('hashchange', named);
})();

// The page's motion: the echo. `base.css` ("Motion") says what each moment is
// for; this plays the parts a style cannot. It uses Web Animations and View
// Transitions where the browser has them, moves only transform, opacity and
// clip-path, lays a change out once and lets it glide, and does nothing where
// the reader asked for less motion but short fades. No clock and no chance:
// the same page plays the same way every time.
(function () {
  'use strict';
  var E = window.echolot, root = document.documentElement;
  var rmq = window.matchMedia ? matchMedia('(prefers-reduced-motion: reduce)') : null;
  var M = E.motion = {};

  // the durations of `base.css`, in milliseconds, and its curves
  var T = M.T = { press: 100, quick: 160, state: 240, move: 400, draw: 500, arrive: 520, exit: 180, step: 40 };
  var SPRING = 'linear(0, .013 2%, .046 4%, .093 6%, .149 8%, .209 10%, .303 13%, .394 16%, .507 20%, .627 25%, ' +
    '.723 30%, .81 36%, .88 43%, .925 50%, .963 60%, .982 70%, .994 85%, 1 100%)';
  var C = M.E = { out: 'cubic-bezier(.16, 1, .3, 1)', move: 'cubic-bezier(.25, .8, .25, 1)', exit: 'cubic-bezier(.4, 0, 1, 1)',
    settle: 'cubic-bezier(.22, 1, .36, 1)' };
  try { if (window.CSS && CSS.supports('transition-timing-function', SPRING)) C.move = SPRING; } catch (err) { /* keep the curve */ }

  M.on = function () { return root.classList.contains('mo') && !(rmq && rmq.matches) && !!root.animate; };
  if (rmq && rmq.addEventListener) rmq.addEventListener('change', function () { root.classList.toggle('mo', !rmq.matches); });

  function anim(el, frames, o) { return el.animate(frames, o); }
  M.anim = anim;
  function quiet(p) { return p.then(null, function () { /* cancelled */ }); }
  function settled(list) { return Promise.allSettled ? Promise.allSettled(list) : Promise.all(list.map(quiet)); }
  // Where something is, or null where it is not there to see: a button that
  // keeps its place while it has nothing to do (`hidden`) is not there either.
  function rect(el) {
    if (!el || !el.isConnected || el.hidden) return null;
    var r = el.getBoundingClientRect();
    return r.width || r.height ? r : null;
  }
  // on screen, or within `margin` of it (a screen's height when not given)
  function near(el, margin) {
    var r = el.getBoundingClientRect(), m = margin == null ? innerHeight : margin;
    return r.bottom > -m && r.top < innerHeight + m && !!(r.width || r.height);
  }
  M.near = near;
  function seen(r) { return !!r && r.bottom > 0 && r.top < innerHeight && r.right > 0 && r.left < innerWidth; }
  function px(v) { return Math.round(v * 100) / 100 + 'px'; }
  function radius(el) { return getComputedStyle(el).borderTopLeftRadius || '0px'; }
  // How far a box's shadow reaches past its sides and below it (`--sh-side`, `--sh-foot` in `base.css`); a box that
  // casts none needs no room.
  function reach(el) {
    var cs = getComputedStyle(el);
    if (cs.boxShadow === 'none') return [0, 0];
    return [parseFloat(cs.getPropertyValue('--sh-side')) || 0, parseFloat(cs.getPropertyValue('--sh-foot')) || 0];
  }
  // A clip of a box `w` wide down to `e`, its foot rounded by `r` as the box's corners are, with `s` of room around its
  // sides and its top for the shadow it casts.
  function edge(w, e, r, s) {
    var n = function (v) { return Math.round(v * 100) / 100; };
    return 'path("M' + n(-s) + ' ' + n(-s) + 'H' + n(w + s) + 'V' + n(e - r) + 'H' + n(w) + 'A' + n(r) + ' ' + n(r) + ' 0 0 1 '
      + n(w - r) + ' ' + n(e) + 'H' + n(r) + 'A' + n(r) + ' ' + n(r) + ' 0 0 1 0 ' + n(e - r) + 'H' + n(-s) + 'Z")';
  }
  // The level a tile is tinted with, as classes of its group in a morph, which casts the tile's shadow (`base.css`).
  function level(el) {
    var m = /\blv-(red|yellow|green)\b/.exec(typeof el.className === 'string' ? el.className : '');
    return m ? ' m-lv m-' + m[1] : '';
  }
  // A box as its content alone, while something else draws its glass, its edge and its shadow: a morph's group, or
  // the stand-in of a box that closes. Gives back what puts them back.
  function bare(el) {
    var s = el.style, was = [s.background, s.borderColor, s.boxShadow];
    s.background = 'none'; s.borderColor = 'transparent'; s.boxShadow = 'none';
    return function () { s.background = was[0]; s.borderColor = was[1]; s.boxShadow = was[2]; };
  }
  // The height of one line of a rolling strip, from its style: a measured box
  // would carry the scale of a tile that is still arriving.
  function step(el) {
    var cs = getComputedStyle(el), lh = parseFloat(cs.lineHeight);
    if (isNaN(lh)) return el.offsetHeight;
    return lh + parseFloat(cs.paddingTop) + parseFloat(cs.paddingBottom);
  }

  // ---------- the arrival ----------
  // The style plays the ping and the tiles once `drawn` is on the root; this
  // rolls the launch time, holds the squares back for the first time they are
  // seen when the first screen does not hold them, and takes the classes away
  // when every animation of the arrival has ended.
  M.arrive = function () {
    if (!root.classList.contains('drawn')) { requestAnimationFrame(M.arrive); return; }
    var v = document.querySelector('.pg-num');
    if (v) M.odometer(v, { delay: 110, duration: 680 });
    var dots = document.querySelector('[data-arrive] .dots');
    if (dots) {
      var dr = dots.getBoundingClientRect();
      if (dr.top > innerHeight - dr.height * .6) {
        dots.classList.add('m-later');
        M.firstSight(dots, function () {
          dots.classList.remove('m-later');
          if (!M.on()) return;
          dots.classList.add('m-land');
          var last = dots.lastElementChild;
          if (last) last.addEventListener('animationend', function () { dots.classList.remove('m-land'); }, { once: true });
        });
      }
    }
    // A loop (a page that waits) never ends: the arrival does not wait for it.
    var anims = document.getAnimations ? document.getAnimations().filter(function (a) {
      var t = a.effect && a.effect.getComputedTiming ? a.effect.getComputedTiming() : null;
      return t && t.endTime !== Infinity;
    }) : [];
    var end = function () { root.classList.remove('arrive', 'drawn'); };
    settled(anims.map(function (a) { return a.finished; })).then(end, end);
  };

  // ---------- figures ----------
  // A figure rolls up to its value: each digit a strip of glyphs sliding in a
  // cell that keeps the last glyph's width and baseline. Only transform moves;
  // the text is put back as it was once the roll ends, and is said whole all
  // the way.
  M.odometer = function (el, o) {
    o = o || {};
    if (el.classList.contains('odo')) return;
    el.classList.add('odo');
    if (!M.on()) return;
    var text = el.textContent, box = document.createElement('span'), strips = [];
    box.setAttribute('aria-hidden', 'true');
    for (var i = 0; i < text.length; i++) {
      var ch = text.charAt(i);
      if (ch >= '1' && ch <= '9') {
        var c = document.createElement('span'), x = document.createElement('span'), s = document.createElement('span');
        c.className = 'odo-c'; x.className = 'odo-x'; x.textContent = ch; s.className = 'odo-s';
        for (var d = 0; d <= +ch; d++) { var g = document.createElement('span'); g.textContent = String(d); s.appendChild(g); }
        c.appendChild(x); c.appendChild(s); box.appendChild(c); strips.push([s, +ch]);
      } else box.appendChild(document.createTextNode(ch));
    }
    if (!strips.length) return;
    var said = document.createElement('span');
    said.className = 'vh'; said.textContent = text;
    var kept = [].slice.call(el.childNodes);
    el.textContent = ''; el.appendChild(said); el.appendChild(box);
    var h = step(strips[0][0].firstChild);
    var runs = strips.map(function (p) {
      return anim(p[0], [{ transform: 'translateY(0)' }, { transform: 'translateY(' + px(-p[1] * h) + ')' }],
        { duration: o.duration || 640, delay: o.delay || 0, easing: C.settle, fill: 'both' }).finished;
    });
    var done = function () { el.textContent = ''; kept.forEach(function (n) { el.appendChild(n); }); };
    settled(runs).then(done, done);
  };

  // A count rolls: up when it grows, down when it shrinks.
  M.count = function (el, to, o) {
    o = o || {};
    to = String(to);
    var from = el.dataset.n != null ? el.dataset.n : el.textContent.trim();
    el.dataset.n = to;
    if (el._roll) { el._roll.cancel(); el._roll = null; }
    if (from === to) { el.textContent = to; return; }
    if (!M.on() || !seen(el.getBoundingClientRect())) { el.textContent = to; return; }
    var up = +to > +from, c = document.createElement('span'), x = document.createElement('span'), s = document.createElement('span');
    var said = document.createElement('span');
    said.className = 'vh'; said.textContent = to;
    c.className = 'odo-c'; c.setAttribute('aria-hidden', 'true'); x.className = 'odo-x'; x.textContent = to; s.className = 'odo-s';
    [up ? from : to, up ? to : from].forEach(function (t) { var g = document.createElement('span'); g.textContent = t; s.appendChild(g); });
    c.appendChild(x); c.appendChild(s);
    el.textContent = ''; el.appendChild(said); el.appendChild(c);
    var h = step(s.firstChild), a = 'translateY(0)', b = 'translateY(' + px(-h) + ')';
    var r = el._roll = anim(s, up ? [{ transform: a }, { transform: b }] : [{ transform: b }, { transform: a }],
      { duration: o.duration || 360, delay: o.delay || 0, easing: C.move, fill: 'both' });
    quiet(r.finished.then(function () { if (el._roll === r) { el._roll = null; el.textContent = to; } }));
  };

  // ---------- a box changes height in the flow: laid out once, then it glides ----------
  // `watch` is what may change place, come or go. What moves is translated
  // from where it was; what goes leaves a copy that fades where it stood; the
  // box's bottom edge follows with a clip (growing) or a skirt of its own
  // colour (shrinking). Nothing is laid out frame by frame. `at` is the moment
  // the change should show (a token that brings it lands then): until then
  // everything holds its old place, and then it all changes at once.
  M.glide = function (box, update, o) {
    o = o || {};
    if (!M.on() || !box || !near(box, 0)) { update(); return; }
    var watch = (o.watch || []).filter(function (el) { return el && el !== box; });
    var before = watch.map(rect), copies = watch.map(function (el, i) { return before[i] ? el.cloneNode(true) : null; });
    var parents = watch.map(function (el) { return el.parentNode; });
    var b0 = box.getBoundingClientRect();
    update();
    var b1 = box.getBoundingClientRect(), dur = o.duration || T.move, R = radius(box), at = o.at || 0;
    box.classList.add('m-glide');
    var runs = [];
    watch.forEach(function (el, i) {
      var b = before[i], a = rect(el);
      if (b && a) {
        var dx = b.left - a.left, dy = b.top - a.top;
        if (Math.abs(dx) > .5 || Math.abs(dy) > .5)
          runs.push(anim(el, [{ transform: 'translate(' + px(dx) + ',' + px(dy) + ')' }, { transform: 'none' }],
            { duration: dur, delay: at, easing: C.move, fill: 'backwards' }).finished);
      } else if (!b && a) {
        runs.push(anim(el, [{ opacity: 0 }, { opacity: 1 }], { duration: T.state, delay: at + dur * .35, easing: C.out, fill: 'backwards' }).finished);
      } else if (b && !a) {
        var g = copies[i];
        g.classList.add('m-ghost'); g.setAttribute('aria-hidden', 'true'); g.setAttribute('inert', '');
        g.removeAttribute('id'); [].forEach.call(g.querySelectorAll('[id]'), function (n) { n.removeAttribute('id'); });
        // the copy stays in its own list or paragraph, so it keeps its look, and sits exactly where it was
        var home = parents[i], open = home && home.isConnected && !(home.tagName === 'DETAILS' && !home.open);
        g.style.left = '0px'; g.style.top = '0px'; g.style.width = px(b.width);
        (open ? home : box).appendChild(g);
        var gr = g.getBoundingClientRect();
        g.style.left = px(b.left - gr.left); g.style.top = px(b.top - gr.top);
        // it drifts up a little and fades just before the change shows, clearing its place: two texts never sit on each other
        var f = anim(g, [{ opacity: 1, transform: 'none' }, { opacity: 0, transform: 'translateY(-4px)' }],
          { duration: T.exit, delay: at ? Math.max(0, at - 80) : 0, easing: C.exit, fill: 'both' });
        quiet(f.finished.then(function () { g.remove(); }));
      }
    });
    var dh = b1.height - b0.height;
    if (dh > .5) {
      // A box that casts a shadow keeps it as it grows: the clip leaves room for it at the sides and the top, and once
      // the edge is down it goes on over the foot, so the shadow under the edge comes in with it and not after it.
      var room = reach(box), r = parseFloat(R) || 0;
      var frames = room[0] || room[1]
        ? [{ clipPath: edge(b1.width, b0.height, r, room[0]) }, { clipPath: edge(b1.width, b1.height, r, room[0]), offset: .95 },
          { clipPath: edge(b1.width, b1.height + room[1], r, room[0]) }]
        : [{ clipPath: 'inset(0 0 ' + px(dh) + ' 0 round ' + R + ')' }, { clipPath: 'inset(0 round ' + R + ')' }];
      runs.push(anim(box, frames, { duration: dur, easing: C.move }).finished);
    } else if (dh < -.5) {
      // Shrinking, the box hands its glass, its edge and its shadow to a stand-in behind its content, as tall as it
      // was, which comes up to its new foot: the edge brings its shadow up with it, and no second edge shows through.
      var cs = getComputedStyle(box), k = document.createElement('i');
      k.className = 'm-skirt'; k.setAttribute('aria-hidden', 'true');
      k.style.top = px(-(parseFloat(cs.borderTopWidth) || 0)); k.style.height = px(b0.height);
      k.style.left = px(-(parseFloat(cs.borderLeftWidth) || 0)); k.style.right = px(-(parseFloat(cs.borderRightWidth) || 0));
      k.style.backgroundImage = cs.backgroundImage; k.style.backgroundColor = cs.backgroundColor;
      k.style.border = cs.borderTopWidth + ' ' + cs.borderTopStyle + ' ' + cs.borderTopColor;
      k.style.borderRadius = cs.borderRadius; k.style.boxShadow = cs.boxShadow;
      var dress = bare(box), done = function () { k.remove(); dress(); };
      box.appendChild(k);
      runs.push(anim(k, [{ height: px(b0.height) }, { height: px(b1.height) }], { duration: dur, easing: C.move, fill: 'forwards' }).finished
        .then(done, done));
    }
    var end = function () { box.classList.remove('m-glide'); };
    settled(runs).then(end, end);
  };

  // ---------- a box changes place and size in a grid: one View Transition ----------
  // The page is not taken (`vt-live`), so it stays live under the morph; only
  // the box and its neighbours near the screen are named. Without View
  // Transitions the neighbours glide and the new content fades in.
  var vtCount = 0;
  M.morph = function (update, o) {
    o = o || {};
    if (!M.on()) { update(); return null; }
    var cands = [o.box].concat(o.peers || []).filter(function (el) { return el && near(el); });
    if (!document.startViewTransition) {
      M.glide(o.box, update, { watch: (o.peers || []).filter(function (el) { return near(el); }) });
      return null;
    }
    var named = [], dressed = [], id = ++vtCount;
    cands.forEach(function (el, i) {
      el.style.viewTransitionName = 'm' + id + '-' + i;
      el.style.viewTransitionClass = (o.cls || 'm-tile') + (el === o.box ? ' m-box' : ' m-peer') + level(el);
      named.push(el);
    });
    (o.over || []).forEach(function (el, i) {
      if (!el || el.hidden) return;
      el.style.viewTransitionName = 'm' + id + '-over-' + i;
      el.style.viewTransitionClass = 'm-pill';
      named.push(el);
    });
    root.classList.add('vt-live');
    // Once the old pictures are taken, each box is its content alone for the new ones, and its group draws its glass,
    // its edge and its shadow at the group's size: a new picture smaller than the group shows no edge of its own
    // inside it. Taken off before, the boxes would be seen bare for the frame the old pictures are taken in.
    var vt = document.startViewTransition(function () {
      cands.forEach(function (el) { dressed.push(bare(el)); });
      return update();
    });
    var clean = function () {
      root.classList.remove('vt-live');
      named.forEach(function (el) { el.style.viewTransitionName = ''; el.style.viewTransitionClass = ''; });
      dressed.forEach(function (dress) { dress(); });
    };
    quiet(vt.ready);
    vt.finished.then(clean, clean);
    return vt;
  };

  // ---------- reaching a place: a smooth scroll, then one ring on what was reached ----------
  M.ping = function (el) {
    var host = el.matches('details') ? el.querySelector(':scope > summary') || el : el;
    var ring = document.createElement('i');
    ring.className = 'm-ring'; ring.setAttribute('aria-hidden', 'true');
    host.appendChild(ring);
    if (M.on()) {
      var r = host.getBoundingClientRect(), echo = ring.cloneNode();
      host.appendChild(echo);
      var sx = 1 + 28 / Math.max(r.width, 1), sy = 1 + 28 / Math.max(r.height, 1);
      quiet(anim(echo, [{ opacity: .6, transform: 'none' }, { opacity: 0, transform: 'scale(' + sx.toFixed(4) + ',' + sy.toFixed(4) + ')' }],
        { duration: 820, delay: 90, easing: C.out, fill: 'both' }).finished.then(function () { echo.remove(); }));
    }
    quiet(anim(ring, [{ opacity: 0 }, { opacity: 1, offset: .1 }, { opacity: 1, offset: .72 }, { opacity: 0 }],
      { duration: 1600, easing: 'linear' }).finished.then(function () { ring.remove(); }));
  };
  M.reach = function (target) {
    if (!root.animate) return;
    var r = target.getBoundingClientRect();
    if (!M.on() || (r.top >= 0 && r.bottom <= innerHeight)) { requestAnimationFrame(function () { M.ping(target); }); return; }
    var done = false, t;
    function go() {
      if (done) return;
      done = true; clearTimeout(t); document.removeEventListener('scrollend', go, true);
      M.ping(target);
    }
    document.addEventListener('scrollend', go, true);
    t = setTimeout(go, 1100);
  };

  // ---------- a token travels from a tick to where Dig deeper keeps it ----------
  // One element on one smooth arc: a curve lifted towards the top of the
  // screen, sampled at equal lengths, so its speed follows one easing from
  // lift-off to landing with no corner on the way. The time grows with the
  // distance, so a long flight is not a fast one.
  var FLY_EASE = 'cubic-bezier(.37, 0, .35, 1)';
  M.flightTime = function (a, b) {
    var d = Math.hypot((b.left + b.width / 2) - (a.left + a.width / 2), (b.top + b.height / 2) - (a.top + a.height / 2));
    return Math.round(Math.min(820, Math.max(540, 430 + d * .3)));
  };
  function arc(x0, y0, x1, y1, n, box) {
    var dx = x1 - x0, dy = y1 - y0, d = Math.hypot(dx, dy) || 1;
    var nx = -dy / d, ny = dx / d;
    if (ny > 0) { nx = -nx; ny = -ny; }   // bend the path upwards, the way a thrown thing goes
    var lift = Math.min(72, 22 + d * .12);
    // the curve's farthest point is half the lift away from the straight line: keep it, and so the token, on
    // screen (on a phone the token is nearly as wide as the screen, and the path straightens)
    var mx = (x0 + x1) / 2, my = (y0 + y1) / 2;
    if (nx < 0) lift = Math.min(lift, 2 * (mx - box.x0) / -nx);
    if (nx > 0) lift = Math.min(lift, 2 * (box.x1 - mx) / nx);
    if (ny < 0) lift = Math.min(lift, 2 * (my - box.y0) / -ny);
    lift = Math.max(0, lift);
    var cx = mx + nx * lift, cy = my + ny * lift;
    var dense = [], len = [0], i, N = 120;
    for (i = 0; i <= N; i++) {
      var t = i / N, u = 1 - t;
      dense.push([u * u * x0 + 2 * u * t * cx + t * t * x1, u * u * y0 + 2 * u * t * cy + t * t * y1]);
      if (i) len.push(len[i - 1] + Math.hypot(dense[i][0] - dense[i - 1][0], dense[i][1] - dense[i - 1][1]));
    }
    var out = [], j = 0, total = len[N];
    for (var k = 0; k <= n; k++) {
      var want = total * k / n;
      while (j < N - 1 && len[j + 1] < want) j++;
      var f = (want - len[j]) / ((len[j + 1] - len[j]) || 1);
      out.push([dense[j][0] + (dense[j + 1][0] - dense[j][0]) * f, dense[j][1] + (dense[j + 1][1] - dense[j][1]) * f]);
    }
    return out;
  }
  function ease(x) { return x * x * (3 - 2 * x); }
  // `absorb`: it lands in a count (the pill's, or "and N more") and goes into
  // it; `host`: a destination still rising (the pill), aimed at where it will stop.
  M.fly = function (from, to, label, glyph, o) {
    o = o || {};
    if (!M.on() || !from || !to) return false;
    var a = from.getBoundingClientRect(), b = to.getBoundingClientRect();
    if (!seen(a) || !seen(b)) return false;
    var chip = document.createElement('span'), t = document.createElement('span');
    chip.className = 'm-fly'; chip.setAttribute('aria-hidden', 'true');
    if (glyph) chip.appendChild(glyph);
    t.textContent = label; chip.appendChild(t);
    // landing on a row, the token is exactly as wide as the row, so both cut a long title at the same letter
    if (!o.absorb) chip.style.maxWidth = px(Math.min(b.width + 23, innerWidth - 16));
    document.body.appendChild(chip);
    var c = chip.getBoundingClientRect(), rise = 0;
    if (o.host && window.DOMMatrix) rise = new DOMMatrix(getComputedStyle(o.host).transform).m42;
    var x0 = Math.min(Math.max(8, a.left + a.width / 2 - c.width / 2), innerWidth - c.width - 8), y0 = a.top + a.height / 2 - c.height / 2;
    var x1 = o.absorb ? b.left + b.width / 2 - c.width / 2 : Math.min(Math.max(8, b.left - 9), innerWidth - c.width - 8);
    var y1 = b.top - rise + b.height / 2 - c.height / 2;
    var dur = o.duration || M.flightTime(a, b), delay = o.delay || 0, hold = o.absorb ? 0 : 180, n = 36;
    var path = arc(x0, y0, x1, y1, n, { x0: 8, x1: innerWidth - c.width - 8, y0: 8 });
    // it lifts off at 72 % of its size and is whole a fifth of the way; into a count it shrinks again over the
    // second half and is gone as it arrives
    var frames = path.map(function (q, k) {
      var p = k / n, s = p < .2 ? .72 + .28 * ease(p / .2) : 1;
      if (o.absorb && p > .5) s = 1 - .84 * ease((p - .5) / .5);
      return { offset: p, transform: 'translate(' + px(q[0]) + ',' + px(q[1]) + ') scale(' + s.toFixed(3) + ')' };
    });
    anim(chip, frames, { duration: dur, delay: delay, easing: FLY_EASE, fill: 'both' });
    var all = dur + hold, inAt = (.12 * dur) / all;
    var fade = o.absorb ? [{ opacity: 0 }, { opacity: 1, offset: inAt }, { opacity: 1, offset: .74 }, { opacity: 0 }]
      : [{ opacity: 0 }, { opacity: 1, offset: inAt }, { opacity: 1, offset: dur / all }, { opacity: 0 }];
    var gone = anim(chip, fade, { duration: all, delay: delay, easing: 'linear', fill: 'both' });
    quiet(gone.finished.then(function () { chip.remove(); }, function () { chip.remove(); }));
    return { land: delay + dur };
  };

  // ---------- something becomes possible: it wakes, and sends one ring ----------
  M.wake = function (btn, delay) {
    if (!M.on()) return;
    btn.style.setProperty('--wake-delay', (delay || 0) + 'ms');
    btn.classList.remove('m-wake'); void btn.offsetWidth; btn.classList.add('m-wake');
    var end = function (ev) {
      if (ev.animationName !== 'm-wake') return;
      btn.classList.remove('m-wake'); btn.style.removeProperty('--wake-delay'); btn.removeEventListener('animationend', end);
    };
    btn.addEventListener('animationend', end);
  };

  // ---------- something that floats in from an edge: the pill ----------
  M.show = function (el) {
    if (!el.hidden && !el._hiding) return;
    if (el._anim) el._anim.cancel();
    el._hiding = false; el.hidden = false;
    if (!root.animate) return;
    if (!M.on()) { el._anim = anim(el, [{ opacity: 0 }, { opacity: 1 }], { duration: T.quick, easing: C.out }); return; }
    var base = getComputedStyle(el).transform, at = base === 'none' ? '' : base + ' ';
    el._anim = anim(el, [{ opacity: 0, transform: at + 'translateY(28px)' }, { opacity: 1, transform: at + 'translateY(0)' }], { duration: T.move, easing: C.move });
  };
  M.hide = function (el) {
    if (el.hidden || el._hiding) return;
    if (el._anim) el._anim.cancel();
    if (!root.animate) { el.hidden = true; return; }
    el._hiding = true;
    var base = getComputedStyle(el).transform, at = base === 'none' ? '' : base + ' ';
    var a = el._anim = anim(el, M.on() ? [{ opacity: 1, transform: at + 'translateY(0)' }, { opacity: 0, transform: at + 'translateY(16px)' }]
      : [{ opacity: 1 }, { opacity: 0 }], { duration: T.exit, easing: C.exit, fill: 'forwards' });
    quiet(a.finished.then(function () { if (el._hiding && el._anim === a) { el._hiding = false; el.hidden = true; a.cancel(); } }));
  };

  // ---------- a dialog grows out of the button that opened it (a sheet on a phone) ----------
  function sheet() { return matchMedia('(max-width: 699px)').matches; }
  M.openDialog = function (d, from) {
    if (d._closing) { d._closing.cancel(); d._closing = null; }
    if (!d.open) d.showModal();
    if (!root.animate) return;
    if (!M.on()) { anim(d, [{ opacity: 0 }, { opacity: 1 }], { duration: T.quick, easing: C.out }); return; }
    if (sheet()) {
      anim(d, [{ transform: 'translateY(100%)' }, { transform: 'none' }], { duration: T.move + 80, easing: C.move });
    } else {
      var r = d.getBoundingClientRect(), o = from ? from.getBoundingClientRect() : null;
      var ox = o && (o.width || o.height) ? o.left + o.width / 2 - r.left : r.width / 2;
      var oy = o && (o.width || o.height) ? o.top + o.height / 2 - r.top : r.height / 2;
      d.style.transformOrigin = px(ox) + ' ' + px(oy);
      anim(d, [{ opacity: 0, transform: 'scale(.86)' }, { opacity: 1, transform: 'none' }], { duration: T.move, easing: C.move });
    }
    [].forEach.call(d.querySelectorAll('.ask-list > li'), function (li, i) {
      anim(li, [{ opacity: 0, transform: 'translateY(10px)' }, { opacity: 1, transform: 'none' }],
        { duration: T.state + 40, delay: 140 + i * T.step, easing: C.out, fill: 'backwards' });
    });
  };
  // It leaves faster than it came; the dialog's own `close` follows.
  M.closeDialog = function (d) {
    if (!d.open || d._closing) return;
    if (!root.animate) { d.close(); return; }
    var frames = !M.on() ? [{ opacity: 1 }, { opacity: 0 }] : sheet() ? [{ transform: 'none' }, { transform: 'translateY(100%)' }]
      : [{ opacity: 1, transform: 'none' }, { opacity: 0, transform: 'scale(.95)' }];
    var a = d._closing = anim(d, frames, { duration: sheet() && M.on() ? T.exit + 60 : T.exit, easing: C.exit, fill: 'forwards' });
    quiet(a.finished.then(function () { if (d._closing !== a) return; d._closing = null; d.close(); a.cancel(); }));
  };

  // ---------- the theme spreads from its switch ----------
  M.theme = function (btn, apply) {
    if (!document.startViewTransition) { apply(); return; }
    var r = btn.getBoundingClientRect(), x = r.left + r.width / 2, y = r.top + r.height / 2;
    var far = Math.hypot(Math.max(x, innerWidth - x), Math.max(y, innerHeight - y));
    root.style.setProperty('--vx', px(x)); root.style.setProperty('--vy', px(y)); root.style.setProperty('--vr', px(far + 2));
    root.classList.add('vt-theme');
    var vt = document.startViewTransition(apply);
    var clean = function () { root.classList.remove('vt-theme'); };
    quiet(vt.ready);
    vt.finished.then(clean, clean);
  };

  // once, the first time most of an element is on screen
  M.firstSight = function (el, fn) {
    if (!('IntersectionObserver' in window)) { fn(); return; }
    var io = new IntersectionObserver(function (seen) {
      if (seen[0].intersectionRatio >= .6) { io.disconnect(); fn(); }
    }, { threshold: [.6] });
    io.observe(el);
  };

  // A loop (the mark that pings while the page waits, a breathing dot) runs
  // only while its element is on screen and the page is looked at: `cls` is
  // on it then, and off otherwise.
  M.loop = function (el, cls) {
    cls = cls || 'on';
    var vis = true, page = !document.hidden, stopped = false;
    var set = function () { el.classList.toggle(cls, vis && page && !stopped); };
    if ('IntersectionObserver' in window) new IntersectionObserver(function (seen) { vis = seen[0].isIntersecting; set(); }).observe(el);
    document.addEventListener('visibilitychange', function () { page = !document.hidden; set(); });
    set();
    return { stop: function () { stopped = true; set(); } };
  };

  // A line of words changes over: the old one rises out, and once it has
  // cleared its place the new one rises in, so two texts never sit on each other.
  M.say = function (el, text) {
    if (el.textContent === text) return;
    if (!M.on() || !near(el, 0)) { el.textContent = text; return; }
    var old = el.cloneNode(true);
    el.textContent = text;
    var r = el.getBoundingClientRect(), box = el.offsetParent || el.parentNode;
    var b = box.getBoundingClientRect ? box.getBoundingClientRect() : { left: 0, top: 0 };
    old.removeAttribute('id'); old.classList.add('m-ghost'); old.setAttribute('aria-hidden', 'true');
    old.style.left = px(r.left - b.left - (box.clientLeft || 0)); old.style.top = px(r.top - b.top - (box.clientTop || 0)); old.style.width = px(r.width);
    el.parentNode.insertBefore(old, el);
    quiet(anim(old, [{ opacity: 1, transform: 'none' }, { opacity: 0, transform: 'translateY(-8px)' }],
      { duration: T.exit, easing: C.exit, fill: 'both' }).finished.then(function () { old.remove(); }, function () { old.remove(); }));
    anim(el, [{ opacity: 0, transform: 'translateY(10px)' }, { opacity: 1, transform: 'none' }],
      { duration: T.move, delay: T.exit - 20, easing: C.out, fill: 'backwards' });
  };

  // ---------- what every page wires ----------

  // the theme: the system's until the reader picks one, then theirs for the rest of this tab
  function themeLabel() {
    var dark = root.dataset.theme ? root.dataset.theme === 'dark' : !!(window.matchMedia && matchMedia('(prefers-color-scheme: dark)').matches);
    E.all('.theme').forEach(function (b) { b.setAttribute('aria-label', dark ? W('top.theme_light') : W('top.theme_dark')); });
    return dark;
  }
  themeLabel();
  if (window.matchMedia) {
    var scheme = matchMedia('(prefers-color-scheme: dark)');
    if (scheme.addEventListener) scheme.addEventListener('change', themeLabel);
  }
  E.all('.theme').forEach(function (btn) {
    btn.addEventListener('click', function () {
      M.theme(btn, function () {
        var dark = themeLabel();
        root.dataset.theme = dark ? 'light' : 'dark';
        try { sessionStorage.setItem('echolot-theme', root.dataset.theme); } catch (err) { /* kept for this page only */ }
        themeLabel();
      });
    });
  });

  // A fold opens in place: a check's Details opens its tile to the grid's
  // whole width, and the tiles around it travel to their new places; a fold
  // in a dialog grows the dialog; any other fold unrolls, and what is below
  // it glides. Where motion is reduced, a fold opens as it always did.
  function below(el, stop) {
    var out = [];
    for (var n = el; n && n !== stop && n !== document.body; n = n.parentElement) {
      for (var s = n.nextElementSibling; s; s = s.nextElementSibling) if (near(s)) out.push(s);
    }
    return out;
  }
  E.wire(function () { E.all('details').forEach(function (d) {
    var s = d.querySelector(':scope > summary');
    if (!s || d.classList.contains('lang') || !E.once(s, 'fold')) return;
    s.addEventListener('click', function (ev) {
      if (!M.on() || ev.defaultPrevented) return;
      // a link or a button inside the summary does what it does
      var hit = ev.target.closest && ev.target.closest('a, button, input, label');
      if (hit && hit !== s && s.contains(hit)) return;
      ev.preventDefault();
      var opening = !d.open, body = [].slice.call(d.children).filter(function (c) { return c !== s; });
      var toggle = function () { d.open = opening; };
      var tile = d.closest('.tile'), dialog = d.closest('dialog');
      if (d.classList.contains('more') && tile && tile.parentElement) {
        var peers = [].slice.call(tile.parentElement.children).filter(function (t) { return t !== tile && t.classList.contains('tile'); });
        var pill = E.$('pill');
        M.morph(toggle, { box: tile, peers: peers, over: pill ? [pill] : [] });
      } else if (dialog) {
        M.morph(toggle, { box: dialog, cls: 'm-tile m-float' });
      } else {
        M.glide(tile || d.parentElement, toggle, { watch: below(d, d.closest('main')).concat(opening ? [] : body) });
      }
    });
  }); });

  // A square of the overview, or a level's count, leads to its check: a smooth scroll, then one ring on the check.
  E.all('.dots a, .legend a').forEach(function (a) {
    a.addEventListener('click', function () {
      var t = document.getElementById((a.getAttribute('href') || '').slice(1));
      if (t) M.reach(t);
    });
  });

  // The language: one press, a form to the server, which brings the reader back to this page in the other
  // language; what they did on it goes along
  // in this tab's storage and is put back once the page is here again: the scroll, the open folds, what is ticked,
  // chosen and typed. The page is drawn from the same pieces in either language, so the n-th fold is the same fold.
  var KEEP = 'echolot-keep', here = location.pathname + location.search;
  function kept(sel) { return E.all(sel).filter(function (el) { return !el.closest('.lang'); }); }
  E.all('form.lang').forEach(function (form) {
    form.addEventListener('submit', function () {
      var keep = { at: here, y: window.scrollY, open: [], fields: [] };
      kept('details').forEach(function (x, i) { if (x.open) keep.open.push(i); });
      kept('input, select, textarea').forEach(function (x, i) {
        if (x.type === 'hidden' || x.type === 'submit') return;
        keep.fields.push([i, x.type === 'checkbox' || x.type === 'radio' ? x.checked : x.value]);
      });
      try { sessionStorage.setItem(KEEP, JSON.stringify(keep)); } catch (err) { /* the page comes back as it is drawn */ }
    });
  });
  // put back once every script of the page has wired what it wires, so that a tick put back counts
  document.addEventListener('DOMContentLoaded', function () {
    var keep = null;
    try { keep = JSON.parse(sessionStorage.getItem(KEEP) || 'null'); sessionStorage.removeItem(KEEP); } catch (err) { return; }
    if (!keep || keep.at !== here) return;
    var folds = kept('details'), fields = kept('input, select, textarea');
    keep.open.forEach(function (i) { if (folds[i]) folds[i].open = true; });
    keep.fields.forEach(function (f) {
      var x = fields[f[0]];
      if (!x || x.disabled) return;
      var on = x.type === 'checkbox' || x.type === 'radio';
      if (on ? x.checked === f[1] : x.value === f[1]) return;
      if (on) x.checked = f[1]; else x.value = f[1];
      x.dispatchEvent(new Event(on ? 'change' : 'input', { bubbles: true }));
      if (!on) x.dispatchEvent(new Event('change', { bubbles: true }));
    });
    // at once and not smoothly, and again once the page has its face, which may change its height
    var back = function () { window.scrollTo({ top: keep.y, behavior: 'instant' }); };
    back();
    window.addEventListener('load', back);
  });

  // the page's own arrival
  if (root.classList.contains('arrive')) M.arrive();
})();

// Two columns side by side end level where they nearly do (#1520, #1531): a
// grid whose `data-level` names its two columns gets `level` where, with
// their cards at their own heights, the columns' ends are at most NEAR
// apart, and the page's styles then grow the shorter column to the taller
// one's end. Further apart, a card stretched to the other column would be
// mostly empty: each keeps its own height. The columns are measured again
// whenever a card in them changes its size, and not where they stand one
// under the other.
(function () {
  var NEAR = 64;
  var E = window.echolot;
  E.wire(function () { Array.prototype.forEach.call(document.querySelectorAll('[data-level]'), function (grid) {
    var named = grid.getAttribute('data-level');
    var cols = Array.prototype.filter.call(grid.children, function (el) { return el.matches(named); });
    if (cols.length !== 2 || !E.once(grid, 'level')) return;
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
  }); });
})();

// A segment of the main thread's bar writes its label inside where the label
// fits it whole at the width the segment has (#1572). The page comes with the
// server's guess, made for the narrowest bar that shows labels: `s-small` on a
// segment whose label it thinks does not fit, which hides the label. Here
// every label is shown, each segment measured, and `s-small` put back on
// those whose label is cut, all in one pass, so one segment's padding does
// not move the others while they are measured. Measured again when the bar
// changes its size, and once the page's face has loaded.
(function () {
  var bars = document.querySelectorAll('.seg');
  if (!bars.length) return;
  function measure() {
    Array.prototype.forEach.call(bars, function (bar) {
      var segs = Array.prototype.filter.call(bar.children, function (i) { return i.textContent; });
      segs.forEach(function (i) { i.classList.remove('s-small'); });
      var cut = segs.filter(function (i) { return i.scrollWidth > i.clientWidth; });
      cut.forEach(function (i) { i.classList.add('s-small'); });
    });
  }
  measure();
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(measure);
  if (!window.ResizeObserver) return;
  var due = false;
  var seen = new ResizeObserver(function () {
    if (due) return;
    due = true;
    requestAnimationFrame(function () { due = false; measure(); });
  });
  Array.prototype.forEach.call(bars, function (bar) { seen.observe(bar); });
})();

// The end of a run the reader started and watched (#1470): a recording on the
// start page, an agent on its investigation's page. The page that watched it
// marks the end (`echolot.ended`) just before it is drawn anew; the page that
// answers says what the server put on it (`kit.chime`): a sound, unless the
// reader switched it off in All settings, a mark in the tab's title while the
// tab is in the background, gone once the tab is shown, and the same words to a
// screen reader, a failure as an alert. A page opened any other way says
// nothing. The sounds are tones of Web Audio, not recordings. Ready is two
// tones up, failed two tones down, waiting one soft tone, each about a quarter
// second.
(function () {
  var E = window.echolot, KEY = 'echolot-sound', ENDED = 'echolot-ended';
  // [pitch in Hz, start and length in seconds] of each tone, and how loud
  var TONES = { done: [[660, 0, .11], [880, .12, .13]], fail: [[660, 0, .11], [440, .12, .13]], waiting: [[587, 0, .25]] };
  var LOUD = { done: .16, fail: .16, waiting: .08 };
  var audio = null;
  function on() { try { return localStorage.getItem(KEY) !== 'off'; } catch (err) { return true; } }
  function play(what) {
    var Ctx = window.AudioContext || window.webkitAudioContext, tones = TONES[what];
    if (!Ctx || !tones) return;
    try {
      audio = audio || new Ctx();
      if (audio.state === 'suspended' && audio.resume) audio.resume().then(null, function () { /* not allowed yet */ });
      var t0 = audio.currentTime + .02;
      tones.forEach(function (tone) {
        var osc = audio.createOscillator(), gain = audio.createGain(), at = t0 + tone[1], end = at + tone[2];
        osc.type = 'sine';
        osc.frequency.value = tone[0];
        // a short rise and a fall that dies away: no click at either end
        gain.gain.setValueAtTime(0.0001, at);
        gain.gain.linearRampToValueAtTime(LOUD[what], at + .012);
        gain.gain.exponentialRampToValueAtTime(0.0001, end);
        osc.connect(gain);
        gain.connect(audio.destination);
        osc.start(at);
        osc.stop(end + .02);
      });
    } catch (err) { /* no sound: the title and the screen reader say it all the same */ }
  }
  E.ended = function () { try { sessionStorage.setItem(ENDED, location.pathname); } catch (err) { /* nothing to carry */ } };

  // The switch and the buttons to hear each sound, in All settings.
  E.wire(function () {
    var box = E.$('sound-on');
    if (box && E.once(box, 'sound')) {
      box.checked = on();
      box.addEventListener('change', function () {
        try { if (box.checked) localStorage.removeItem(KEY); else localStorage.setItem(KEY, 'off'); } catch (err) { /* this page only */ }
      });
    }
    E.all('[data-chime-play]').forEach(function (b) {
      if (E.once(b, 'sound')) b.addEventListener('click', function () { play(b.getAttribute('data-chime-play')); });
    });
  });

  // What the page says of the end at `at`: its sound, the words to a screen
  // reader, and the mark in the title of a tab in the background. The page
  // drawn anew after a run ended says it as it loads; the start page, which
  // draws itself anew in place, says it once it has (`start.js`).
  function say(at) {
    if (!at) return;
    var what = at.getAttribute('data-chime'), said = at.getAttribute('data-chime-said') || '', title = document.title;
    document.documentElement.setAttribute('data-chimed', what);
    if (on()) play(what);
    // A region that is there before its words is one a screen reader listens to.
    var live = E.$('chime-said');
    if (live) live.remove();
    live = document.createElement('p');
    live.className = 'vh';
    live.id = 'chime-said';
    live.setAttribute('role', what === 'fail' ? 'alert' : 'status');
    document.body.appendChild(live);
    setTimeout(function () { live.textContent = said; }, 300);
    if (!document.hidden) return;
    document.title = W('chime.title', { said: said, title: title });
    document.addEventListener('visibilitychange', function back() {
      if (document.hidden) return;
      document.title = title;
      document.removeEventListener('visibilitychange', back);
    });
  }
  E.chime = { play: play, on: on, say: say };

  var was = null;
  try { was = sessionStorage.getItem(ENDED); sessionStorage.removeItem(ENDED); } catch (err) { was = null; }
  if (was === location.pathname) say(document.querySelector('[data-chime]'));
})();
