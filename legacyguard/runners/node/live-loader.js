// Live replay for TS/JS (runner/js_live.py): this text is appended to the edited file in a private copy of a tree, after the
// file's own code, so line numbers stay (function declarations are hoisted: a call made while the file loads finds them).
// The project's own compiler compiles it with the file, for whatever target the project asks: with TypeScript's ES5 target
// `[...set]` gives an empty list. So the code here is ES3, and the recorder itself (live-recorder.js with lgcanon.mjs) is the
// string __LG_TEXT__, which no compiler changes. The indirect eval runs it in the realm of the test (jest runs tests in a vm
// context), where `instanceof Map` holds for the test's own values. __LG_ROOT__ is replaced by a JSON string.
var __lg_live$;
function __lg_call$(id, owner, own, self, args, body, made, named) {
  if (!__lg_live$) __lg_live$ = __lg_load$();
  return __lg_live$(id, owner, own, self, args, body, made, named);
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
