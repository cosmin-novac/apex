// Spanish, Italian, Polish and Portuguese write 1234,56 but 12.345,67.
// Plotly groups digits from four on and has no setting for that, so the number
// formatter of a chart is wrapped before its tooltip is drawn.
(function () {
  'use strict';

  var FROM_FIVE_DIGITS = ['es', 'it', 'pl', 'pt'];

  function wrap(numberFormat, separator) {
    if (!numberFormat || numberFormat.apexWrapped) return numberFormat;
    var wrapped = function (spec) {
      var format = numberFormat(spec);
      return function (value) {
        var text = format(value);
        var groups = text.split(separator);
        // One separator with a single digit before it: 1.234 but not 12.345.
        return groups.length === 2 && /(^|\D)\d$/.test(groups[0]) ? groups.join('') : text;
      };
    };
    wrapped.apexWrapped = true;
    return wrapped;
  }

  function prepare(event) {
    if (FROM_FIVE_DIGITS.indexOf(document.documentElement.lang) === -1) return;
    var chart = event.target.closest && event.target.closest('.js-plotly-plot');
    var layout = chart && chart._fullLayout;
    if (!layout || !layout._d3locale || !layout.separators || layout.separators.length < 2) return;
    var separator = layout.separators.charAt(1);
    layout._d3locale.numberFormat = wrap(layout._d3locale.numberFormat, separator);
    Object.keys(layout).forEach(function (key) {
      if (/^[xy]axis\d*$/.test(key) && layout[key]._numFormat) {
        layout[key]._numFormat = wrap(layout[key]._numFormat, separator);
      }
    });
  }

  // Plotly builds a new formatter with every redraw, hence on every move.
  ['mousemove', 'mouseover', 'touchstart', 'pointerdown'].forEach(function (type) {
    document.addEventListener(type, prepare, { capture: true, passive: true });
  });
})();
