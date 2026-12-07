// The start page's board and what is flagged on it for the agent
// (`start_page._board`, `_for_agent`). A flag is a box of the board's form;
// the agent's card has a row for each check that can be flagged, and shows
// the ones flagged now. With nothing flagged it says what to do, and the
// head's Dig deeper, which sends the form, waits. With script off the card
// shows the flags the page was drawn with, and Dig deeper sends what is
// flagged when it is pressed.
(function () {
  var form = document.getElementById('board-form');
  if (!form) return;
  var hint = document.getElementById('fa-hint');
  var go = document.querySelector('button[type="submit"][form="board-form"]');
  function flags() { return Array.prototype.slice.call(document.querySelectorAll('input.fl-i')); }
  function sync() {
    var n = 0;
    flags().forEach(function (f) {
      var row = document.getElementById('fa-' + f.dataset.key);
      if (row) row.hidden = !f.checked;
      if (f.checked) n++;
    });
    if (hint) hint.hidden = n > 0;
    if (go) go.disabled = n === 0;
  }
  document.addEventListener('change', function (ev) {
    if (ev.target.classList && ev.target.classList.contains('fl-i')) sync();
  });
  sync();
})();
