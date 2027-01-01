/** @fileoverview prefer-some-or-find-over-filter — the documentation and executable examples of `@sarj/prefer-some-or-find-over-filter`. */

import type { RuleDocumentation } from "../documentation.js";

export const PREFER_SOME_OR_FIND_OVER_FILTER_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Use `some` or `find` when a filtered list only answers whether, or which first, element matches.",
  rationale:
    "`const late = orders.filter(isLate)` tells the reader that the late orders are needed. If the code then only tests `late.length > 0`, the list was built for one yes or no, and the reader has to check every use to learn that. `some` and `find` say it in the first line and stop at the first match.",
  remediation:
    "For a test of emptiness, write `const hasLate = orders.some(isLate);` and use `hasLate`, or `!hasLate` for none. For the first match, write `const firstLate = orders.find(isLate);` and compare it with `undefined`. Keep `filter` when the matches are counted, shown or passed on.",
  category: "maintainability",
  requiresTypeInformation: false,
  limitations: [
    "Covers a variable set to `list.filter(callback)` or `list.filter(callback).length`, when every later read asks the same question. Emptiness is a comparison with 0 or 1, such as `=== 0`, `> 0` or `>= 1`, or a use as a condition. The first match is `[0]`, `.at(0)` or `const [first] = matches`. One other read, such as a count, a loop, `typeof` or an export, makes the rule silent.",
    "Also covers a direct `list.filter(callback).length === 0`, `!list.filter(callback).length` and the other tests that `unicorn/prefer-array-some` does not report. That rule reports `> 0` and `!== 0`, and `typescript/prefer-find` reports `list.filter(callback)[0]`. None of them reports `const [first] = list.filter(callback)`.",
    "Write `some` or `find` in the place of the `filter` it replaces, not where the variable is read, because the list may change in between. In `list.filter(a).filter(b)` replace only the last `filter`: joining the callbacks changes the index that `b` receives.",
    "Silent when a list that may be missing, as in `list?.filter(callback)`, is compared with a number, because `some` gives another answer for `undefined`.",
    "`some` and `find` stop at the first match. The rule is silent when the callback is `async`, throws directly, or contains an assignment, `delete`, a statement that only calls something, a comma expression, a call of a method such as `push`, `add` or `sort`, or a local regular expression with the flag `g` or `y`. Changes or throws inside a function that the callback calls, and stateful `/g` or `/y` regular expressions stored on object properties, are not distinguished.",
    "When the code tests for emptiness and also reads the first match, `find` is advised only if the callback is `Boolean` or unconditionally reads a field of the element before matching. Otherwise a match that is `undefined` itself would look like no match. `find` visits sparse-array holes (passing `undefined`) whereas `filter` and `some` skip them.",
    "A number on the left, as in `0 < matches.length`, a list built inside `useMemo`, and `matches.length && value`, which can give the number 0, are not found.",
    "The rule has no type information. It is silent for a second argument, for a callback that is neither a function nor a name, and for names that start with `$`. Lazy iterator helpers (such as `items.values().filter(...)`) and other classes with a `filter` method and a `length`, but without `some` or `find`, are not distinguished.",
    "There is no fix, because the variable needs a new name.",
  ],
  examples: [
    {
      id: "list-tested-for-emptiness",
      title: "Ask whether one matches",
      outcome: "match",
      scenarioId: "emptiness",
      files: [{ path: "src/orders.ts", source: 'interface Order { readonly late: boolean }\n\nexport function status(orders: readonly Order[]): string {\n  const late = orders.filter((order) => order.late);\n  return late.length > 0 ? "Some orders are late" : "On time";\n}\n' }],
      focusPath: "src/orders.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "some-answers-emptiness",
      title: "Ask whether one matches",
      outcome: "no-match",
      scenarioId: "emptiness",
      files: [{ path: "src/orders.ts", source: 'interface Order { readonly late: boolean }\n\nexport function status(orders: readonly Order[]): string {\n  const hasLate = orders.some((order) => order.late);\n  return hasLate ? "Some orders are late" : "On time";\n}\n' }],
      focusPath: "src/orders.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "list-read-at-first-place",
      title: "Take the first match",
      outcome: "match",
      scenarioId: "first",
      files: [{ path: "src/orders.ts", source: 'interface Order { readonly id: string; readonly late: boolean }\n\nexport function firstLate(orders: readonly Order[]): string {\n  const late = orders.filter((order) => order.late);\n  const first = late[0];\n  return first === undefined ? "none" : first.id;\n}\n' }],
      focusPath: "src/orders.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "find-returns-first-match",
      title: "Take the first match",
      outcome: "no-match",
      scenarioId: "first",
      files: [{ path: "src/orders.ts", source: 'interface Order { readonly id: string; readonly late: boolean }\n\nexport function firstLate(orders: readonly Order[]): string {\n  const first = orders.find((order) => order.late);\n  return first === undefined ? "none" : first.id;\n}\n' }],
      focusPath: "src/orders.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
