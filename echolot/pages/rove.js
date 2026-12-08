// A list of many items is one Tab stop: Tab comes to the item last moved to,
// at the start the one marked pressed, else the first, and the arrow keys
// move along the list, Home and End to its ends. Left and right go one item
// at a time; up and down go a row at a time where the items stand in rows, as
// the report's squares of the checks do, and one item where they stand in a
// column, as the start page's devices and the bars of a chart do. An item is
// a link, a button, or a row that takes focus for its tooltip (`data-tip`),
// as a bar of a chart does. A list says it is one by
// `data-rove`; in a table's body that says so, the items are the link of each
// row, as the start page's scenarios have. Without script every item is a Tab
// stop of its own, as a link is.
(function () {
  var E = window.echolot;
  // The items of a list as it stands now: a list the start page drew anew in
  // place may have other items than it was wired with.
  function itemsOf(list) {
    // Rows of a table, or items that hold more than their link (`data-rove="in"`,
    // the tickets of the start page's board, whose flags stay Tab stops of
    // their own): the link of each.
    var inner = list.tagName === 'TBODY' ? list.rows : list.dataset.rove === 'in' ? list.children : null;
    var items = inner
      ? Array.prototype.map.call(inner, function (el) { return el.querySelector('a'); }).filter(Boolean)
      : Array.prototype.filter.call(list.children, function (el) { return el.matches('a, button, [data-tip]'); });
    return { inner: inner, items: items };
  }
  function wire() { Array.prototype.forEach.call(document.querySelectorAll('[data-rove]'), function (list) {
    var items = itemsOf(list).items;
    if (items.length < 2) return;
    var on = items.filter(function (el) { return el.getAttribute('aria-pressed') === 'true'; })[0] || items[0];
    items.forEach(function (el) { el.tabIndex = el === on ? 0 : -1; });
    if (!E.once(list, 'rove')) return;
    // How many items stand in the first row: the step of up and down.
    // A table's rows stand in a column: one row at a time.
    function row(got) {
      var inner = got.inner, items = got.items;
      if (list.tagName === 'TBODY') return 1;
      if (inner) return items.filter(function (el) { return el.closest('li').offsetTop === inner[0].offsetTop; }).length || 1;
      var top = items[0].offsetTop, n = 0;
      while (n < items.length && items[n].offsetTop === top) n++;
      return n || 1;
    }
    list.addEventListener('keydown', function (ev) {
      var got = itemsOf(list), items = got.items, at = items.indexOf(document.activeElement);
      if (at < 0) return;
      function go(i) {
        var to = items[Math.max(0, Math.min(items.length - 1, i))];
        items.forEach(function (el) { el.tabIndex = el === to ? 0 : -1; });
        to.focus();
      }
      var step = { ArrowRight: 1, ArrowLeft: -1, ArrowDown: row(got), ArrowUp: -row(got) }[ev.key];
      if (step) go(at + step);
      else if (ev.key === 'Home') go(0);
      else if (ev.key === 'End') go(items.length - 1);
      else return;
      ev.preventDefault();
    });
  }); }
  if (E && E.wire) E.wire(wire); else wire();
})();
