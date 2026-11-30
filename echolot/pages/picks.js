// What is ticked, the tile and the pill that count it, and the request it turns into.
//
// A check is ticked in its tile. The tile that leads to the agent says how many
// are ticked and which, and keeps Dig deeper; once something is ticked and that
// tile is out of view, a pill at the bottom does the same. The request is put
// together here, from what the page already holds, so it works in a file opened
// from disk: the head and the tail are on the dialog, the rows of each check on
// its tick.
(function () {
  var E = window.echolot, $ = E.$, all = E.all;
  var agent = $('agent'), ask = $('ask');
  if (!agent || !ask) return;
  // The most checks one question holds (`kit.FOCUS`, on the dialog): more
  // ticked, and the dialog says to tick fewer, so the button that ticks where
  // to start ticks no more (#932). A dialog that names none limits nothing.
  var focus = +ask.dataset.focus || Infinity;
  var pill = $('pill'), inView = true;

  function picks() { return all('.pick'); }
  function ticked() { return picks().filter(function (c) { return c.checked; }); }
  function tileOf(c) { return c.closest('.tile'); }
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
  function refresh() {
    var on = ticked(), n = on.length, total = picks().length;
    $('agent-n').textContent = String(n);
    var list = $('agent-list'); list.textContent = '';
    on.forEach(function (c) {
      var li = document.createElement('li'), s = document.createElement('span');
      var icon = document.querySelector('[data-icon="' + c.dataset.level + '"]');
      if (icon) li.appendChild(icon.firstElementChild.cloneNode(true));
      s.textContent = c.dataset.title; li.appendChild(s); list.appendChild(li);
    });
    $('agent-go').disabled = n === 0;
    $('agent-why').hidden = n > 0;
    $('agent-clear').hidden = n === 0;
    $('agent-start').hidden = n >= total || (n > 0 && startTicked());
    if (pill) {
      $('pill-t').textContent = n + (n === 1 ? ' check ticked' : ' checks ticked');
      pill.hidden = n === 0 || inView || ask.open;
    }
    E.onPick.forEach(function (f) { f(); });
  }
  if (pill && 'IntersectionObserver' in window) {
    new IntersectionObserver(function (seen) { inView = seen[0].isIntersecting; refresh(); }, { threshold: 0.35 }).observe(agent);
  }
  document.addEventListener('change', function (ev) {
    if (ev.target.classList && ev.target.classList.contains('pick')) refresh();
  });
  // Emptying the list takes its buttons away, and focus must not go with them.
  $('agent-start').addEventListener('click', function () {
    var want = toStart();
    picks().forEach(function (c) { c.checked = want.indexOf(c) >= 0; });
    refresh(); $('agent-go').focus();
  });
  function clear() { picks().forEach(function (c) { c.checked = false; }); refresh(); $('agent-start').focus(); }
  $('agent-clear').addEventListener('click', clear);
  if (pill) $('pill-clear').addEventListener('click', clear);

  // A square of the overview, or a level's count, leads to its check, which says it was jumped to.
  all('.dots a, .legend a').forEach(function (a) {
    a.addEventListener('click', function () {
      var t = document.getElementById(a.getAttribute('href').slice(1)); if (!t) return;
      t.classList.remove('flash'); void t.offsetWidth; t.classList.add('flash');
    });
  });

  // The request, block by block, as report_page.request_text puts it together.
  function request() {
    var rows = [], d = ask.dataset, blocks = [d.question];
    ticked().forEach(function (c) { rows = rows.concat(c.dataset.req.split('\n')); });
    if (d.warn) blocks.push(d.warnHead + '\n' + d.warn);
    blocks.push([d.rowsHead].concat(rows).join('\n'));
    blocks.push(d.tail);
    return blocks.join('\n\n');
  }
  E.request = request;
  E.ticked = ticked;
  function open() {
    var many = $('ask-many'), n = ticked().length;
    many.hidden = n <= focus;
    many.textContent = (ask.dataset.manyNote || '').split('{n}').join(String(n));
    var list = $('ask-list'); list.textContent = '';
    ticked().forEach(function (c) {
      var li = document.createElement('li'), s = document.createElement('span'), tile = tileOf(c);
      var icon = tile && tile.querySelector('.ic');
      li.className = tile ? (tile.className.match(/\blv-\w+/) || [''])[0] : '';
      if (icon) li.appendChild(icon.cloneNode(true));
      s.textContent = c.dataset.title; li.appendChild(s); list.appendChild(li);
    });
    $('ask-text').textContent = request();
    $('ask-copy').lastElementChild.textContent = 'Copy the request';
    $('ask-said').textContent = '';
    ask.showModal();
    if (pill) pill.hidden = true;
    ($('ask-start') || $('ask-copy')).focus();
  }
  $('agent-go').addEventListener('click', open);
  if (pill) $('pill-go').addEventListener('click', open);
  $('ask-close').addEventListener('click', function () { ask.close(); });
  ask.addEventListener('click', function (ev) { if (ev.target === ask) ask.close(); });
  ask.addEventListener('close', function () { refresh(); $('agent-go').focus({ preventScroll: true }); });

  // The clipboard first. Where the browser keeps it from a page (some do for a
  // file on disk), the text is selected, and the old command is tried on it.
  $('ask-copy').addEventListener('click', function () {
    var btn = this.lastElementChild, pre = $('ask-text'), said = $('ask-said');
    // The button's new words are said aloud too: a changed label is not announced by itself.
    function say(text) { btn.textContent = text; said.textContent = text; }
    function done() { say('Copied'); }
    function select() {
      pre.closest('details').open = true;
      var range = document.createRange(); range.selectNodeContents(pre);
      var sel = window.getSelection(); sel.removeAllRanges(); sel.addRange(range);
      var ok = false;
      try { ok = document.execCommand('copy'); } catch (err) { ok = false; }
      if (ok) return done();
      say('Selected: copy it now');
    }
    try { navigator.clipboard.writeText(pre.textContent).then(done, select); } catch (err) { select(); }
  });

  E.refresh = refresh;
  refresh();
})();
