/** @fileoverview no-repeated-search — the documentation and executable examples of `@sarj/no-repeated-search`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_REPEATED_SEARCH_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Do not run the same search through a list twice in one function.",
  rationale:
    "`agents.find((agent) => agent.id === id)?.name` and, a line later, `agents.find((agent) => agent.id === id)?.color` walk the list twice for one agent. The reader has to compare both conditions to see that they are equal, and a later change can reach only one of them.",
  remediation: "Keep the result of the first search in a `const` and read every value from it.",
  category: "maintainability",
  requiresTypeInformation: false,
  limitations: [
    "Covers `find`, `findLast`, `findIndex`, `findLastIndex`, `filter` and `some`, each with a callback written in place. `every` is left out, because it can give the list a narrower type. Both searches must have the same code, so another parameter name hides a repeat. A search that also uses `map`, `flatMap` or `reduce` is not compared, because each run makes new objects.",
    "The first search must always run before the second one, in the same function. Searches in two branches, or in a component and its event handler, are not compared. Each function gets one finding per search.",
    "The callback may only read and call built-in methods. A search that calls a function of the project is not compared.",
    "Silent when something between the two searches could change what they read: an `await`, a write to a member of any object, or a call that is not a built-in read, such as `out.push(row)` or `t(\"title\")`. Built-in reads are known by name, so a method of your own class named `join` or `trim` counts as one where its answer is used.",
    "Two `filter` results that are both stored, passed on or returned are left alone, because later code may change one of them. One of the two must be read on the spot, as in `.length` or a spread.",
    "Silent when a shared `const` would not fit: the first search is the test of a loop that changes the list, or a test between the two may give the list a narrower type. A test that was stored under a name before the first search is not followed, so there the `const` may not compile.",
    "Without types the rule takes every value for a plain list with plain members. It can be wrong about an iterator or a generator under a name, which goes on where the last search stopped and can run code when it is read, and about a getter that gives another value each time, as in `timer.at <= clock.now`.",
    "There is no fix: the author has to name the result.",
  ],
  examples: [
    {
      id: "same-find-twice",
      title: "Search once and read both values from the result",
      outcome: "match",
      files: [{ path: "src/agent-label.ts", source: 'interface Agent { readonly id: string; readonly name: string; readonly team: string }\nexport function agentLabel(agents: readonly Agent[], id: string) {\n  const name = agents.find((agent) => agent.id === id)?.name ?? "";\n  const team = agents.find((agent) => agent.id === id)?.team ?? "";\n  return `${name} (${team})`;\n}\n' }],
      focusPath: "src/agent-label.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "one-find",
      title: "Keep the found item",
      outcome: "no-match",
      files: [{ path: "src/agent-label.ts", source: 'interface Agent { readonly id: string; readonly name: string; readonly team: string }\nexport function agentLabel(agents: readonly Agent[], id: string) {\n  const agent = agents.find((item) => item.id === id);\n  return `${agent?.name ?? ""} (${agent?.team ?? ""})`;\n}\n' }],
      focusPath: "src/agent-label.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
