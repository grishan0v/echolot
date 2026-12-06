// What is ticked, the tile and the pill that count it, and the request it turns into.
//
// A check is ticked in its tile. The tile that leads to the agent says how many
// are ticked and which, and keeps Dig deeper; once something is ticked and that
// tile is out of view, a pill at the bottom does the same. The request is put
// together here, from what the page already holds, so it works in a file opened
// from disk: the head and the tail are on the dialog, the rows of each check on
// its tick.
//
// The motion is `echolot.motion` (`base.js`): a tick sends a token with the
// check's name from the tick to its row in the tile, or to the pill's count
// when the tile is out of view; the row, the count and Dig deeper answer as it
// lands. Nothing waits for it, and where motion is reduced it all changes at once.
(function () {
  var E = window.echolot, $ = E.$, all = E.all, M = E.motion;
  var agent = $('agent'), ask = $('ask');
  if (!agent || !ask) return;
  // The most checks one question holds (`kit.FOCUS`, on the dialog): more
  // ticked, and the dialog says to tick fewer, so the button that ticks where
  // to start ticks no more (#932). A dialog that names none limits nothing.
  var focus = +ask.dataset.focus || Infinity;
  var pill = $('pill'), inView = true;
  var list = $('agent-list'), go = $('agent-go'), start = $('agent-start'), clear = $('agent-clear'), why = $('agent-why');
  // the same reason in the page's head, where the head holds Dig deeper
  var headWhy = $('agent-head-why');
  var pillN = $('pill-n'), pillW = $('pill-w');

  function picks() { return all('.pick'); }
  function ticked() { return picks().filter(function (c) { return c.checked; }); }
  function tileOf(c) { return c.closest('.tile'); }
  // The icon of a level, from the sprites the page carries.
  function icon(level) {
    var sprite = document.querySelector('[data-icon="' + level + '"]');
    return sprite && sprite.firstElementChild ? sprite.firstElementChild.cloneNode(true) : null;
  }
  // Where to start: the checks that need attention, the `focus` largest of
  // them when there are more, or with none of those the two that found the
  // largest thing. One investigation, one question.
  function toStart() {
    var own = picks(), largest = function (a, b) { return (+b.dataset.weight || 0) - (+a.dataset.weight || 0); };
    var red = own.filter(function (c) { return c.dataset.level === 'red'; });
    return red.length ? red.sort(largest).slice(0, focus) : own.sort(largest).slice(0, 2);
  }
  function startTicked() {
    var want = toStart(), on = ticked();
    return want.length === on.length && want.every(function (c) { return c.checked; });
  }
  // The pill shows once something is ticked and the tile is out of view.
  function place() {
    if (!pill) return;
    if (ticked().length === 0 || inView || ask.open) M.hide(pill); else M.show(pill);
  }
  // Where a token lands: its row in the tile when the tile is in sight, else the pill's count.
  function landing() {
    if (inView) return agent.querySelector('.agent-slot') || list;
    if (pill && !pill.hidden) return pillN;
    return null;  // the pill is about to rise from the bottom edge
  }

  // The place in the tile holds three rows. With more ticked, the first two
  // and a third that says how many more: it takes in the tokens of the checks
  // it counts, and its number rolls when that changes.
  var was = 0, more = null, moreN = null;
  // `fresh`: the checks just ticked; a token travels from each one's tick.
  function refresh(fresh) {
    fresh = fresh || [];
    var on = ticked(), n = on.length, total = picks().length;
    // The flights are timed before anything changes, so that the row, the
    // count and Dig deeper answer as each token lands. A long flight takes
    // longer; several tokens leave 90 ms apart. A token flies only when its
    // tick and the place it lands are both on screen.
    var plan = {}, land = 0, flights = 0;
    if (M.on()) fresh.forEach(function (c) {
      var tick = c.closest('.tick'), z = landing();
      if (!tick || !M.near(tick, 0) || (z && !M.near(z, 0))) return;
      var zr = z ? z.getBoundingClientRect() : { left: innerWidth / 2 - 40, top: innerHeight - 52, width: 80, height: 24 };
      var q = plan[c.dataset.id] = { delay: flights++ * 90, dur: M.flightTime(tick.getBoundingClientRect(), zr) };
      land = Math.max(land, q.delay + q.dur);
    });
    // The list makes room a little before the tokens land (what leaves fades,
    // the rest glides), so each token drops into a free place.
    var settle = land ? Math.max(0, land - 220) : 0, moreRoll = null;
    M.glide(agent, function () {
      var hadMore = !!(more && more.parentNode === list), keep = {};
      all(':scope > li', list).forEach(function (li) { keep[li.dataset.id] = li; });
      var rows = document.createDocumentFragment();
      on.forEach(function (c) {
        var li = keep[c.dataset.id];
        if (!li) {
          li = document.createElement('li'); li.dataset.id = c.dataset.id;
          var s = document.createElement('span'), g = icon(c.dataset.level);
          if (g) li.appendChild(g);
          s.textContent = c.dataset.title; li.appendChild(s);
          if (M.on()) {
            // a row whose token is on its way comes in under it as it lands, in place
            var q = plan[c.dataset.id];
            li.classList.add('m-row-in'); li.style.setProperty('--row-delay', (q ? q.delay + q.dur - 60 : 0) + 'ms');
            if (q) li.style.setProperty('--row-x', '0px');
            li.addEventListener('animationend', function () { li.classList.remove('m-row-in'); }, { once: true });
          }
        }
        rows.appendChild(li);
      });
      list.textContent = ''; list.appendChild(rows);
      var many = n > 3;
      list.classList.toggle('many', many);
      if (many) {
        if (!more) {
          more = document.createElement('li'); more.className = 'more'; more.dataset.id = 'more';
          moreN = document.createElement('span'); moreN.className = 'more-n';
          more.appendChild(document.createTextNode(W('kit.agent.more_before'))); more.appendChild(moreN);
          more.appendChild(document.createTextNode(W('kit.agent.more_after')));
        }
        list.appendChild(more);
        if (!hadMore) {
          moreN.textContent = String(n - 2); delete moreN.dataset.n;
          if (M.on()) {
            more.classList.add('m-row-in'); more.style.setProperty('--row-delay', land + 'ms');
            more.addEventListener('animationend', function () { more.classList.remove('m-row-in'); }, { once: true });
          }
        } else moreRoll = n - 2;
      }
      if (was === 0 && n > 0) go.style.setProperty('--wake-delay', land + 'ms');
      else go.style.removeProperty('--wake-delay');
      go.disabled = n === 0;
      why.hidden = n > 0;
      if (headWhy) headWhy.hidden = n > 0;
      clear.hidden = n === 0;
      start.hidden = n >= total || (n > 0 && startTicked());
    }, { watch: all(':scope > li', list).concat([start, go, clear, why, agent.querySelector('.tip')]), at: settle });
    if (moreRoll !== null) M.count(moreN, moreRoll, { delay: land });
    M.count($('agent-n'), n, { delay: land });
    if (was === 0 && n > 0) M.wake(go, land);
    if (pill) {
      M.count(pillN, n, { delay: pill.hidden ? 0 : land });
      pillW.textContent = W('kit.pill.ticked', { n: n });
    }
    place();
    fresh.forEach(function (c) {
      var q = plan[c.dataset.id];
      if (!q) return;
      var tick = c.closest('.tick'), row = inView ? list.querySelector('li[data-id="' + c.dataset.id + '"]') : null;
      // a check that "and N more" counts sends its token into that number
      if (row && !row.getClientRects().length) row = more && more.parentNode === list ? moreN : null;
      var dest = row || (pill && !pill.hidden ? pillN : null), into = !row || row === moreN;
      var flew = M.fly(tick, dest, c.dataset.title, icon(c.dataset.level), { delay: q.delay, duration: q.dur, host: row ? null : pill, absorb: into });
      // nothing could fly: the row comes at once
      if (!flew && row && row !== moreN) row.style.setProperty('--row-delay', '0ms');
    });
    was = n;
    E.onPick.forEach(function (f) { f(); });
  }
  if ('IntersectionObserver' in window) {
    new IntersectionObserver(function (seen) { inView = seen[0].isIntersecting; place(); }, { threshold: 0.35 }).observe(agent);
  }
  document.addEventListener('change', function (ev) {
    var c = ev.target;
    if (c.classList && c.classList.contains('pick')) refresh(c.checked ? [c] : []);
  });
  // Emptying the list takes its buttons away, and focus must not go with them.
  start.addEventListener('click', function () {
    var want = toStart(), fresh = [];
    picks().forEach(function (c) { var had = c.checked; c.checked = want.indexOf(c) >= 0; if (c.checked && !had) fresh.push(c); });
    refresh(fresh); go.focus({ preventScroll: true });
  });
  function clearAll() { picks().forEach(function (c) { c.checked = false; }); refresh(); start.focus(); }
  clear.addEventListener('click', clearAll);
  if (pill) $('pill-clear').addEventListener('click', clearAll);

  // The request, as report_page.request_text puts it together: every block
  // before the rows as the page holds them, then the rows of what is ticked,
  // then the last line. The blocks before are the page's to put together, so
  // that the copy is what a served page hands its own agent (#1124).
  function request() {
    var rows = [], d = ask.dataset;
    ticked().forEach(function (c) { rows = rows.concat(c.dataset.req.split('\n')); });
    return [d.head, [d.rowsHead].concat(rows).join('\n'), d.tail].join('\n\n');
  }
  E.request = request;
  E.ticked = ticked;
  // The dialog grows out of the button that opened it, and the ticked checks come into it one after another.
  function open(ev) {
    var many = $('ask-many'), n = ticked().length;
    many.hidden = n <= focus;
    many.textContent = (ask.dataset.manyNote || '').split('{n}').join(String(n));
    var shown = $('ask-list'); shown.textContent = '';
    ticked().forEach(function (c) {
      var li = document.createElement('li'), s = document.createElement('span'), tile = tileOf(c);
      var ic = tile && tile.querySelector('.ic');
      li.className = tile ? (tile.className.match(/\blv-\w+/) || [''])[0] : '';
      if (ic) li.appendChild(ic.cloneNode(true));
      s.textContent = c.dataset.title; li.appendChild(s); shown.appendChild(li);
    });
    $('ask-text').textContent = request();
    $('ask-copy').lastElementChild.textContent = W('kit.ask.copy');
    $('ask-said').textContent = '';
    M.openDialog(ask, ev && ev.currentTarget);
    place();
    ($('ask-start') || $('ask-copy')).focus();
  }
  go.addEventListener('click', open);
  if (pill) $('pill-go').addEventListener('click', open);
  // It leaves faster than it came, by Close, a click beside it or Escape.
  $('ask-close').addEventListener('click', function () { M.closeDialog(ask); });
  ask.addEventListener('click', function (ev) { if (ev.target === ask) M.closeDialog(ask); });
  ask.addEventListener('cancel', function (ev) { if (M.on()) { ev.preventDefault(); M.closeDialog(ask); } });
  ask.addEventListener('close', function () { refresh(); go.focus({ preventScroll: true }); });

  // The clipboard first. Where the browser keeps it from a page (some do for a
  // file on disk), the text is selected, and the old command is tried on it.
  $('ask-copy').addEventListener('click', function () {
    var btn = this.lastElementChild, pre = $('ask-text'), said = $('ask-said');
    // The button's new words are said aloud too: a changed label is not announced by itself.
    function say(text) {
      btn.textContent = text; said.textContent = text;
      if (M.on()) M.anim(btn, [{ opacity: 0, transform: 'translateY(6px)' }, { opacity: 1, transform: 'none' }], { duration: M.T.state, easing: M.E.out });
    }
    function done() { say(W('kit.copied')); }
    function select() {
      pre.closest('details').open = true;
      var range = document.createRange(); range.selectNodeContents(pre);
      var sel = window.getSelection(); sel.removeAllRanges(); sel.addRange(range);
      var ok = false;
      try { ok = document.execCommand('copy'); } catch (err) { ok = false; }
      if (ok) return done();
      say(W('kit.selected_copy'));
    }
    try { navigator.clipboard.writeText(pre.textContent).then(done, select); } catch (err) { select(); }
  });

  E.refresh = refresh;
  refresh();
})();
