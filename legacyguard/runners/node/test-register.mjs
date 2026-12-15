// M5: `node --import test-register.mjs a.test.ts` runs a node:test file with the runner's import rules (extensionless
// and aliased imports, TypeScript that strip mode refuses). No target, no blocks: the OS sandbox holds the process.
import { register } from "node:module";
const { root, aliases } = JSON.parse(process.env.LG_TEST_LOADER);
delete process.env.LG_TEST_LOADER;
register(new URL("./loader-hooks.mjs", import.meta.url), { data: { root, aliases, targetUrl: null, targetName: "default" } });
