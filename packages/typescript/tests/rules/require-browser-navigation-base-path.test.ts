import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/require-browser-navigation-base-path.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const OPTIONS = [{ module: "./routes", export: "accountRoute" }];
const IMPORT = "import { accountRoute } from './routes';\n";
const ROUTE = "accountRoute('/settings')";
const errors = [{ messageId: "missingBasePath" }];

ruleTester().run("require-browser-navigation-base-path", rule, {
  valid: [
    { name: "inactive without a configured builder", code: `${IMPORT}window.location.assign(${ROUTE});` },
    { name: "scope by exact module", options: OPTIONS, code: "import { accountRoute } from './other/routes';\nlocation.assign(accountRoute('/settings'));" },
    { name: "scope by exported binding", options: OPTIONS, code: "import { otherRoute as accountRoute } from './routes';\nlocation.assign(accountRoute('/settings'));" },
    { name: "unrelated default export member", options: OPTIONS, code: "import paths from './routes';\nlocation.assign(paths.accountRoute('/settings'));" },
    { name: "ignores shadowed route builder", options: OPTIONS, code: `${IMPORT}function render(accountRoute) { location.assign(${ROUTE}); }` },
    { name: "ignores local history and location objects", options: OPTIONS, code: `${IMPORT}function render(history, location) { history.replaceState(null, '', ${ROUTE}); location.href = ${ROUTE}; }` },
    { name: "ignores shadowed window", options: OPTIONS, code: `${IMPORT}function render(window) { window.location.assign(${ROUTE}); }` },
    { name: "normalized destination", options: OPTIONS, code: `${IMPORT}window.location.assign(deploymentPath(${ROUTE}));` },
    { name: "framework destinations", options: OPTIONS, filename: "component.tsx", code: `${IMPORT}router.push(${ROUTE}); const link = <Link href={${ROUTE}} />;` },
    { name: "state metadata does not navigate", options: OPTIONS, code: `${IMPORT}history.replaceState({ route: ${ROUTE} }, '');` },
    { name: "history argument position is unknown after spread", options: OPTIONS, code: `${IMPORT}history.replaceState(...state, '', ${ROUTE});` },
    { name: "a root-relative string has no configured route provenance", options: OPTIONS, code: `${IMPORT}history.replaceState(history.state, '', '/account/settings');` },
    { name: "unknown and unrelated navigation destinations", options: OPTIONS, code: `${IMPORT}history.replaceState(null, '', nextUrl); location.assign('https://example.test'); location.replace('//example.test'); location.href = '/123/account'; location.href = '?tab=all'; history.pushState(null, '', '#tab');` },
    { name: "test file", options: OPTIONS, filename: "client.test.ts", code: `${IMPORT}location.assign(${ROUTE});` },
  ],
  invalid: [
    { name: "native History method", options: OPTIONS, code: `${IMPORT}window.history.replaceState(history.state, '', ${ROUTE});`, errors },
    { name: "aliased route builder", options: OPTIONS, code: "import { accountRoute as destination } from './routes';\nlocation.replace(destination('/settings'));", errors },
    { name: "namespace route builder and static computed members", options: OPTIONS, code: "import * as paths from './routes';\nself['history']['pushState'](null, '', paths.accountRoute('/settings'));", errors },
    { name: "configured default export with a TypeScript assertion", options: [{ module: "./routes", export: "default" }], code: "import destination from './routes';\nlocation.assign(destination('/settings') as string);", errors },
    { name: "Location href assignment", options: OPTIONS, code: `${IMPORT}globalThis.location.href = ${ROUTE};`, errors },
    { name: "Location assignment", options: OPTIONS, code: `${IMPORT}window.location = ${ROUTE};`, errors },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["require-browser-navigation-base-path"])).resolves.toBeGreaterThan(0);
});
