// The calendar takes month names, weekdays and the first day of the week from
// moment.js, which Dash ships with every language but leaves on English and has
// no setting for. This finds that copy of moment and sets the page's language.
(function () {
  'use strict';

  var moment = null;

  function apply() {
    if (moment) moment.locale(document.documentElement.lang || 'en');
  }

  // webpack hands its loader to anything pushed here, also when the push comes
  // before the Dash components have loaded.
  var chunks = window.webpackChunkdash_core_components = window.webpackChunkdash_core_components || [];
  chunks.push([['apex-calendar-language'], {}, function (load) {
    try {
      var id = Object.keys(load.m).find(function (key) {
        return load.m[key].toString().indexOf('.isMoment=') !== -1;
      });
      moment = id && load(id);
      apply();
    } catch (e) {
      console.warn('The calendar stays in English:', e);
    }
  }]);

  new MutationObserver(apply).observe(document.documentElement,
    { attributes: true, attributeFilter: ['lang'] });
})();
