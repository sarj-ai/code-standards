/** @fileoverview require-browser-navigation-base-path — executable examples of native browser navigation with a deployment prefix. */

import type { RuleDocumentation } from "../documentation.js";

const OPTIONS = [{ module: "./routes", export: "accountRoute" }] as const;
const IMPORT = "import { accountRoute } from './routes';\n";

export const REQUIRE_BROWSER_NAVIGATION_BASE_PATH_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Preserve the deployment base path when passing app routes to native browser navigation.",
  rationale: "Native History and Location APIs take URLs as written. When an app is mounted at a subpath, a route builder that only adds its feature prefix can send the browser outside the app.",
  remediation: "Wrap the route in the app's deployment-path helper before passing it to History or Location.",
  category: "correctness",
  limitations: [
    "Configure the exact module specifier and exported function as { module, export }. Only configure a route builder whose outputs always start at the app root, omitting the deployment prefix. Without options the rule is inactive.",
    "Checks the immediate destination of global History pushState or replaceState, Location assign or replace, and location or location.href assignments. Accepts destinations passed through a wrapper and leaves framework links and routers to their own URL handling.",
    "Does not follow re-exports, variables, arbitrary expressions, or native methods copied into local bindings. Bare URLs are outside the configured contract.",
  ],
  examples: [
    {
      id: "preserve-deployment-path",
      title: "Apply the deployment path before replacing history",
      outcome: "no-match",
      files: [{ path: "src/account.ts", source: `${IMPORT}import { deploymentPath } from './base-path';\nhistory.replaceState(null, '', deploymentPath(accountRoute('/settings')));` }],
      ruleOptions: OPTIONS,
      focusPath: "src/account.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "feature-path-only",
      title: "A feature-relative route misses the deployment path",
      outcome: "match",
      files: [{ path: "src/account.ts", source: `${IMPORT}window.location.assign(accountRoute('/settings'));` }],
      ruleOptions: OPTIONS,
      focusPath: "src/account.ts",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
