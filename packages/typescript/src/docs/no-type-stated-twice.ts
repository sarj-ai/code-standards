/** @fileoverview no-type-stated-twice — the documentation and executable examples of `@sarj/no-type-stated-twice`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_TYPE_STATED_TWICE_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "State the type of a declaration once.",
  rationale:
    "An annotation already decides the type of a declaration. A type argument that repeats it is more to read and to change. `as const` beside an annotation suggests narrow, readonly types that the declaration doesn't have.",
  remediation:
    "Keep the annotation and remove the type argument or `as const`. If the annotation is a mutable array type, make it `readonly`, because `as const` doesn't protect the array. If you want the literal types of a constant, remove its annotation and write `as const satisfies` with that type.",
  category: "maintainability",
  autofix: "safe",
  requiresTypeInformation: false,
  limitations: [
    "Variables, class fields and default values with a plain name are checked. Return types, generated files and tests are not.",
    "A type argument is reported for an empty `Set` or a `Set` of plain literals with a `ReadonlySet` annotation of the same type. It stays useful for objects, where it checks for unknown properties, and for a `Map`, whose values TypeScript may not infer when they have different types. `Set<T>` beside `new Set<T>` is not reported.",
    "`as const` is reported on an array or object that is the whole value, and on a plain literal inside one. For a plain literal that is the whole value, use `typescript/no-unnecessary-type-assertion`.",
    "An annotation that describes an array only by its members, such as `{ readonly length: 2 }` or `Pick<readonly Tab[], \"map\">`, and a spread of an array or object literal can need the assertion. So can such a description of a nested array, or a template literal under `Uppercase<string>` or another string pattern.",
    "`as const` is not removed automatically from an array whose annotation is not written as `readonly T[]`, from a value with a spread or a template literal, or where no comma, semicolon or closing bracket follows.",
  ],
  examples: [
    {
      id: "repeated-type-argument",
      scenarioId: "set",
      title: "Do not repeat the type of a Set",
      outcome: "match",
      files: [{
        path: "src/orders.ts",
        source: 'type Status = "open" | "paid" | "cancelled";\n\nexport const CLOSED: ReadonlySet<Status> = new Set<Status>(["paid", "cancelled"]);\n',
      }],
      fixedFiles: [{
        path: "src/orders.ts",
        source: 'type Status = "open" | "paid" | "cancelled";\n\nexport const CLOSED: ReadonlySet<Status> = new Set(["paid", "cancelled"]);\n',
      }],
      focusPath: "src/orders.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "inferred-type-argument",
      scenarioId: "set",
      title: "Let the annotation type the Set",
      outcome: "no-match",
      files: [{
        path: "src/orders.ts",
        source: 'type Status = "open" | "paid" | "cancelled";\n\nexport const CLOSED: ReadonlySet<Status> = new Set(["paid", "cancelled"]);\n',
      }],
      focusPath: "src/orders.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "annotated-const-assertion",
      scenarioId: "const-assertion",
      title: "Do not write `as const` beside an annotation",
      outcome: "match",
      files: [{
        path: "src/tabs.ts",
        source: 'type Tab = "orders" | "team" | "billing";\n\nexport const TABS: readonly Tab[] = ["orders", "team"] as const;\n',
      }],
      fixedFiles: [{
        path: "src/tabs.ts",
        source: 'type Tab = "orders" | "team" | "billing";\n\nexport const TABS: readonly Tab[] = ["orders", "team"];\n',
      }],
      focusPath: "src/tabs.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "satisfies-keeps-literals",
      scenarioId: "const-assertion",
      title: "Keep the literal types with `satisfies`",
      outcome: "no-match",
      files: [{
        path: "src/tabs.ts",
        source: 'type Tab = "orders" | "team" | "billing";\n\nexport const TABS = ["orders", "team"] as const satisfies readonly Tab[];\n',
      }],
      focusPath: "src/tabs.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
