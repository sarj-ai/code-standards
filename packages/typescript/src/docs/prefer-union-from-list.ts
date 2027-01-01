/** @fileoverview prefer-union-from-list — the documentation and executable examples of `@sarj/prefer-union-from-list`. */

import type { RuleDocumentation } from "../documentation.js";

export const PREFER_UNION_FROM_LIST_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Derive a string union from the constant list that holds all its members, and write that list once.",
  rationale:
    "`const VIEWS: readonly View[]` checks that each entry is a `View`, not that every `View` is there. A member that is added to the union later compiles, and is then missing from the tabs, the totals, the sort order or the parser that reads the list.",
  remediation:
    "Write the members once: `const VIEWS = [\"overview\", \"agent\", \"claims\"] as const;` and `type View = (typeof VIEWS)[number];`. In the same file, pass the list to a schema too: `z.enum(VIEWS)`. The list becomes a readonly tuple: where code needs an array that it can change, copy it with `[...VIEWS]`, and where it needs strings, write `VIEWS as readonly string[]`. When the union is in another module, move the list there, derive the union from it, and import the list in this file and in each file that took it from here. When the module has such a list already, or a Zod enum (`ViewSchema.options`), import that, and export it if needed.",
  category: "correctness",
  autofix: "none",
  limitations: [
    "Reports a module-level `const` array of at least three different string literals that is typed `U[]`, `readonly U[]`, `Array<U>`, `ReadonlyArray<U>` or `Readonly<...>` of these, or that has no annotation and ends in `satisfies` with such a type. `U` must be a type alias without type parameters, and a union of exactly these strings.",
    "With type information, `U` may also be imported from another source file, directly or through re-exports, may be a second name such as `type Tab = View`, and may be derived: `(typeof LIST)[number]`, or `z.infer`, `z.output` or `z.TypeOf` of a constant Zod enum. Without type information, only a union written in the same file is checked.",
    "When the members are already written in a readonly `const` list beside the union whose type or `satisfies` names the union, or in the list or enum it is derived from, a list in the same order is reported. An `as const` list beside the union that does not name it is not used, because equal members can be a coincidence. In another order, or with a comment on an entry, above the list or at the end of the line before it, it is not: it may be a ranking or a display order. An enum made with `exclude` is not followed.",
    "Two files may each hold a full list of one imported union, in two orders. Both are reported: move one to the union. If the other has a different order, it may stay, and is then no longer reported. Two lists in one file are also reported when the file writes the union and a list uses a second name for it.",
    "An imported union is not reported when it is in a declaration file, a generated file or `node_modules`; when its module has `\"use server\"`, imports `server-only` or `client-only`, or loads the list's file itself; when its module has `\"use client\"` and the list's file does not; or when the list's file has `\"use client\"` and the module imports a Node module. Only the module's own imports are read: an import cycle or server code behind another module, or a database client, is not seen. A module with server code is no place for a list that a browser file reads.",
    "A Next.js page, layout or route file may not export a list. When the union is in such a file, move both to another module.",
    "A list typed with a part of another type, such as `Claim[\"benefit\"][]`, and a union that is composed of other unions or is `keyof typeof` a table, are not checked.",
    "A list that lacks a member is not reported, because the gap can be meant. Lists of two members, lists in a `Set` or `Map`, in a function, in `Object.freeze(...)`, typed only with `as U[]`, or typed with a member of a namespace such as `app.View` are not checked.",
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
    {
      id: "imported-union",
      scenarioId: "imported-union",
      title: "The union is in another file",
      outcome: "match",
      files: [
        { path: "src/tabs.ts", source: 'import type { View } from "./types";\n\nconst TABS: readonly View[] = ["overview", "agent", "claims"];\n\nexport const tabAt = (index: number) => TABS[index];\n' },
        { path: "src/types.ts", source: 'export type View = "agent" | "claims" | "overview";\n' },
      ],
      focusPath: "src/tabs.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "imported-list",
      scenarioId: "imported-union",
      title: "Import the list from the file of its union",
      outcome: "no-match",
      files: [
        { path: "src/tabs.ts", source: 'import { VIEWS } from "./types";\n\nexport const tabAt = (index: number) => VIEWS[index];\n' },
        { path: "src/types.ts", source: 'export const VIEWS = ["overview", "agent", "claims"] as const;\n\nexport type View = (typeof VIEWS)[number];\n' },
      ],
      focusPath: "src/tabs.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
