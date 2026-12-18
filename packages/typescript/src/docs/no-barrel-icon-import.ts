/** @fileoverview no-barrel-icon-import — the documentation and executable examples of `@sarj/no-barrel-icon-import`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_BARREL_ICON_IMPORT_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Disallow wildcard namespace imports from icon libraries.",
  rationale:
    "Namespace wildcard imports such as `import * as Icons from 'lucide-react'` prevent bundlers from tree-shaking unused icons, pulling thousands of SVG components into client JavaScript bundles. In a `\"use client\"` module, `Object.entries(await import(...))` of an icon library also compiles the whole library into the server bundle, even when only an event handler calls it.",
  remediation:
    "Replace the namespace import with named imports for the specific icons rendered by the module. When a client component must enumerate the whole library, guard the dynamic import with `typeof window === \"undefined\"` so the server build drops it.",
  category: "performance",
  autofix: "safe",
  requiresTypeInformation: false,
  limitations: [
    "Checks runtime namespace imports (`import * as ...`) from `lucide-react`, `@hugeicons/*`, `@heroicons/*`, `@tabler/icons-react`, `@radix-ui/react-icons`, `react-icons`, `phosphor-react`, `@phosphor-icons/react`, and `@fortawesome/*`.",
    "Type-only namespace imports (`import type * as ...`) and named imports are allowed.",
    "Dynamic imports are checked only in modules whose directive prologue contains `\"use client\"` without `\"use server\"`, and only when `Object.entries` receives the awaited import directly or through one `const` binding.",
    "An import gated by any condition or earlier exit other than an unshadowed `typeof window` comparison with `\"undefined\"` is treated as uncertain and skipped.",
    "Autofix rewrites static single-specifier namespace imports (`import * as Icons from \"...\"`) without import attributes or import phases into alphabetically sorted named imports (`import { A, B } from \"...\"`) and replaces every direct member (`Icons.Foo`) and JSX element (`<Icons.Foo>` / `</Icons.Foo>`) reference.",
    "Autofix abstains on dynamic `await import(...)` enumerations, unused namespace imports, bare/computed/optional/type/write/delete references, direct calls or tagged templates (`Icons.Foo()`, ``Icons.Foo`...` ``) that preserve namespace `this` binding, lowercase JSX member names, reserved or special member names (`default`, `__esModule`), name collisions or shadowing (including free global references), files containing `eval` or `with`, and comments inside rewritten spans.",
  ],
  examples: [
    {
      id: "named-icon-import",
      title: "Import specific icons by name",
      outcome: "no-match",
      files: [{
        path: "src/toolbar.tsx",
        source: "import { Search } from \"lucide-react\";\n\nexport function Toolbar() {\n  return <Search />;\n}\n",
      }],
      focusPath: "src/toolbar.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "wildcard-icon-import",
      title: "Wildcard namespace import from lucide-react",
      outcome: "match",
      files: [{
        path: "src/toolbar.tsx",
        source: "import * as Icons from \"lucide-react\";\n\nexport function Toolbar() {\n  return <Icons.Search />;\n}\n",
      }],
      fixedFiles: [{
        path: "src/toolbar.tsx",
        source: "import { Search } from \"lucide-react\";\n\nexport function Toolbar() {\n  return <Search />;\n}\n",
      }],
      focusPath: "src/toolbar.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "guarded-icon-enumeration",
      scenarioId: "client-enumeration",
      title: "Enumerate the icon library only in the browser",
      outcome: "no-match",
      files: [{
        path: "src/icon-picker.tsx",
        source: "\"use client\";\n\nexport async function loadIcons() {\n  return typeof window === \"undefined\"\n    ? []\n    : Object.entries(await import(\"@hugeicons/core-free-icons\"));\n}\n",
      }],
      focusPath: "src/icon-picker.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "unguarded-icon-enumeration",
      scenarioId: "client-enumeration",
      title: "Enumerate a dynamically imported icon library in a client module",
      outcome: "match",
      files: [{
        path: "src/icon-picker.tsx",
        source: "\"use client\";\n\nexport async function loadIcons() {\n  const library = await import(\"@hugeicons/core-free-icons\");\n  return Object.entries(library);\n}\n",
      }],
      focusPath: "src/icon-picker.tsx",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
