import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-placeholder-analytics-id.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const flagged = [{ messageId: "noPlaceholderId" }];

ruleTester().run("no-placeholder-analytics-id", rule, {
  valid: [
    { name: "real id", code: "trackThing({ item_id: itemId });" },
    { name: "null when absent", code: "trackThing({ item_id: null });" },
    { name: "placeholder in a non-id key", code: "trackThing({ mode: 'new', status: 'unknown' });" },
    { name: "placeholder nullish-left", code: "trackThing({ item_id: 'new' ?? itemId });" },
    { name: "not an analytics call", code: "render({ item_id: 'new' });" },
    { name: "id key ending in a word", code: "trackThing({ valid: '' , android: 'none' });" },
    { name: "camera capture is not analytics", code: "camera.capture({ device_id: '' });" },
    { name: "trackById list helper", code: "trackById({ id: 'new' });" },
    { name: "trackByIndex list helper", code: "trackByIndex({ id: 'none' });" },
    { name: "test file", filename: "src/a.test.ts", code: "trackThing({ item_id: 'new' });" },
    { name: "custom placeholder list leaves defaults", options: [{ placeholders: ["n/a"] }], code: "trackThing({ item_id: 'new' });" },
    { name: "spread only", code: "trackThing({ ...base });" },
  ],
  invalid: [
    { name: "optional member call", code: "posthog?.capture('evt', { item_id: 'new' });", errors: flagged },
    { name: "new", code: "trackThing({ item_id: 'new' });", errors: flagged },
    { name: "none", code: "trackThing({ entry_id: \"none\" });", errors: flagged },
    { name: "unknown", code: "trackThing({ item_id: 'unknown' });", errors: flagged },
    { name: "empty string", code: "trackThing({ log_id: '' });", errors: flagged },
    { name: "quoted key", code: "trackThing({ 'item_id': 'new' });", errors: flagged },
    { name: "camel case key", code: "trackThing({ itemId: 'new' });", errors: flagged },
    { name: "bare id key", code: "trackThing({ id: 'unknown' });", errors: flagged },
    { name: "nullish fallback", code: "trackThing({ item_id: itemId ?? 'new' });", errors: flagged },
    { name: "or fallback", code: "trackThing({ item_id: itemId || 'none' });", errors: flagged },
    { name: "conditional branch", code: "trackThing({ item_id: draft ? 'new' : itemId });", errors: flagged },
    { name: "case and spacing", code: "trackThing({ item_id: ' New ' });", errors: flagged },
    { name: "template literal", code: "trackThing({ item_id: `new` });", errors: flagged },
    { name: "assertion", code: "trackThing({ item_id: 'new' as string });", errors: flagged },
    { name: "capture with event name", code: "capture('evt', { item_id: 'unknown' });", errors: flagged },
    { name: "member call", code: "analytics.track('evt', { item_id: 'new' });", errors: flagged },
    { name: "userID key", code: "trackThing({ userID: 'unknown' });", errors: flagged },
    { name: "nested properties", code: "track('evt', { properties: { item_id: '' } });", errors: flagged },
    { name: "logEvent", code: "logEvent('evt', { item_id: 'none' });", errors: flagged },
    { name: "and fallback", code: "trackThing({ item_id: itemId && 'new' });", errors: flagged },
    { name: "plain track", code: "track({ item_id: 'new' });", errors: flagged },
    { name: "two ids", code: "trackThing({ a_id: 'new', b_id: '' });", errors: [...flagged, ...flagged] },
    { name: "custom callee", options: [{ callees: "^send$" }], code: "send({ item_id: 'new' });", errors: flagged },
    { name: "custom placeholder", options: [{ placeholders: ["n/a"] }], code: "trackThing({ item_id: 'n/a' });", errors: flagged },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-placeholder-analytics-id"])).resolves.toBeGreaterThan(0);
});
