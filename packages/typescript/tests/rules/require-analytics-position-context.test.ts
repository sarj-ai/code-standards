import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/require-analytics-position-context.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const flagged = [{ messageId: "requirePageContext" }];

ruleTester().run("require-analytics-position-context", rule, {
  valid: [
    { name: "first page flag", code: "trackRow({ row_position: 3, is_first_page: first });" },
    { name: "page", code: "trackRow({ position: 3, page: 2 });" },
    { name: "offset", code: "trackRow({ rank: 3, offset: 20 });" },
    { name: "camel case sibling", code: "trackRow({ rowIndex: 3, pageNumber: 2 });" },
    { name: "camel first page", code: "trackRow({ rowPosition: 3, isFirstPage: true });" },
    { name: "spread may carry the page", code: "trackRow({ ...base, position: 3 });" },
    { name: "no position", code: "trackRow({ row_id: 3 });" },
    { name: "not an analytics call", code: "render({ position: 3 });" },
    { name: "position-like word inside", code: "trackRow({ positioned: 3, indexed: 1 });" },
    { name: "string position is a place name", code: "trackRow({ position: 'sidebar' });" },
    { name: "wizard step index", code: "trackRow({ step_index: 2 });" },
    { name: "tab index", code: "trackRow({ tab_index: 2 });" },
    { name: "scroll position", code: "trackRow({ scroll_position: 120 });" },
    { name: "camel case slide index", code: "trackRow({ slideIndex: 2 });" },
    { name: "cursor sibling", code: "trackRow({ position: 3, cursor: next });" },
    { name: "page_no sibling", code: "trackRow({ position: 3, page_no: 2 });" },
    { name: "offset sibling", code: "trackRow({ list_position: 3, offset });" },
    { name: "page nested beside position", code: "track('evt', { properties: { position: 3, page: 2 } });" },
    { name: "not an analytics receiver", code: "camera.capture({ position: 3 });" },
    { name: "test file", filename: "src/a.test.ts", code: "trackRow({ position: 3 });" },
  ],
  invalid: [
    { name: "row position alone", code: "trackRow({ row_position: 3 });", errors: flagged },
    { name: "bare index", code: "trackRow({ index: 1 });", errors: flagged },
    { name: "rank", code: "track('evt', { rank: 1 });", errors: flagged },
    { name: "quoted key", code: "trackRow({ 'row_position': rowIndex + 1 });", errors: flagged },
    { name: "prefixed snake case", code: "trackRow({ list_position: 1 });", errors: flagged },
    { name: "string page does not count", code: "trackRow({ position: 3, page: 'settings' });", errors: flagged },
    { name: "nested properties", code: "track('evt', { properties: { position: 3 } });", errors: flagged },
    { name: "logEvent", code: "logEvent('evt', { rank: 2 });", errors: flagged },
    { name: "source page is not pagination", code: "trackRow({ row_position: 3, source_page: 'home' });", errors: flagged },
    { name: "page size is not a page", code: "trackRow({ row_position: 3, page_size: 25 });", errors: flagged },
    { name: "member call", code: "posthog.capture('evt', { position: 2 });", errors: flagged },
    { name: "two position keys", code: "trackRow({ position: 1, rank: 2 });", errors: [...flagged, ...flagged] },
    { name: "custom callee", options: [{ callees: "^send$" }], code: "send({ position: 1 });", errors: flagged },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["require-analytics-position-context"])).resolves.toBeGreaterThan(0);
});
