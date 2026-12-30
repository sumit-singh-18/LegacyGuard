// Live replay for TS/JS (runner/js_live.py): this text is appended to the edited file in a private copy of a tree, after the
// file's own code, so line numbers stay (function declarations are hoisted: a call made while the file loads finds them).
// The project's own compiler compiles it with the file, for whatever target the project asks: with TypeScript's ES5 target
// `[...set]` gives an empty list. So the code here is ES3, and the recorder itself (live-recorder.js with lgcanon.mjs) is the
// string __LG_TEXT__, which no compiler changes. The indirect eval runs it in the realm of the test (jest runs tests in a vm
// context), where `instanceof Map` holds for the test's own values. __LG_ROOT__ is replaced by a JSON string.
// Reports of changed lines (js_live.instrument): p$ takes one from a default value, which is evaluated before the body and so before
// the recorder is called; h$ hands these on when the body begins. `call` is the `arguments` of the call where a function has its
// own: a call that ends in its default values must not leave its reports to the next one. Where it has none, m$ stands before and
// behind a default value: only the reports of one that was there at the end count.
// e$ comes before a `catch` of a recorded function: it takes the reports out of the message of an error of the engine.
var __lg_live$;
function __lg_call$(id, owner, own, self, args, body, made, named) {
  if (!__lg_live$) __lg_live$ = __lg_load$();
  return __lg_live$(id, owner, own, self, args, body, made, named);
}
function __lg_e$(e) {
  if (__lg_live$ && __lg_live$.plain) __lg_live$.plain(e);
}
var __lg_early$;
function __lg_p$(id, line, call) {
  if (!__lg_early$ || __lg_early$.length > 999) __lg_early$ = [];
  __lg_early$.push([id, line, call, false]);
}
function __lg_m$(id, there) {
  var all = __lg_early$ || [], rest = [], i;
  for (i = 0; i < all.length; i++) {
    if (there && all[i][0] === id) all[i][3] = true;
    if (all[i][0] !== id || all[i][3]) rest.push(all[i]);
  }
  __lg_early$ = rest;
}
function __lg_h$(report, id, call, values) {
  var all = __lg_early$ || [], rest = [], i;
  for (i = 0; i < all.length; i++) {
    if (all[i][0] === id && (call ? all[i][2] === call : all[i][3])) report(all[i][1], values);
    else if (all[i][0] !== id || call) rest.push(all[i]);
  }
  __lg_early$ = rest;
}
function __lg_load$() {
  var live, why;
  try {
    live = (0, eval)(__LG_TEXT__)(__LG_ROOT__);
    if (typeof live === "function") return live;
    why = "eval gave no function";
  } catch (e) {
    why = String((e && e.message) || e);
  }
  try {
    process.getBuiltinModule("fs").appendFileSync(process.env.LG_LIVE_OUT, JSON.stringify({ blocked: why.slice(0, 200) }) + "\n");
  } catch (e) { /* not a recorded run */ }
  return function (id, owner, own, self, args, body) { return body(function () {}); };
}
