import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-placeholder-analytics-id.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const flagged = [{ messageId: "noPlaceholderId" }];

ruleTester().run("no-placeholder-analytics-id", rule, {
  valid: [
    { name: "real id", code: "trackThing({ scenario_id: scenarioId });" },
    { name: "null when absent", code: "trackThing({ scenario_id: null });" },
    { name: "placeholder in a non-id key", code: "trackThing({ mode: 'new', status: 'unknown' });" },
    { name: "placeholder nullish-left", code: "trackThing({ scenario_id: 'new' ?? scenarioId });" },
    { name: "not an analytics call", code: "render({ scenario_id: 'new' });" },
    { name: "id key ending in a word", code: "trackThing({ valid: '' , android: 'none' });" },
    { name: "test file", filename: "src/a.test.ts", code: "trackThing({ scenario_id: 'new' });" },
    { name: "custom placeholder list leaves defaults", options: [{ placeholders: ["n/a"] }], code: "trackThing({ scenario_id: 'new' });" },
    { name: "spread only", code: "trackThing({ ...base });" },
  ],
  invalid: [
    { name: "optional member call", code: "posthog?.capture('evt', { scenario_id: 'new' });", errors: flagged },
    { name: "new", code: "trackThing({ scenario_id: 'new' });", errors: flagged },
    { name: "none", code: "trackThing({ call_id: \"none\" });", errors: flagged },
    { name: "unknown", code: "trackThing({ scenario_id: 'unknown' });", errors: flagged },
    { name: "empty string", code: "trackThing({ generation_log_id: '' });", errors: flagged },
    { name: "quoted key", code: "trackThing({ 'scenario_id': 'new' });", errors: flagged },
    { name: "camel case key", code: "trackThing({ scenarioId: 'new' });", errors: flagged },
    { name: "bare id key", code: "trackThing({ id: 'unknown' });", errors: flagged },
    { name: "nullish fallback", code: "trackThing({ scenario_id: scenarioId ?? 'new' });", errors: flagged },
    { name: "or fallback", code: "trackThing({ scenario_id: scenarioId || 'none' });", errors: flagged },
    { name: "conditional branch", code: "trackThing({ scenario_id: draft ? 'new' : scenarioId });", errors: flagged },
    { name: "case and spacing", code: "trackThing({ scenario_id: ' New ' });", errors: flagged },
    { name: "template literal", code: "trackThing({ scenario_id: `new` });", errors: flagged },
    { name: "assertion", code: "trackThing({ scenario_id: 'new' as string });", errors: flagged },
    { name: "capture with event name", code: "capture('evt', { scenario_id: 'unknown' });", errors: flagged },
    { name: "member call", code: "analytics.track('evt', { scenario_id: 'new' });", errors: flagged },
    { name: "plain track", code: "track({ scenario_id: 'new' });", errors: flagged },
    { name: "two ids", code: "trackThing({ a_id: 'new', b_id: '' });", errors: [...flagged, ...flagged] },
    { name: "custom callee", options: [{ callees: "^send$" }], code: "send({ scenario_id: 'new' });", errors: flagged },
    { name: "custom placeholder", options: [{ placeholders: ["n/a"] }], code: "trackThing({ scenario_id: 'n/a' });", errors: flagged },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-placeholder-analytics-id"])).resolves.toBeGreaterThan(0);
});
