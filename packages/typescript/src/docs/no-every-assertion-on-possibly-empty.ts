/** @fileoverview no-every-assertion-on-possibly-empty — the documentation and executable examples of `@sarj/no-every-assertion-on-possibly-empty`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_EVERY_ASSERTION_ON_POSSIBLY_EMPTY_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Prove that a list has elements before a test asserts something about every element.",
  rationale: "`[].every(...)` is true. `expect(orders.every((order) => order.cancelled)).toBe(true)` therefore stays green when the code under test returns nothing at all. So does `for (const order of orders) expect(order.cancelled).toBe(true)`.",
  remediation: "Assert how many elements there are, as in `expect(orders).toHaveLength(2)`, or compare the mapped values with the expected ones, as in `expect(orders.map((order) => order.status)).toEqual([\"cancelled\", \"cancelled\"])`. The second form also shows the wrong values when it fails.",
  category: "testing",
  autofix: "none",
  limitations: [
    "Reports `every(...)` as the direct argument of `expect(...)` with `toBe(true)`, `toEqual(true)`, `toStrictEqual(true)` or `toBeTruthy()`, and of `assert`, `assert.ok` or an `assert` equality with `true`, inside a test callback. The inline condition must say what an element is, as in `order.final` or `order.status === \"cancelled\"`. Conditions that only rule something out (`!==`, `!`, a bound, equality with null or undefined) are right for an empty list too. Helpers, tables of cases (`it.each`, `describe.each`, tests defined in a loop) and `some(...)` compared with false are not reported.",
    "Reports the outermost `for...of` loop of a test callback when an assertion in its own body says what an element, or a value the loop computed from it, is. Negated matchers, bounds, `toBeDefined`, `toBeHidden` and a comparison with an absent, false or empty value are right for an empty list too. `for await`, `forEach` and assertions that only name the element as the expected value are not reported. A variable that the loop changes counts as evidence when the test asserts it afterwards.",
    "Silent when the test shows that the list matters: another positive assertion mentions it or a value computed from it, as the subject or the expected value, its `length`, `size`, node-postgres `rowCount` or an index is read, an `if` tests it, the test itself pushes to it, or `expect.assertions` or `expect.hasAssertions` is called. What that other check proves is not judged, except that `.not` (other than `.not.toHaveLength(0)` and the like), an expected empty list, `toBeDefined`, `toBeTruthy` and another `every` prove nothing.",
    "Also silent for a list that always has elements: a literal with elements, a string literal, `split(...)`, an UPPER_CASE constant or a member of one that no call in the file creates, a local helper that only returns such a list, a Testing Library `getAllBy` or `findAllBy` query, and `map`, `slice`, sorting, `Promise.all`, `Array.from`, `Map`, `Set` or a spread over one of these. `filter` and `flatMap` can drop every element, so what is known about their input does not count.",
  ],
  examples: [
    {
      id: "possibly-empty",
      title: "An empty result passes",
      outcome: "match",
      files: [{ path: "src/orders.test.ts", source: "import { expect, test } from \"vitest\";\nimport { cancelAll } from \"./orders.js\";\n\ntest(\"cancels every order\", async () => {\n  const orders = await cancelAll();\n  expect(orders.every((order) => order.status === \"cancelled\")).toBe(true);\n});\n" }],
      focusPath: "src/orders.test.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "values-compared",
      title: "The values are compared",
      outcome: "no-match",
      files: [{ path: "src/orders.test.ts", source: "import { expect, test } from \"vitest\";\nimport { cancelAll } from \"./orders.js\";\n\ntest(\"cancels every order\", async () => {\n  const orders = await cancelAll();\n  expect(orders.map((order) => order.status)).toEqual([\"cancelled\", \"cancelled\"]);\n});\n" }],
      focusPath: "src/orders.test.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "empty-loop",
      title: "A loop over an empty result checks nothing",
      outcome: "match",
      files: [{ path: "src/orders.test.ts", source: "import { expect, test } from \"vitest\";\nimport { cancelAll } from \"./orders.js\";\n\ntest(\"cancels every order\", async () => {\n  const orders = await cancelAll();\n  for (const order of orders) expect(order.status).toBe(\"cancelled\");\n});\n" }],
      focusPath: "src/orders.test.ts",
      expectedCount: 1,
      public: false,
    },
  ],
} as const satisfies RuleDocumentation;
