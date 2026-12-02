// The words of the page's scripts (`i18n.py`): `W(key, params)`, from the
// messages `kit.document` writes in place of the empty object below, out of
// the same catalog the page's own words come from. A placeholder is `{name}`;
// a message that counts takes `n`, and the language's plural rule, which
// comes with them, picks its form.
var W = (function (data) {
  var words = data.messages || {};
  function holds(condition, n) {
    if (!condition.length) return true;
    return condition.some(function (relations) {
      return relations.every(function (r) {
        var v = r[0] ? n % r[0] : n;
        var hit = r[2].some(function (range) { return range[0] <= v && v <= range[1]; });
        return hit !== r[1];
      });
    });
  }
  function category(rule, n) {
    rule = rule || [['other', []]];
    if (typeof n === 'number' && isFinite(n) && Math.floor(n) === n) {
      for (var i = 0; i < rule.length; i++) if (holds(rule[i][1], Math.abs(n))) return rule[i][0];
    }
    return rule[rule.length - 1][0];
  }
  return function (key, params) {
    var said = words[key];
    params = params || {};
    if (said == null) return key;
    if (typeof said === 'object') {
      var n = Number(params.n), cat = category(data.plural, n);
      if (!(cat in said)) cat = category(data.fallback, n);
      said = cat in said ? said[cat] : said[Object.keys(said)[0]];
    }
    return String(said).replace(/\{(\w+)\}/g, function (all, name) { return name in params ? String(params[name]) : all; });
  };
})(/* words */{});
