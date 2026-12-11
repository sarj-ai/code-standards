import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-raw-history-search-manipulation.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

ruleTester().run("no-raw-history-search-manipulation", rule, {
  valid: [
    {
      name: "uses Next router.replace",
      filename: "src/app/calls/wrapper.tsx",
      code: "export function setTab(router: { replace: (url: string) => void }, tab: string) { router.replace(`?tab=${tab}`); }",
    },
    {
      name: "updates state metadata without a URL argument",
      filename: "src/app/calls/wrapper.tsx",
      code: "export function saveScroll() { window.history.replaceState({ y: 10 }, ''); }",
    },
    {
      name: "passes null as URL argument",
      filename: "src/app/calls/wrapper.tsx",
      code: "export function saveState() { history.pushState({ step: 1 }, '', null); }",
    },
    {
      name: "shadowed local history variable",
      filename: "src/app/calls/wrapper.tsx",
      code: "export function replay(history: { pushState: (a: unknown, b: string, c: string) => void }) { history.pushState({}, '', '/next'); }",
    },
    {
      name: "test file is skipped",
      filename: "src/app/calls/wrapper.test.tsx",
      code: "window.history.replaceState({}, '', '?tab=all');",
    },
  ],
  invalid: [
    {
      name: "window.history.replaceState with query string",
      filename: "src/app/calls/call-table-wrapper.tsx",
      code: "export function setQuery(q: string) { window.history.replaceState(null, '', `?q=${q}`); }",
      errors: [{ messageId: "noRawHistoryManipulation" }],
    },
    {
      name: "window.history.pushState with url variable",
      filename: "src/app/playground/use-scenarios.ts",
      code: "export function selectScenario(url: string) { window.history.pushState({}, '', url); }",
      errors: [{ messageId: "noRawHistoryManipulation" }],
    },
    {
      name: "bare global history.replaceState with URL",
      filename: "src/app/quality/flags-table.tsx",
      code: "export function clearFilters() { history.replaceState(null, '', '/quality'); }",
      errors: [{ messageId: "noRawHistoryManipulation" }],
    },
    {
      name: "globalThis.history.pushState with URL",
      filename: "src/app/quality/flags-table.tsx",
      code: "export function go(nextUrl: string) { globalThis.history.pushState({}, '', nextUrl); }",
      errors: [{ messageId: "noRawHistoryManipulation" }],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-raw-history-search-manipulation"])).resolves.toBeGreaterThan(0);
});
