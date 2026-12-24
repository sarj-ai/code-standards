import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { afterAll, expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-raw-history-search-manipulation.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const TEMP = mkdtempSync(join(tmpdir(), "history-router-"));
afterAll(() => rmSync(TEMP, { recursive: true, force: true }));

function packageFile(name: string, dependency: string, file: string): string {
  const directory = join(TEMP, name);
  mkdirSync(directory, { recursive: true });
  writeFileSync(join(directory, "package.json"), JSON.stringify({ private: true, dependencies: { [dependency]: "1.0.0" } }));
  return join(directory, file);
}

const TANSTACK = packageFile("tanstack", "@tanstack/react-router", "src/routes/calls.tsx");
const REACT_ROUTER = packageFile("react-router", "react-router-dom", "src/pages/flags.ts");
const NEXT = packageFile("next", "next", "src/app/calls/call-table-wrapper.tsx");
const ASTRO = packageFile("astro", "astro", "src/workspace/start-interview.ts");
const SET_FILTER =
  "export function setFilter(status: string) {\n  const params = new URLSearchParams(window.location.search);\n  params.set('status', status);\n  window.history.replaceState(null, '', `?${params.toString()}`);\n}\n";

ruleTester().run("no-raw-history-search-manipulation", rule, {
  valid: [
    {
      name: "uses router navigation",
      filename: REACT_ROUTER,
      code: "export function setTab(router: { navigate: (url: string) => void }, tab: string) { router.navigate(`?tab=${tab}`); }",
    },
    {
      name: "updates state metadata without a URL argument",
      filename: REACT_ROUTER,
      code: "export function saveScroll() { window.history.replaceState({ y: 10 }, ''); }",
    },
    {
      name: "passes null as URL argument",
      filename: REACT_ROUTER,
      code: "export function saveState() { history.pushState({ step: 1 }, '', null); }",
    },
    {
      name: "shadowed local history variable",
      filename: REACT_ROUTER,
      code: "export function replay(history: { pushState: (a: unknown, b: string, c: string) => void }) { history.pushState({}, '', '/next'); }",
    },
    {
      name: "test file is skipped",
      filename: join(TEMP, "react-router/src/routes/calls.test.tsx"),
      code: "window.history.replaceState({}, '', '?tab=all');",
    },
    {
      name: "Next.js App Router syncs native history",
      filename: NEXT,
      code: `'use client';\nimport { useSearchParams } from 'next/navigation';\n${SET_FILTER}`,
    },
    {
      name: "TanStack Router syncs native history",
      filename: TANSTACK,
      code: SET_FILTER,
    },
    {
      name: "package without a router",
      filename: ASTRO,
      code: "export function dropInviteToken() { history.replaceState(null, '', location.pathname); }",
    },
  ],
  invalid: [
    {
      name: "React Router package",
      filename: REACT_ROUTER,
      code: SET_FILTER,
      errors: [{ messageId: "noRawHistoryManipulation" }],
    },
    {
      name: "Next.js pages router module",
      filename: NEXT,
      code: `import { useRouter } from 'next/router';\n${SET_FILTER}`,
      errors: [{ messageId: "noRawHistoryManipulation" }],
    },
    {
      name: "window.history.pushState with url variable in a React Router package",
      filename: REACT_ROUTER,
      code: "export function selectScenario(url: string) { window.history.pushState({}, '', url); }",
      errors: [{ messageId: "noRawHistoryManipulation" }],
    },
    {
      name: "bare global history.replaceState with URL",
      filename: REACT_ROUTER,
      code: "export function clearFilters() { history.replaceState(null, '', '/quality'); }",
      errors: [{ messageId: "noRawHistoryManipulation" }],
    },
    {
      name: "globalThis.history.pushState with URL",
      filename: REACT_ROUTER,
      code: "export function go(nextUrl: string) { globalThis.history.pushState({}, '', nextUrl); }",
      errors: [{ messageId: "noRawHistoryManipulation" }],
    },
    {
      name: "computed string history['replaceState'] with URL",
      filename: REACT_ROUTER,
      code: "export function clearFilters() { window.history['replaceState'](null, '', '/quality'); }",
      errors: [{ messageId: "noRawHistoryManipulation" }],
    },
    {
      name: "self.history.pushState with URL",
      filename: REACT_ROUTER,
      code: "export function go(nextUrl: string) { self.history.pushState({}, '', nextUrl); }",
      errors: [{ messageId: "noRawHistoryManipulation" }],
    },
    {
      name: "computed window['history'].replaceState with URL",
      filename: REACT_ROUTER,
      code: "export function clearFilters() { window['history'].replaceState(null, '', '/quality'); }",
      errors: [{ messageId: "noRawHistoryManipulation" }],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-raw-history-search-manipulation"])).resolves.toBeGreaterThan(0);
});
