/** @fileoverview prefer-union-from-list — the documentation and executable examples of `@sarj/prefer-union-from-list`. */

import type { RuleDocumentation } from "../documentation.js";

export const PREFER_UNION_FROM_LIST_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Derive a string union from the constant list that holds all its members.",
  rationale:
    "`const VIEWS: readonly View[]` checks that each entry is a `View`, not that every `View` is there. A member that is added to the union later compiles, and is then missing from the tabs, the totals, the sort order or the parser that reads the list.",
  remediation:
    "Write the members once: `const VIEWS = [\"overview\", \"agent\", \"claims\"] as const;` and `type View = (typeof VIEWS)[number];`. In the same file, pass the list to a schema too: `z.enum(VIEWS)`. The list becomes a readonly tuple: where code needs an array that it can change, copy it with `[...VIEWS]`, and where it needs strings, write `VIEWS as readonly string[]`.",
  category: "correctness",
  autofix: "none",
  limitations: [
    "Reports a module-level `const` array of at least three different string literals that is typed `U[]`, `readonly U[]`, `Array<U>`, `ReadonlyArray<U>` or `Readonly<...>` of these, or that has no annotation and ends in `satisfies` with such a type. `U` must be a type alias in the same file: a union of exactly these strings, without type parameters.",
    "A list that lacks a member is not reported, because the gap can be meant. Lists of two members, lists in a `Set` or `Map`, in a function, in `Object.freeze(...)`, typed only with `as U[]`, or typed with an imported union are not checked.",
    "An `as const` array that does not name `U`, neither in a type nor in `satisfies`, is not reported, even when its entries are the members of `U`: equal members can be a coincidence.",
    "Not reported when `U` has comments on its members, or when two lists in the file each hold all members: with two orders, neither list is the source.",
    "Not reported when a read in the file often stops compiling or gets a narrower type with a readonly tuple, such as `VIEWS[0]`, `useState(VIEWS)`, `VIEWS as string[]` or `{ views: VIEWS }`, even where it would compile. These reads are taken to be safe: a method that does not change the list, `VIEWS[index]`, an ordered or counted `VIEWS.length`, a spread, `for...of`, `new Set(VIEWS)`, and, for a readonly list, a call argument, a JSX attribute and a typed variable.",
    "Some of these reads can still break: a call or a component that keeps the exact type of the list, such as `signal(VIEWS)`, `atom(VIEWS)`, `Object.freeze(VIEWS)`, `Promise.resolve(VIEWS)` or a generic prop, a destructured copy such as `const [first] = [...VIEWS]`, and an index typed as one number. The compiler shows it when a read no longer fits. Type the value there: `signal<readonly View[]>(VIEWS)`.",
    "An exported list that is typed without `readonly` is not reported, because other files may change or cast it. Reads of any other exported list in other files are not seen; run the type check after the change.",
    "Not reported when the file has `typeof VIEWS`, which may be a check that the list is complete. Such a check in another file is not seen.",
    "A policy list, such as the roles that may export data, is reported while it holds every member, although a new member should stay out of it. Keep the union written by hand there and disable the rule with that reason.",
    "Tests, stories, declaration files and generated files are excluded.",
  ],
  references: [
    "https://www.typescriptlang.org/docs/handbook/2/indexed-access-types.html",
    "https://www.typescriptlang.org/docs/handbook/release-notes/typescript-3-4.html#const-assertions",
  ],
  examples: [
    {
      id: "derived-union",
      title: "Write the members once",
      outcome: "no-match",
      files: [{
        path: "src/views.ts",
        source: 'export const VIEWS = ["overview", "agent", "claims"] as const;\n\nexport type View = (typeof VIEWS)[number];\n',
      }],
      focusPath: "src/views.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "repeated-members",
      title: "A new view would be missing from the list",
      outcome: "match",
      files: [{
        path: "src/views.ts",
        source: 'export type View = "agent" | "claims" | "overview";\n\nexport const VIEWS: readonly View[] = ["overview", "agent", "claims"];\n',
      }],
      focusPath: "src/views.ts",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
